"""Isolated storage and orchestration service for real-account portfolio analysis."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import sqlite3
import threading
import uuid
from collections.abc import Awaitable, Callable, Iterator
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

from ..simulation.rules import SHANGHAI
from ..fund_data import FundDataFetchError
from ..simulation.store import DEFAULT_SIMULATION_DB_PATH, SIMULATION_DB_ENV
from ..today_profit import beijing_now, beijing_today
from ..trading_calendar import CALENDAR_CN_STOCK
from .cash_ledger import CUTOFF_TIME, safe_is_trading_day
from .daily_brief import build_daily_brief
from .decision import evaluate_decision, holding_rows, summarize_allocation, weights_for_nav
from .decision_rules import RuleChangeInput, RuleSettings, cooling_off
from .engine import evaluate_portfolio_plan
from .models import FundingProfileInput, GenerateReportInput, empty_profile_payload
from .profit_calendar import build_profit_calendar_payload
from .public_catalog import DEFAULT_PUBLIC_CATALOG, PublicCatalog, build_public_evidence_bundle
from .readonly_main_db import (
    read_daily_brief_check,
    read_main_db_snapshot,
    read_profit_calendar_source,
    read_tracking_nav,
    read_tracking_records,
)
from .reconciliation import reconcile_funding
from .tracking import build_tracking
from .stub_model import (
    LOCAL_STUB_LABEL,
    LOCAL_STUB_MODEL_NAME,
    PUBLIC_MODEL_CONFIG,
    PublicModelReply,
    build_public_model_payload,
    local_public_stub,
    validate_public_model_reply,
)

PORTFOLIO_DB_ENV = "FUND_ANALYSIS_PORTFOLIO_DB_PATH"
DEFAULT_PORTFOLIO_DB_NAME = "portfolio_analysis.db"
REPORT_SCHEMA_VERSION = "portfolio_analysis_report.v1"
_SCHEMA_LOCK = threading.Lock()

SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS funding_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS portfolio_reports (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    request_hash TEXT NOT NULL,
    as_of TEXT NOT NULL,
    valid_until TEXT NOT NULL,
    created_at TEXT NOT NULL,
    source_signature TEXT NOT NULL,
    model_source TEXT NOT NULL,
    model_name TEXT NOT NULL,
    model_label TEXT NOT NULL,
    model_status TEXT NOT NULL,
    model_validation_json TEXT NOT NULL,
    summary_headline TEXT NOT NULL,
    report_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_portfolio_reports_created ON portfolio_reports(created_at DESC);
CREATE TABLE IF NOT EXISTS daily_brief_reports (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    request_hash TEXT NOT NULL,
    as_of TEXT NOT NULL,
    scope TEXT NOT NULL,
    fund_count INTEGER NOT NULL,
    report_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_daily_brief_reports_as_of ON daily_brief_reports(as_of DESC);
CREATE TABLE IF NOT EXISTS decision_rule_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    base_id INTEGER REFERENCES decision_rule_versions(id),
    state TEXT NOT NULL CHECK (state IN ('active', 'pending_effective', 'superseded')),
    created_at TEXT NOT NULL,
    effective_at TEXT,
    reason TEXT NOT NULL,
    settings_json TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_decision_one_active
    ON decision_rule_versions(state) WHERE state = 'active';
CREATE UNIQUE INDEX IF NOT EXISTS idx_decision_one_pending
    ON decision_rule_versions(state) WHERE state = 'pending_effective';
CREATE TABLE IF NOT EXISTS decision_reports (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    as_of TEXT NOT NULL,
    valid_until TEXT NOT NULL,
    rule_version_id INTEGER REFERENCES decision_rule_versions(id),
    status TEXT NOT NULL,
    report_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decision_cooling_off (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    trigger_date TEXT NOT NULL,
    until_date TEXT NOT NULL
);
COMMIT;
"""


class PortfolioConflictError(RuntimeError):
    pass


class PortfolioNotFoundError(LookupError):
    pass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_text(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _sha256_json(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _decision_tables(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'decision_rule_versions'"
    ).fetchone() is not None


def _rule_version(conn: sqlite3.Connection, state: str) -> dict[str, Any] | None:
    if not _decision_tables(conn):
        return None
    row = conn.execute("SELECT * FROM decision_rule_versions WHERE state = ?", (state,)).fetchone()
    if row is None:
        return None
    version = dict(row)
    version["settings"] = json.loads(version.pop("settings_json"))
    return version


def _profile_updated_at(conn: sqlite3.Connection) -> datetime | None:
    row = conn.execute("SELECT updated_at FROM funding_profile WHERE id = 1").fetchone()
    return datetime.fromisoformat(row["updated_at"]) if row else None


def _decorate_decision(
    report: dict[str, Any], version: dict[str, Any] | None, now: datetime, profile_updated_at: datetime | None,
) -> dict[str, Any]:
    reason = None
    if report["rule_version_id"] != (version["id"] if version else None):
        reason = "生效规则版本已更新"
    elif now >= datetime.fromisoformat(report["valid_until"]):
        reason = "建议已过有效期"
    elif profile_updated_at and profile_updated_at > datetime.fromisoformat(report["as_of"]):
        reason = "资金档案已更新"
    return {**report, "expired": reason is not None, "expired_reason": reason}


def _tracking_positions(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    trades: dict[str, list[dict[str, Any]]] = {}
    for trade in snapshot["personal_operations"]:
        trades.setdefault(trade["code"], []).append(trade)

    positions = []
    for row in holding_rows(snapshot):
        if Decimal(str(row.get("amount") or 0)) <= 0:
            continue
        code = row["code"]
        nav_date = row.get("amount_nav_date")
        shares = row.get("shares")
        if code in trades:
            # 日记不更新持仓，金额基准导入也保留原份额。没有独立的份额核对日期。
            shares = None
            # 自动推进只改变估值日，须用原始确认基准判断成交是否已被覆盖。
            baseline = row.get("nav_tracking") or {}
            basis_day = nav_date if row.get("amount_basis_source") == "manual" else baseline.get("nav_date")
            for trade in trades[code]:
                trade_day = trade.get("nav_date") or trade.get("confirmed_on")
                if (not trade_day or not basis_day or basis_day < trade_day
                        or (baseline and baseline["snapshot_date"] < (trade.get("confirmed_on") or ""))):
                    nav_date = None
                    break
        positions.append({"code": code, "amount": row["amount"], "nav_date": nav_date, "shares": shares})
    return positions


def resolve_portfolio_db_path(
    main_db_path: Path | str,
    *,
    explicit_path: Path | str | None = None,
    simulation_db_path: Path | str | None = None,
) -> Path:
    """Resolve isolated portfolio_analysis.db beside main_db_path, honoring env override."""
    main_resolved = Path(main_db_path).resolve()
    if explicit_path is not None:
        candidate = Path(explicit_path).resolve()
    else:
        env_raw = os.environ.get(PORTFOLIO_DB_ENV, "").strip()
        if env_raw:
            candidate = Path(env_raw).resolve()
        else:
            candidate = (main_resolved.parent / DEFAULT_PORTFOLIO_DB_NAME).resolve()

    simulation_resolved = Path(
        simulation_db_path or os.environ.get(SIMULATION_DB_ENV) or DEFAULT_SIMULATION_DB_PATH
    ).expanduser().resolve()
    for protected, label in ((main_resolved, "真实持仓主库"), (simulation_resolved, "模拟账本库")):
        same_file = candidate.exists() and protected.exists() and candidate.samefile(protected)
        sidecar = candidate.parent == protected.parent and candidate.name in {
            protected.name + suffix for suffix in ("-wal", "-shm", "-journal")
        }
        if candidate == protected or same_file or sidecar:
            raise ValueError(f"组合分析私有库不能指向{label}或其 SQLite 辅助文件")
    return candidate


def _source_signature(
    profile: Mapping[str, Any],
    main_snapshot: Mapping[str, Any],
    public_bundle: Mapping[str, Any],
) -> str:
    holdings_rows = [
        {
            "code": row.get("code"),
            "amount": row.get("amount"),
            "nav_date": row.get("nav_date"),
            "latest_nav": row.get("latest_nav"),
            "holding_profit": row.get("holding_profit"),
            "tracking_status": (row.get("nav_tracking") or {}).get("status"),
        }
        for row in (main_snapshot["holdings_payload"].get("rows") or [])
    ]
    quotes = [
        {
            "symbol": item.get("symbol"),
            "trade_date": item.get("trade_date"),
            "last_price": item.get("last_price"),
            "status": item.get("status"),
        }
        for item in public_bundle["markets"]
    ]
    return _sha256_json(
        {
            "profile_updated_at": profile.get("updated_at"),
            "holdings": holdings_rows,
            "quotes": quotes,
            "catalog_version": public_bundle["catalog_version"],
            **({"operations": [(row["id"], row["updated_at"]) for row in main_snapshot["personal_operations"]]}
               if profile.get("operations_start_on") else {}),
        }
    )


class PortfolioAnalysisService:
    """Manages lazy-created private DB, read-only main DB snapshots, and public stub runs."""

    def __init__(
        self,
        main_db_path: Path | str,
        *,
        portfolio_db_path: Path | str | None = None,
        simulation_db_path: Path | str | None = None,
        catalog: PublicCatalog = DEFAULT_PUBLIC_CATALOG,
        model: Callable[[dict[str, Any]], Awaitable[PublicModelReply]] = local_public_stub,
        clock: Callable[[], datetime] = _utc_now,
        timeout: float = 15.0,
    ) -> None:
        self.main_db_path = Path(main_db_path).resolve()
        self.portfolio_db_path = resolve_portfolio_db_path(
            self.main_db_path,
            explicit_path=portfolio_db_path,
            simulation_db_path=simulation_db_path,
        )
        self.catalog = catalog
        self.model = model
        self.clock = clock
        self.timeout = timeout
        self._lock = threading.Lock()
        self.read_cached_dossiers: Callable[[list[str]], dict[str, dict[str, Any]]] | None = None
        # 严格延迟创建：__init__ 不创建 portfolio_analysis.db

    def _connect_readonly_if_exists(self) -> sqlite3.Connection | None:
        if not self.portfolio_db_path.exists():
            return None
        conn = sqlite3.connect(f"{self.portfolio_db_path.as_uri()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        return conn

    def _connect_write(self) -> sqlite3.Connection:
        self.portfolio_db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.portfolio_db_path, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            with _SCHEMA_LOCK:
                # Serialise first-open conversion to WAL across service instances.
                conn.execute("PRAGMA journal_mode=WAL")
                conn.executescript(SCHEMA)
        except Exception:
            conn.close()
            raise
        return conn

    def get_profile(self) -> dict[str, Any]:
        conn = self._connect_readonly_if_exists()
        if conn is None:
            return empty_profile_payload()
        with contextlib.closing(conn):
            return self._read_profile(conn, _rule_version(conn, "active"))

    def get_profit_calendar(
        self,
        *,
        month: str | None = None,
        year: int | None = None,
        date_basis: str | None = None,
    ) -> dict[str, Any]:
        source = read_profit_calendar_source(self.main_db_path)
        today = beijing_today(beijing_now(self.clock()))
        return build_profit_calendar_payload(
            source["holdings"],
            source["baselines"],
            source["daily"],
            month=month,
            year=year,
            date_basis=date_basis,
            today=today,
        )

    @staticmethod
    def _read_profile(conn: sqlite3.Connection, version: dict[str, Any] | None) -> dict[str, Any]:
        data = empty_profile_payload()
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'funding_profile'").fetchone()
        row = conn.execute("SELECT payload_json, updated_at FROM funding_profile WHERE id = 1").fetchone() if exists else None
        if row is not None:
            data.update(json.loads(row["payload_json"]))
            data.update(exists=True, updated_at=row["updated_at"])
            data["cash_events"] = [
                {"recurrence": "once", "day_of_month": None, "end_date": None, "included_occurrence_date": None, **ev}
                for ev in data["cash_events"]
            ]
        if version is not None:
            data.update(cash_floor=version["settings"]["discipline"]["cash_floor"], cash_floor_locked=True)
        return data

    @contextlib.contextmanager
    def _read_daily_briefs(self) -> Iterator[sqlite3.Connection | None]:
        conn = self._connect_readonly_if_exists()
        if conn is None:
            yield None
            return
        with contextlib.closing(conn):
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'daily_brief_reports'"
            ).fetchone()
            yield conn if exists else None

    def list_daily_briefs(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._read_daily_briefs() as conn:
            if conn is None:
                return []
            return [dict(row) for row in conn.execute(
                """SELECT id, as_of, scope, fund_count FROM daily_brief_reports
                   ORDER BY as_of DESC, rowid DESC LIMIT ?""",
                (max(1, min(limit, 200)),),
            )]

    def get_daily_brief(self, report_id: str) -> dict[str, Any]:
        with self._read_daily_briefs() as conn:
            row = conn.execute(
                "SELECT report_json FROM daily_brief_reports WHERE id = ?", (report_id,),
            ).fetchone() if conn is not None else None
        if row is None:
            raise PortfolioNotFoundError("找不到这份分析报告")
        report = json.loads(row["report_json"])
        return {
            **report,
            "post_hoc_check": read_daily_brief_check(self.main_db_path, report, now=self.clock()),
        }

    def generate_daily_brief(self, idempotency_key: str, codes: list[str] | None) -> dict[str, Any]:
        codes = sorted(set(codes)) if codes is not None else None
        req_hash = _sha256_json({"fund_codes": codes})
        lookup = "SELECT request_hash, report_json FROM daily_brief_reports WHERE idempotency_key = ?"
        with self._read_daily_briefs() as conn:
            existing = conn.execute(lookup, (idempotency_key,)).fetchone() if conn is not None else None
        if existing is None:
            as_of = beijing_now(self.clock())
            snapshot = read_main_db_snapshot(self.main_db_path, now=as_of, include_brief_evidence=True)
            report = {"id": f"brief_{uuid.uuid4().hex}", **build_daily_brief(snapshot, codes, as_of)}
            with self._lock, contextlib.closing(self._connect_write()) as conn:
                # The unique key resolves simultaneous requests across workers.
                conn.execute(
                    """INSERT INTO daily_brief_reports
                       (id, idempotency_key, request_hash, as_of, scope, fund_count, report_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(idempotency_key) DO NOTHING""",
                    (report["id"], idempotency_key, req_hash, report["as_of"],
                     report["scope"], len(report["funds"]), _encode(report)),
                )
                existing = conn.execute(lookup, (idempotency_key,)).fetchone()
        assert existing is not None
        if existing["request_hash"] != req_hash:
            raise PortfolioConflictError("同一 Idempotency-Key 不能用于不同参数的分析请求")
        return json.loads(existing["report_json"])

    def save_profile(self, payload: FundingProfileInput) -> dict[str, Any]:
        expected = payload.expected_updated_at
        stored_data = payload.model_dump(exclude={"expected_updated_at"})
        with self._lock, contextlib.closing(self._connect_write()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                now_text = _utc_text(beijing_now(self.clock()))
                version = _rule_version(conn, "active")
                if version is not None:
                    floor = version["settings"]["discipline"]["cash_floor"]
                    if "cash_floor" in payload.model_fields_set and (
                        payload.cash_floor is None or Decimal(payload.cash_floor) != Decimal(floor)
                    ):
                        raise PortfolioConflictError("现金保留线已由生效规则管理，请在规则管理中确认修改")
                    stored_data["cash_floor"] = floor
                existing = conn.execute("SELECT updated_at, payload_json FROM funding_profile WHERE id = 1").fetchone()
                if existing is not None:
                    if expected is not None and existing["updated_at"] != expected:
                        raise PortfolioConflictError("资金档案已在其他窗口更新，请刷新后重新保存")
                    if "operations_start_on" not in payload.model_fields_set:
                        stored_data["operations_start_on"] = json.loads(existing["payload_json"]).get("operations_start_on")
                    conn.execute(
                        "UPDATE funding_profile SET payload_json = ?, updated_at = ? WHERE id = 1",
                        (_encode(stored_data), now_text),
                    )
                else:
                    if expected is not None:
                        raise PortfolioConflictError("资金档案版本不一致，请刷新后重试")
                    conn.execute(
                        "INSERT INTO funding_profile (id, payload_json, updated_at) VALUES (1, ?, ?)",
                        (_encode(stored_data), now_text),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return {
            **empty_profile_payload(),
            **stored_data,
            "cash_floor_locked": version is not None,
            "exists": True,
            "updated_at": now_text,
        }

    def _cooling_state(self, settings: RuleSettings, now: datetime, *,
                       snapshot: dict[str, Any] | None = None, conn: sqlite3.Connection | None = None,
                       persist: bool = False) -> dict[str, Any]:
        if snapshot is None:
            snapshot = read_main_db_snapshot(self.main_db_path, now=now, include_decision_history=True)
        weights = weights_for_nav(snapshot)
        state = cooling_off(snapshot["decision_nav_history"], weights, now, settings)
        state["has_holdings"] = bool(weights)
        if conn is not None and _decision_tables(conn):
            saved = conn.execute("SELECT trigger_date, until_date FROM decision_cooling_off WHERE id = 1").fetchone()
            if saved and saved["until_date"] > (state["until"] or ""):
                until = date.fromisoformat(saved["until_date"])
                state.update(trigger_date=saved["trigger_date"], until=saved["until_date"],
                             active=now.date() <= until,
                             first_confirmation_date=(until + timedelta(days=1)).isoformat())
            if persist and state["active"]:
                conn.execute(
                    """INSERT INTO decision_cooling_off (id, trigger_date, until_date) VALUES (1, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET trigger_date = excluded.trigger_date,
                       until_date = excluded.until_date WHERE excluded.until_date > decision_cooling_off.until_date""",
                    (state["trigger_date"], state["until"]),
                )
        return state

    def decision_rules(self) -> dict[str, Any]:
        conn = self._connect_readonly_if_exists()
        active = pending = None
        history: list[dict[str, Any]] = []
        now = beijing_now(self.clock())
        state = None
        if conn is not None:
            with contextlib.closing(conn):
                conn.execute("BEGIN")
                active = _rule_version(conn, "active")
                pending = _rule_version(conn, "pending_effective")
                if _decision_tables(conn):
                    history = [dict(row) for row in conn.execute(
                        "SELECT id, state, reason, created_at, effective_at FROM decision_rule_versions ORDER BY id DESC"
                    )]
                settings = RuleSettings.model_validate(active["settings"]) if active else RuleSettings()
                state = self._cooling_state(settings, now, conn=conn)
        return {"defaults": RuleSettings().model_dump(mode="json"), "active": active, "pending": pending,
                "history": history, "cooling_off": state or self._cooling_state(RuleSettings(), now)}

    def change_decision_rules(self, change: RuleChangeInput) -> int:
        now = beijing_now(self.clock())
        with self._lock, contextlib.closing(self._connect_write()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            active = _rule_version(conn, "active")
            if change.base_version_id != (active["id"] if active else None):
                raise PortfolioConflictError("生效规则已更新，请重新比较后确认")
            before = RuleSettings.model_validate(active["settings"]) if active else RuleSettings()
            if active and before == change.settings:
                raise ValueError("规则没有变化")
            discipline_changed = (
                before.discipline != change.settings.discipline
                or before.drop_5d_pct != change.settings.drop_5d_pct
                or before.drawdown_20d_pct != change.settings.drawdown_20d_pct
                or before.cooling_days != change.settings.cooling_days
            )
            if (not active or discipline_changed) and not change.confirm_discipline:
                raise ValueError("请单独确认纪律和冷静期设置")
            if (not active or before.strategy != change.settings.strategy) and not change.confirm_review:
                raise ValueError("请确认本次属于定期复查并已比较新旧策略")
            state = self._cooling_state(before, now, conn=conn, persist=True)
            deferred = state["active"] or (active and state["has_holdings"] and not state["coverage_ready"])
            conn.execute("UPDATE decision_rule_versions SET state = 'superseded' WHERE state = 'pending_effective'")
            if not deferred:
                conn.execute("UPDATE decision_rule_versions SET state = 'superseded' WHERE state = 'active'")
            row = conn.execute(
                """INSERT INTO decision_rule_versions (base_id, state, created_at, effective_at, reason, settings_json)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (change.base_version_id, "pending_effective" if deferred else "active", _utc_text(now),
                 None if deferred else _utc_text(now), change.reason, _encode(change.settings.model_dump(mode="json"))),
            )
            assert row.lastrowid is not None
            return row.lastrowid

    def confirm_pending_rules(self, version_id: int) -> None:
        now = beijing_now(self.clock())
        with self._lock, contextlib.closing(self._connect_write()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            active = _rule_version(conn, "active")
            pending = _rule_version(conn, "pending_effective")
            if active and active["id"] == version_id:
                return
            if not pending or pending["id"] != version_id or pending["base_id"] != (active["id"] if active else None):
                raise PortfolioConflictError("待生效规则已更新，请重新核对")
            before = RuleSettings.model_validate(active["settings"]) if active else RuleSettings()
            state = self._cooling_state(before, now, conn=conn, persist=True)
            if state["active"]:
                raise PortfolioConflictError(f"冷静期至 {state['until']}，期满后再确认")
            if active and state["has_holdings"] and not state["coverage_ready"]:
                raise PortfolioConflictError("官方净值观测不足，冷静期状态待核对")
            conn.execute("UPDATE decision_rule_versions SET state = 'superseded' WHERE state = 'active'")
            conn.execute("UPDATE decision_rule_versions SET state = 'active', effective_at = ? WHERE id = ?",
                         (_utc_text(now), version_id))

    def generate_decision(self, key: str) -> dict[str, Any]:
        with self._lock, contextlib.closing(self._connect_write()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            now = beijing_now(self.clock())
            active = _rule_version(conn, "active")
            existing = conn.execute("SELECT report_json FROM decision_reports WHERE idempotency_key = ?", (key,)).fetchone()
            if existing:
                return _decorate_decision(json.loads(existing["report_json"]), active, now, _profile_updated_at(conn))
            saved_profile = self._read_profile(conn, active)
            snapshot = read_main_db_snapshot(self.main_db_path, now=now, include_decision_history=True,
                                             operations_start_on=saved_profile.get("operations_start_on"))
            profile = reconcile_funding(saved_profile, snapshot["personal_operations"], now.date())
            settings = RuleSettings.model_validate(active["settings"]) if active else None
            codes = {spec.code for spec in self.catalog.candidates} | {row["code"] for row in holding_rows(snapshot)}
            codes.update(row["fund_code"] for row in profile["channel_conditions"])
            codes.update(row["fund_code"] for row in profile["recurring_plans"])
            dossiers = self._read_public_catalog_dossiers(sorted(codes))
            bundle = build_public_evidence_bundle(
                catalog=self.catalog, market_quotes_payload=snapshot["holdings_payload"]["market_quotes"],
                market_snapshots_by_code=snapshot["market_snapshots_by_code"], metadata_by_code=snapshot["metadata_by_code"],
                as_of_iso=_utc_text(now), dossiers_by_code=dossiers,
            )
            cutoff = datetime.combine(now.date(), CUTOFF_TIME, SHANGHAI)
            midnight = datetime.combine(now.date() + timedelta(days=1), time.min, SHANGHAI)
            valid_until = min(now + timedelta(minutes=30), cutoff if now < cutoff else midnight)
            report = {
                "id": f"decision_{uuid.uuid4().hex[:16]}",
                "as_of": now.isoformat(), "valid_until": valid_until.isoformat(),
                "rule_version_id": active["id"] if active else None,
                "rule_version_number": active["id"] if active else None,
                "rule_snapshot": active["settings"] if active else None,
                "tracking_basis": {
                    "starting_cash": profile.get("starting_cash"),
                    "positions": _tracking_positions(snapshot),
                    "journal_ids": [row["id"] for row in snapshot["personal_operations"]],
                },
                "cooling_off_state": self._cooling_state(settings or RuleSettings(), now, snapshot=snapshot,
                                                         conn=conn, persist=True),
                **evaluate_decision(rules=settings, profile=profile, snapshot=snapshot,
                                    public_bundle=bundle, dossiers=dossiers, now=now),
            }
            conn.execute(
                """INSERT INTO decision_reports (id, idempotency_key, as_of, valid_until, rule_version_id, status, report_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (report["id"], key, report["as_of"], report["valid_until"], report["rule_version_id"],
                 report["status"], _encode(report)),
            )
            return _decorate_decision(report, active, now, _profile_updated_at(conn))

    def list_decisions(self) -> list[dict[str, Any]]:
        conn = self._connect_readonly_if_exists()
        if conn is None:
            return []
        now = beijing_now(self.clock())
        with contextlib.closing(conn):
            if not _decision_tables(conn):
                return []
            conn.execute("BEGIN")
            active = _rule_version(conn, "active")
            rows = conn.execute(
                """SELECT id, as_of, valid_until, rule_version_id, status
                   FROM decision_reports ORDER BY rowid DESC LIMIT 20"""
            )
            updated_at = _profile_updated_at(conn)
            return [_decorate_decision(dict(row), active, now, updated_at) for row in rows]

    def get_decision(self, report_id: str) -> dict[str, Any]:
        conn = self._connect_readonly_if_exists()
        if conn is not None:
            with contextlib.closing(conn):
                conn.execute("BEGIN")
                if _decision_tables(conn):
                    row = conn.execute("SELECT report_json FROM decision_reports WHERE id = ?", (report_id,)).fetchone()
                    if row:
                        return _decorate_decision(
                            json.loads(row["report_json"]),
                            _rule_version(conn, "active"),
                            beijing_now(self.clock()),
                            _profile_updated_at(conn),
                        )
        raise PortfolioNotFoundError("找不到这条历史决策")

    def track_decision(self, fetch_nav: Callable[[str, str, str], list[dict[str, Any]]], *,
                       report_id: str | None = None, action: str | None = None,
                       operation_id: int | None = None) -> dict[str, Any]:
        if operation_id is not None:
            records = read_tracking_records(self.main_db_path, operation_id=operation_id, include_linked=True)
            if not records:
                raise PortfolioNotFoundError("找不到这笔成交日记")
            report_id, action = records[0].get("decision_id"), records[0].get("decision_action")
        else:
            records = []
        report = self.get_decision(report_id) if report_id else None
        if report:
            if not report.get(action):
                raise PortfolioNotFoundError("找不到这条建议的操作")
            if operation_id is None:
                records = read_tracking_records(self.main_db_path, decision_id=report_id, action=action)
        today_date = beijing_now(self.clock()).date()
        today = today_date.isoformat()
        expected_latest = today_date - timedelta(days=1)
        for offset in range(1, 10):
            candidate = today_date - timedelta(days=offset)
            if safe_is_trading_day(CALENDAR_CN_STOCK, candidate) is True:
                expected_latest = candidate
                break
        required: dict[str, set[str]] = {}
        for row in records:
            if day := row.get("nav_date"):
                required.setdefault(row["code"], set()).add(day)
        if report and report[action].get("fund_code"):
            days = required.setdefault(report[action]["fund_code"], set())
            if target := (report[action].get("timing") or {}).get("effective_trade_date"):
                days.add(target)

        def load_history(codes, start, end):
            histories = read_tracking_nav(self.main_db_path, codes, start, end)
            latest_local = max((row["FSRQ"] for rows in histories.values() for row in rows), default="")
            target_latest = min(end, max(latest_local, expected_latest.isoformat()))
            for code in sorted(codes):
                local_rows = histories.get(code) or []
                local_dates = {row["FSRQ"] for row in local_rows}
                local_max = max(local_dates, default="")
                needs_fetch = (
                    not local_rows
                    or bool(required.get(code, set()) - local_dates)
                    or (target_latest and local_max < target_latest)
                )
                if not needs_fetch:
                    continue
                try:
                    public_rows = fetch_nav(code, start, end)
                except (FundDataFetchError, KeyError, TypeError, ValueError):
                    continue
                if public_rows:
                    merged = {row["FSRQ"]: row for row in local_rows}
                    for row in public_rows:
                        if row.get("FSRQ"):
                            merged[row["FSRQ"]] = row
                    histories[code] = [merged[day] for day in sorted(merged)]
            return histories

        return build_tracking(report=report, action=action, operations=records, today=today, load_history=load_history)

    def list_reports(self, *, limit: int = 30) -> list[dict[str, Any]]:
        conn = self._connect_readonly_if_exists()
        if conn is None:
            return []
        now = self.clock()
        now_text = _utc_text(now)
        current_sig = self._current_signature(now)
        with contextlib.closing(conn):
            rows = conn.execute(
                """SELECT id, as_of, valid_until, created_at, source_signature,
                          model_source, model_name, model_label, model_status,
                          summary_headline
                   FROM portfolio_reports
                   ORDER BY created_at DESC, rowid DESC
                   LIMIT ?""",
                (limit,),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            expired = (now_text >= row["valid_until"]) or (
                current_sig is not None and row["source_signature"] != current_sig
            )
            items.append(
                {
                    "id": row["id"],
                    "as_of": row["as_of"],
                    "valid_until": row["valid_until"],
                    "created_at": row["created_at"],
                    "model_source": row["model_source"],
                    "model_name": row["model_name"],
                    "model_label": row["model_label"],
                    "model_status": row["model_status"],
                    "summary_headline": row["summary_headline"],
                    "expired": expired,
                }
            )
        return items

    def get_report(self, report_id: str) -> dict[str, Any]:
        conn = self._connect_readonly_if_exists()
        if conn is None:
            raise PortfolioNotFoundError("未找到组合分析报告")
        with contextlib.closing(conn):
            row = conn.execute(
                "SELECT * FROM portfolio_reports WHERE id = ?",
                (report_id,),
            ).fetchone()
        if row is None:
            raise PortfolioNotFoundError("未找到组合分析报告")
        return self._decorate_report_row(row, self.clock())

    def _read_public_catalog_dossiers(self, codes: list[str] | None = None) -> dict[str, dict[str, Any]]:
        """Read-only lookup of cached public dossiers strictly for catalog candidates."""
        try:
            catalog_codes = codes if codes is not None else [spec.code for spec in self.catalog.candidates]
            if self.read_cached_dossiers is not None:
                return self.read_cached_dossiers(catalog_codes)
            from ..fund_dossier import FundDossierStore

            store = FundDossierStore(
                self.main_db_path,
                portfolio_db_path=self.portfolio_db_path,
            )
            return store.get_many(catalog_codes)
        except Exception:
            return {}

    def _current_signature(self, now: datetime) -> str | None:
        try:
            profile = self.get_profile()
            main_snapshot = read_main_db_snapshot(self.main_db_path, now=now,
                                                 operations_start_on=profile.get("operations_start_on"))
            public_bundle = build_public_evidence_bundle(
                catalog=self.catalog,
                market_quotes_payload=main_snapshot["holdings_payload"]["market_quotes"],
                market_snapshots_by_code=main_snapshot["market_snapshots_by_code"],
                metadata_by_code=main_snapshot["metadata_by_code"],
                as_of_iso=_utc_text(now),
                dossiers_by_code=self._read_public_catalog_dossiers(),
            )
            return _source_signature(profile, main_snapshot, public_bundle)
        except Exception:
            return None

    def _decorate_report_row(self, row: sqlite3.Row, now: datetime) -> dict[str, Any]:
        stored = json.loads(row["report_json"])
        now_text = _utc_text(now)
        expired_reasons: list[str] = []
        if now_text >= row["valid_until"]:
            expired_reasons.append("已超过本份快照默认有效期")
        current_sig = self._current_signature(now)
        if current_sig is not None and row["source_signature"] != current_sig:
            expired_reasons.append("持仓、行情或资金档案在生成后已更新")
        return {
            **stored,
            "expired": bool(expired_reasons),
            "expired_reasons": expired_reasons,
            "server_time": now_text,
        }

    async def _invoke_model(self, payload: dict[str, Any]) -> PublicModelReply:
        return await asyncio.wait_for(self.model(payload), timeout=self.timeout)

    def _run_public_model(
        self, public_payload: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str, str | None, str, str, dict[str, Any]]:
        model_name = LOCAL_STUB_MODEL_NAME
        model_source = "local_stub"
        try:
            reply = asyncio.run(self._invoke_model(public_payload))
        except TimeoutError:
            return (
                None,
                "timeout",
                "公开资料解读响应超时，已保留后端完整现金与方案测算。",
                model_source,
                model_name,
                {"passed": False, "reason": "timeout"},
            )
        except Exception as exc:
            return (
                None,
                "model_failed",
                f"公开资料解读调用失败（{exc.__class__.__name__}），已保留后端完整现金与方案测算。",
                model_source,
                model_name,
                {"passed": False, "reason": "model_failed"},
            )

        if not isinstance(reply, PublicModelReply):
            return (
                None,
                "invalid_output",
                "模型返回类型无效，已保留后端完整现金与方案测算。",
                model_source,
                model_name,
                {"passed": False, "reason": "invalid_reply_type"},
            )

        model_name = reply.model_name or LOCAL_STUB_MODEL_NAME
        model_source = reply.model_source or "local_stub"
        try:
            validated = validate_public_model_reply(reply.body, public_payload)
        except (ValueError, TypeError, AttributeError, RecursionError) as exc:
            return (
                None,
                "invalid_output",
                f"公开资料解读未通过证据与字段校验（{exc}），已保留后端完整现金与方案测算。",
                model_source,
                model_name,
                {"passed": False, "reason": str(exc)},
            )
        return (
            validated,
            "ok",
            None,
            model_source,
            model_name,
            {"passed": True, "reason": "ok"},
        )

    def generate_report(
        self,
        idempotency_key: str,
        request_input: GenerateReportInput | None = None,
    ) -> dict[str, Any]:
        req_data = (request_input or GenerateReportInput()).model_dump()
        req_hash = _sha256_json(req_data)

        # 快速路径：已有同幂等键则直接按原冻结快照返回
        existing_conn = self._connect_readonly_if_exists()
        if existing_conn is not None:
            with contextlib.closing(existing_conn):
                existing = existing_conn.execute(
                    "SELECT * FROM portfolio_reports WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
            if existing is not None:
                if existing["request_hash"] != req_hash:
                    raise PortfolioConflictError("同一 Idempotency-Key 不能用于不同参数的分析请求")
                return self._decorate_report_row(existing, self.clock())

        now = self.clock()
        as_of_text = _utc_text(now)
        local_now = now.astimezone(SHANGHAI)
        next_midnight = datetime.combine(local_now.date() + timedelta(days=1), time.min, SHANGHAI)
        valid_candidates = [now + timedelta(minutes=30), next_midnight.astimezone(timezone.utc)]
        if (
            safe_is_trading_day(CALENDAR_CN_STOCK, local_now.date()) is True
            and local_now.time() < CUTOFF_TIME
        ):
            today_cutoff = datetime.combine(local_now.date(), CUTOFF_TIME, SHANGHAI).astimezone(timezone.utc)
            valid_candidates.append(today_cutoff)
        valid_until = min(valid_candidates)
        valid_until_text = _utc_text(valid_until)

        saved_profile = self.get_profile()
        # 严格只读事务冻结主库快照（绝不调用 LocalStorage 初始化）
        main_snapshot = read_main_db_snapshot(self.main_db_path, now=now,
                                             operations_start_on=saved_profile.get("operations_start_on"))
        profile = reconcile_funding(saved_profile, main_snapshot["personal_operations"], local_now.date())
        public_bundle = build_public_evidence_bundle(
            catalog=self.catalog,
            market_quotes_payload=main_snapshot["holdings_payload"]["market_quotes"],
            market_snapshots_by_code=main_snapshot["market_snapshots_by_code"],
            metadata_by_code=main_snapshot["metadata_by_code"],
            as_of_iso=as_of_text,
            dossiers_by_code=self._read_public_catalog_dossiers(),
        )
        # 严格公开资料模式：只传独立公开候选池与公开市场/规则证据
        public_model_payload = build_public_model_payload(public_bundle)
        model_views, model_status, model_error, model_source, model_name, validation_info = (
            self._run_public_model(public_model_payload)
        )
        model_label = LOCAL_STUB_LABEL if model_source == "local_stub" else model_name

        evaluated = evaluate_portfolio_plan(
            profile=profile,
            main_snapshot=main_snapshot,
            public_bundle=public_bundle,
            model_views=model_views,
            model_status=model_status,
            model_error=model_error,
            as_of=now,
        )
        allocation_codes = sorted(
            {row["code"] for row in holding_rows(main_snapshot)}
            | {row["fund_code"] for row in profile.get("channel_conditions") or []}
        )
        allocation_dossiers = self._read_public_catalog_dossiers(allocation_codes) if allocation_codes else {}
        allocation_summary = summarize_allocation(
            profile=profile,
            snapshot=main_snapshot,
            dossiers=allocation_dossiers,
        )
        sig = _source_signature(saved_profile, main_snapshot, public_bundle)
        report_id = f"pa_{uuid.uuid4().hex[:16]}"
        headline = evaluated["hero"]["next_step_headline"]

        frozen_report = {
            "schema_version": REPORT_SCHEMA_VERSION,
            "id": report_id,
            "as_of": as_of_text,
            "valid_until": valid_until_text,
            "created_at": as_of_text,
            "note": req_data.get("note"),
            "data_scope": "public_catalog_only",
            "model_source": model_source,
            "model_name": model_name,
            "model_label": model_label,
            "model_config": PUBLIC_MODEL_CONFIG,
            "model_status": model_status,
            "model_error": model_error,
            "model_validation": validation_info,
            "catalog_version": public_bundle["catalog_version"],
            "allocation": allocation_summary,
            "profile_snapshot": {
                "exists": profile["exists"],
                "starting_cash": profile["starting_cash"],
                "cash_verified_at": profile["cash_verified_at"],
                "cash_floor": profile["cash_floor"],
                "one_time_budget": profile["one_time_budget"],
                "monthly_extra_budget": profile["monthly_extra_budget"],
                "horizon_end_date": profile["horizon_end_date"],
                "salary_delay_days": profile.get("salary_delay_days", 2),
                "redemption_delay_days": profile.get("redemption_delay_days", 2),
                "investment_horizon": profile["investment_horizon"],
                "risk_preference": profile["risk_preference"],
                "updated_at": profile["updated_at"],
            },
            **evaluated,
        }

        with self._lock, contextlib.closing(self._connect_write()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    "SELECT * FROM portfolio_reports WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    conn.execute("ROLLBACK")
                    if existing["request_hash"] != req_hash:
                        raise PortfolioConflictError("同一 Idempotency-Key 不能用于不同参数的分析请求")
                    return self._decorate_report_row(existing, self.clock())
                conn.execute(
                    """INSERT INTO portfolio_reports (
                        id, idempotency_key, request_hash, as_of, valid_until, created_at,
                        source_signature, model_source, model_name, model_label,
                        model_status, model_validation_json, summary_headline, report_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        report_id,
                        idempotency_key,
                        req_hash,
                        as_of_text,
                        valid_until_text,
                        as_of_text,
                        sig,
                        model_source,
                        model_name,
                        model_label,
                        model_status,
                        _encode(validation_info),
                        headline,
                        _encode(frozen_report),
                    ),
                )
                conn.execute("COMMIT")
                row = conn.execute(
                    "SELECT * FROM portfolio_reports WHERE id = ?",
                    (report_id,),
                ).fetchone()
            except Exception:
                conn.execute("ROLLBACK")
                raise
        assert row is not None
        return self._decorate_report_row(row, self.clock())
