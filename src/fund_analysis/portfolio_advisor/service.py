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
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from ..simulation.rules import SHANGHAI
from ..simulation.store import DEFAULT_SIMULATION_DB_PATH, SIMULATION_DB_ENV
from ..today_profit import beijing_now
from ..trading_calendar import CALENDAR_CN_STOCK
from .cash_ledger import CUTOFF_TIME, safe_is_trading_day
from .daily_brief import build_daily_brief
from .engine import evaluate_portfolio_plan
from .models import FundingProfileInput, GenerateReportInput, empty_profile_payload
from .public_catalog import DEFAULT_PUBLIC_CATALOG, PublicCatalog, build_public_evidence_bundle
from .readonly_main_db import read_daily_brief_check, read_main_db_snapshot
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

SCHEMA = """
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
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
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
            row = conn.execute("SELECT payload_json, updated_at FROM funding_profile WHERE id = 1").fetchone()
            if row is None:
                return empty_profile_payload()
            data = json.loads(row["payload_json"])
            raw_events = data.get("cash_events") or []
            normalized_events = [
                {
                    "recurrence": "once",
                    "day_of_month": None,
                    "end_date": None,
                    "included_occurrence_date": None,
                    **ev,
                }
                for ev in raw_events
            ]
            return {
                **empty_profile_payload(),
                **data,
                "cash_events": normalized_events,
                "exists": True,
                "updated_at": row["updated_at"],
            }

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
        now_text = _utc_text(self.clock())
        expected = payload.expected_updated_at
        stored_data = payload.model_dump(exclude={"expected_updated_at"})
        with self._lock, contextlib.closing(self._connect_write()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute("SELECT updated_at FROM funding_profile WHERE id = 1").fetchone()
                if existing is not None:
                    if expected is not None and existing["updated_at"] != expected:
                        raise PortfolioConflictError("资金档案已在其他窗口更新，请刷新后重新保存")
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
            "exists": True,
            "updated_at": now_text,
        }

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

    def _read_public_catalog_dossiers(self) -> dict[str, dict[str, Any]]:
        """Read-only lookup of cached public dossiers strictly for catalog candidates."""
        try:
            from ..fund_dossier import FundDossierStore

            store = FundDossierStore(
                self.main_db_path,
                portfolio_db_path=self.portfolio_db_path,
            )
            catalog_codes = [spec.code for spec in self.catalog.candidates]
            return store.get_many(catalog_codes)
        except Exception:
            return {}

    def _current_signature(self, now: datetime) -> str | None:
        try:
            profile = self.get_profile()
            main_snapshot = read_main_db_snapshot(self.main_db_path, now=now)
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

        profile = self.get_profile()
        # 严格只读事务冻结主库快照（绝不调用 LocalStorage 初始化）
        main_snapshot = read_main_db_snapshot(self.main_db_path, now=now)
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
        sig = _source_signature(profile, main_snapshot, public_bundle)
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
