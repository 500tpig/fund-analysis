"""确认金额基准的净值比例计算；不生成份额、成本或交易。"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Mapping, Sequence

from .fund_data import CHINA_TZ

CENT = Decimal("0.01")


def number(value: Any) -> Decimal:
    if isinstance(value, bool) or value in (None, ""):
        raise ValueError("净值或金额缺失")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("净值或金额无效") from exc
    if not result.is_finite():
        raise ValueError("净值或金额必须有限")
    return result


def money(value: Decimal) -> str:
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def nav_return_pct(value: Any) -> Decimal | None:
    return None if value in (None, "", "--") else number(value)


def validate_nav_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """保留官方原始行；拒绝重复日期、非法单位净值和非有限涨幅。"""
    result = []
    seen = set()
    for item in rows:
        row = dict(item)
        day = date.fromisoformat(str(row["FSRQ"])).isoformat()
        if day in seen or number(row.get("DWJZ")) <= 0:
            raise ValueError(f"{day}: 重复日期或无效单位净值")
        nav_return_pct(row.get("JZZZL"))
        if row.get("LJJZ") not in (None, "", "--"):
            number(row["LJJZ"])
        seen.add(day)
        result.append(row)
    return sorted(result, key=lambda row: row["FSRQ"])


def calculate_nav_updates(
    baseline: Mapping[str, Any], rows: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], str | None]:
    rows = validate_nav_rows(rows)
    start = str(baseline["nav_date"])
    rows = [row for row in rows if row["FSRQ"] >= start]
    if not rows or rows[0]["FSRQ"] != start:
        return [], "baseline_nav_missing"
    base_nav = number(baseline["nav"])
    if number(rows[0]["DWJZ"]) != base_nav:
        return [], "baseline_nav_revised"
    amount = number(baseline["amount"])
    profit = number(baseline["holding_profit"]) if baseline["holding_profit"] is not None else None
    updates = []
    for previous, row in zip(rows, rows[1:]):
        nav, prev_nav = number(row["DWJZ"]), number(previous["DWJZ"])
        # 分红/拆分会改变单位净值与金额的关系，必须重新确认基准。
        if row.get("FHSP"):
            return updates, "distribution_or_split"
        accumulated = [item.get("LJJZ") for item in (previous, row)]
        if all(value not in (None, "", "--") for value in accumulated):
            if abs((number(accumulated[1]) - nav) - (number(accumulated[0]) - prev_nav)) > Decimal("0.0002"):
                return updates, "distribution_or_split"
        rate = nav_return_pct(row.get("JZZZL"))
        if rate is not None and abs((nav / prev_nav - 1) * 100 - rate) > Decimal("0.05"):
            return updates, "nav_return_mismatch"
        current = amount * nav / base_nav
        updates.append({
            "nav_date": row["FSRQ"], "nav": str(nav),
            "previous_nav_date": previous["FSRQ"], "previous_nav": str(prev_nav),
            "amount": money(current),
            "daily_profit": money(amount * (nav - prev_nav) / base_nav),
            "holding_profit": money(profit + current - amount) if profit is not None else None,
            "return_pct": str(rate) if rate is not None else None,
        })
    return updates, None


def read_fund_nav_updates(conn: sqlite3.Connection, day: date) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute("""
        SELECT u.code, u.nav_date, u.first_seen_at, (
            SELECT d.daily_profit FROM holding_nav_daily d
            JOIN holding_nav_baselines b ON b.id = d.baseline_id
            JOIN holdings h ON h.id = b.holding_id AND h.code = b.code
            WHERE b.code = u.code AND b.invalidated_at IS NULL AND d.nav_date = u.nav_date
            ORDER BY b.id DESC LIMIT 1
        ) AS profit, (
            SELECT d.return_pct FROM holding_nav_daily d
            JOIN holding_nav_baselines b ON b.id = d.baseline_id
            JOIN holdings h ON h.id = b.holding_id AND h.code = b.code
            WHERE b.code = u.code AND b.invalidated_at IS NULL AND d.nav_date = u.nav_date
            ORDER BY b.id DESC LIMIT 1
        ) AS verified_return_pct
        FROM fund_nav_updates u WHERE u.first_seen_at >= ? AND u.first_seen_at < ?
        """, (day.isoformat(), (day + timedelta(days=1)).isoformat()))]


def read_retroactive_verifications(conn: sqlite3.Connection, day: date) -> list[dict[str, Any]]:
    """返回今日完成核对、但净值首次收到日早于今日的跨日补核对记录。"""
    rows = conn.execute("""
        SELECT b.code, d.nav_date, u.first_seen_at, d.updated_at AS verified_at, d.daily_profit AS profit
        FROM holding_nav_daily d
        JOIN holding_nav_baselines b ON b.id = d.baseline_id
        JOIN holdings h ON h.id = b.holding_id AND h.code = b.code
        JOIN fund_nav_updates u ON u.code = b.code AND u.nav_date = d.nav_date
        WHERE b.invalidated_at IS NULL AND b.status = 'ready' AND u.first_seen_at < ?
        ORDER BY d.nav_date DESC, b.code ASC
        """, (day.isoformat(),)).fetchall()
    results: list[dict[str, Any]] = []
    for row in rows:
        verified_raw = str(row["verified_at"] or "").strip()
        if not verified_raw:
            continue
        try:
            verified_day = datetime.fromisoformat(verified_raw.replace("Z", "+00:00")).astimezone(CHINA_TZ).date()
        except ValueError:
            continue
        if verified_day != day:
            continue
        results.append({
            "code": str(row["code"]),
            "nav_date": str(row["nav_date"]),
            "first_seen_date": str(row["first_seen_at"] or "")[:10] or None,
            "verified_at": verified_raw,
            "profit": str(row["profit"]),
        })
    return results
