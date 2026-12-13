"""Disposable public daily observations. No positions, intraday points or derived returns."""
from __future__ import annotations

import math
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from threading import Lock
from zoneinfo import ZoneInfo

from .fund_data import CHINA_TZ, DailySeries, FundDataFetchError
from .nav_status import STATUS_UNKNOWN_RULE, resolve_nav_status
from .trading_calendar import (
    CALENDAR_CN_STOCK, CALENDAR_HK_STOCK, CALENDAR_US_STOCK,
    get_latest_trading_day, get_market_close_time,
)

CHECK_INTERVAL = timedelta(minutes=15)
STALE_WARNING = "历史更新失败，沿用缓存"
Fetch = Callable[[date, date], DailySeries]


def _closed_day(key: str, now: datetime) -> date:
    calendar = CALENDAR_CN_STOCK
    if key in {"index:100.NDX100", "index:100.SPX"}:
        calendar = CALENDAR_US_STOCK
        now = now.astimezone(ZoneInfo("America/New_York"))
    elif key in {"index:100.HSI", "index:2.931637"}:
        calendar = CALENDAR_HK_STOCK
    day = now.date()
    try:
        schedule = get_market_close_time(calendar, day)
        close = schedule.regular_close_time if schedule.is_unverified else schedule.close_time
        if key == "index:118.AU9999":
            close = time(15, 30)
        return get_latest_trading_day(calendar, day, include_today=bool(close and now.time() >= close))
    except ValueError:
        # 日历未覆盖时不把本地当日未收盘的 K 线持久化。
        return day - timedelta(days=1)


class HistoryCache:
    def __init__(self, main: Path, *other_databases: Path | str) -> None:
        self.main = main.resolve()
        self.path = self.main.with_name("history_cache.db")
        for db in (main, *other_databases):
            other = Path(db).resolve()
            if self.path.resolve() == other or (
                self.path.exists() and other.exists() and self.path.samefile(other)
            ):
                raise ValueError("历史日线缓存必须与业务数据库隔离")
        self._locks = [Lock() for _ in range(64)]

    def _fund_target(self, code: str, end: date, now: datetime) -> tuple[date, str]:
        if not self.main.exists():
            return end, ""
        with closing(sqlite3.connect(f"{self.main.as_uri()}?mode=ro", uri=True)) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE name IN ('fund_market_snapshots','fund_valuation_profiles')"
            )}
            if "fund_market_snapshots" not in tables:
                return end, ""
            row = db.execute("SELECT nav_date FROM fund_market_snapshots WHERE code=?", (code,)).fetchone()
            official = (row[0] or "") if row else ""
            if official and "fund_valuation_profiles" in tables:
                db.row_factory = sqlite3.Row
                profile = db.execute(
                    "SELECT calendar, nav_disclosure_rule FROM fund_valuation_profiles WHERE code=?", (code,)
                ).fetchone()
                status = resolve_nav_status(metadata=dict(profile) if profile else None, nav_date=official, as_of=now)
                if status.status != STATUS_UNKNOWN_RULE and not status.auto_refresh_eligible:
                    # 已收到应披露的净值，或尚未进入下一披露窗口。QDII 周末无需重复探测。
                    return min(end, date.fromisoformat(official)), official
            return end, official

    def load(self, key: str, start: date, end: date, fetch: Fetch) -> DailySeries:
        # 同一序列的并发请求共用首次刷新。网络请求期间不占用 SQLite 写事务。
        with self._locks[hash(key) % len(self._locks)]:
            now = datetime.now(CHINA_TZ)
            end = min(end, _closed_day(key, now))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path)) as db:
                db.row_factory = sqlite3.Row
                db.execute("""CREATE TABLE IF NOT EXISTS daily_points (
                    series TEXT, day TEXT, value REAL NOT NULL, source TEXT NOT NULL,
                    PRIMARY KEY(series, day)) WITHOUT ROWID""")
                db.execute("""CREATE TABLE IF NOT EXISTS series_state (
                    series TEXT PRIMARY KEY, basis TEXT NOT NULL, queried_from TEXT NOT NULL,
                    latest TEXT NOT NULL, target TEXT NOT NULL, official TEXT NOT NULL,
                    checked REAL NOT NULL, failed_from TEXT) WITHOUT ROWID""")
                return self._read_or_refresh(db, key, start, end, now, fetch)

    def _read_or_refresh(
        self, db: sqlite3.Connection, key: str, start: date, end: date,
        now: datetime, fetch: Fetch,
    ) -> DailySeries:
        state = db.execute("SELECT * FROM series_state WHERE series=?", (key,)).fetchone()
        target, official = self._fund_target(key[5:], end, now) if key.startswith("fund:") else (end, "")
        first, last = start.isoformat(), target.isoformat()
        extend = not state or first < state["queried_from"]
        checked = (state and state["target"] == last and state["official"] == official
                   and now.timestamp() - state["checked"] < CHECK_INTERVAL.total_seconds())
        refresh = not state or (state["latest"] < last and not checked)
        basis = state["basis"] if state else ""
        failed = bool(state and state["failed_from"] and (extend or state["latest"] < last))
        if failed and checked and state["failed_from"] <= first:
            extend = False
        warnings: list[str] = []
        if extend or refresh:
            # 前补及尾补各重取一个边界点，允许上游修订。首个观测日可能晚于查询起日。
            lower = start if extend else date.fromisoformat(state["latest"])
            upper = end
            if not refresh:
                earliest = db.execute("SELECT MIN(day) FROM daily_points WHERE series=?", (key,)).fetchone()[0]
                upper = date.fromisoformat(earliest)
            try:
                incoming = fetch(lower, upper)
                replace = bool(state and incoming.basis != state["basis"])
                if replace and (lower != start or upper != end):
                    # 切换口径时重新查询整个窗口，禁止把单位净值接在累计净值后面。
                    lower, upper = start, end
                    incoming = fetch(lower, upper)
                    replace = incoming.basis != state["basis"]
                points = sorted({day: value for day, value in incoming.points
                                 if lower.isoformat() <= day <= upper.isoformat()
                                 and math.isfinite(value) and value > 0}.items())
                if not points or (replace and points[-1][0] < state["latest"]):
                    raise FundDataFetchError(f"{key}: 区间内无有效历史数据")
            except FundDataFetchError:
                if not state:
                    raise
                with db:
                    db.execute("""UPDATE series_state SET failed_from=?, checked=?, target=?, official=?
                                  WHERE series=?""", (first, now.timestamp(), last, official, key))
                failed = True
            else:
                warnings = incoming.warnings
                basis = incoming.basis
                queried_from = first if extend or replace else state["queried_from"]
                latest = points[-1][0]
                if state and not replace:
                    latest = max(latest, state["latest"])
                with db:
                    if replace:
                        db.execute("DELETE FROM daily_points WHERE series=?", (key,))
                    db.executemany("INSERT OR REPLACE INTO daily_points VALUES (?,?,?,?)",
                                   ((key, day, value, incoming.source) for day, value in points))
                    db.execute("INSERT OR REPLACE INTO series_state VALUES (?,?,?,?,?,?,?,NULL)",
                               (key, basis, queried_from, latest, last, official, now.timestamp()))
                failed = False
        rows = db.execute("""SELECT day, value, source FROM daily_points
                             WHERE series=? AND day BETWEEN ? AND ? ORDER BY day""",
                          (key, first, end.isoformat())).fetchall()
        if not rows:
            raise FundDataFetchError(f"{key}: 区间内无有效历史数据")
        if failed:
            warnings.append(f"{STALE_WARNING}，覆盖 {rows[0][0]} 至 {rows[-1][0]}")
        if basis == "unit_nav" and not any("单位净值" in w for w in warnings):
            warnings.append("累计净值缺失，历史走势改用单位净值（未计入分红）")
        return DailySeries([(row[0], row[1]) for row in rows], rows[-1][2], basis, warnings)
