from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from ..fund_data import (
    CHINA_TZ,
    DOMESTIC_DATED_ESTIMATE_SOURCES,
    FundIntradayEstimate,
    FundMarketData,
    is_cdb_carry_forward,
    parse_estimate_datetime,
)
from ..holding_nav import (
    calculate_nav_updates,
    money,
    nav_return_pct,
    number,
    read_fund_nav_updates,
    read_retroactive_verifications,
    validate_nav_rows,
)
from ..fund_metadata import INITIAL_FUND_METADATA, RULE_CN_SAME_DAY_NIGHT, FundMetadata
from ..market_quotes import MarketQuote
from ..models import PortfolioHolding
from ..today_profit import (
    NAV_RATIO_TOLERANCE_PCT,
    assess_estimate_basis,
    is_overseas_estimate,
    overseas_basis_matches,
    overseas_close_date,
    parse_iso_date,
)
from ..trading_calendar import CALENDAR_CN_STOCK, get_previous_trading_day, is_trading_day
from .holdings_entry import ENTRY_OPTIONAL_FIELDS, build_entry_preview, validate_profit_snapshot

CNY_QUANT = Decimal("0.01")


class OperationConflictError(RuntimeError):
    pass


class HoldingConflictError(RuntimeError):
    """持仓财务字段在编辑期间已在后台更新时抛出。"""


def _beijing_quote_time(value: Any) -> datetime | None:
    """已知来源的无时区报价按北京时间解析。"""
    stamp = parse_estimate_datetime(value)
    if stamp is None:
        return None
    return (stamp.replace(tzinfo=CHINA_TZ) if stamp.tzinfo is None else stamp).astimezone(CHINA_TZ)


def _decimal_or_none(value: Any) -> Decimal | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not number.is_finite():
        return None
    return number


def compute_official_daily_profit_amount(
    holding_amount: Decimal | float | int | str,
    official_return_pct: Decimal | float | int | str,
) -> Decimal:
    amount = _decimal_or_none(holding_amount)
    pct = _decimal_or_none(official_return_pct)
    if amount is None or pct is None:
        raise ValueError("holding_amount and official_return_pct must be finite numbers")
    return (amount * pct / Decimal("100")).quantize(CNY_QUANT, rounding=ROUND_HALF_UP)


def _nav_date_key(value: Any) -> str | None:
    text = str(value or "").strip()
    if len(text) < 10:
        return None
    candidate = text[:10]
    try:
        date.fromisoformat(candidate)
    except ValueError:
        return None
    return candidate


HOLDING_COLUMNS: dict[str, str] = {
    "code": "TEXT",
    "name": "TEXT",
    "amount": "REAL",
    "shares": "TEXT",
    "weight_pct": "REAL",
    "cost": "REAL",
    "asset_type": "TEXT",
    "asset_class": "TEXT",
    "theme": "TEXT",
    "holding_profit_rate": "REAL",
    "daily_profit": "REAL",
    "cumulative_profit": "REAL",
    "year_profit": "REAL",
    "amount_nav_date": "TEXT",
    "amount_basis_source": "TEXT",
    "imported_holding_profit": "TEXT",
    "profit_snapshot_date": "TEXT",
    "profit_source": "TEXT",
    "daily_profit_date": "TEXT",
}
ADDITIVE_HOLDING_COLUMNS = {**HOLDING_COLUMNS, "created_at": "TEXT", "updated_at": "TEXT"}

DATA_SOURCE_RUN_STATUS_VALUES = ("success", "partial", "failed")
logger = logging.getLogger(__name__)


def _lastrowid(cursor: sqlite3.Cursor) -> int:
    row_id = cursor.lastrowid
    if row_id is None:
        raise RuntimeError("SQLite insert did not return a row id")
    return row_id


class LocalStorage:
    """SQLite boundary for the valuation MVP.

    Existing tables outside the workbench are left untouched. Accuracy schema
    migration preserves historical rows and their original reconciliation.
    """

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(self._get_conn()) as conn, conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY)"
            )
            if conn.execute("SELECT version FROM schema_version").fetchone() is None:
                conn.execute("INSERT INTO schema_version (version) VALUES (1)")
            conn.execute("""CREATE TABLE IF NOT EXISTS personal_operations (
                id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL, name TEXT NOT NULL,
                side TEXT NOT NULL, applied_on TEXT, nav_date TEXT, nav_date_evidence TEXT,
                confirmed_on TEXT, received_on TEXT, paid_amount TEXT, received_amount TEXT,
                shares TEXT, reason TEXT, tags TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )""")
            operation_columns = {row["name"] for row in conn.execute("PRAGMA table_info(personal_operations)")}
            for name, sql_type in {
                "requested_amount": "TEXT", "redemption_gross": "TEXT", "fee": "TEXT",
                "confirmed_nav": "TEXT", "voucher_ref": "TEXT", "decision_id": "TEXT",
                "decision_action": "TEXT", "execution": "TEXT", "budget_source": "TEXT",
                "cash_event_id": "TEXT", "cash_in_starting_balance": "INTEGER",
                "channel_pending_included": "INTEGER NOT NULL DEFAULT 0",
                "channel_usage_included": "INTEGER", "recurring_plan_id": "TEXT",
            }.items():
                if name not in operation_columns:
                    conn.execute(f"ALTER TABLE personal_operations ADD COLUMN {name} {sql_type}")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_operation_voucher ON personal_operations(voucher_ref)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_operation_cash_event ON personal_operations(cash_event_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_operation_decision ON personal_operations(decision_id)")
            self._create_holdings_table(conn)
            self._ensure_holding_columns(conn)
            self._create_fund_market_snapshots_table(conn)
            self._create_fund_intraday_estimates_table(conn)
            self._create_data_source_runs_table(conn)
            self._create_market_quote_snapshots_table(conn)
            self._create_estimate_daily_accuracy_table(conn)
            self._create_official_daily_profit_table(conn)
            self._create_holding_nav_tables(conn)
            self._create_fund_valuation_profiles_table(conn)
            self.seed_initial_metadata_if_needed(conn)
            self._audit_duplicate_holdings(conn)

    @staticmethod
    def _audit_duplicate_holdings(conn: sqlite3.Connection) -> None:
        duplicates = conn.execute(
            """
            SELECT TRIM(code) AS code, COUNT(*) AS count, GROUP_CONCAT(id) AS ids
            FROM holdings
            WHERE TRIM(code) != ''
            GROUP BY TRIM(code) COLLATE NOCASE
            HAVING COUNT(*) > 1
            """
        ).fetchall()
        if duplicates:
            summary = "; ".join(
                f"{row['code']} ({row['count']} records, ids: {row['ids']})"
                for row in duplicates
            )
            logger.warning("Existing duplicate holding codes detected: %s", summary)

    @staticmethod
    def _create_holdings_table(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS holdings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL,
                name TEXT NOT NULL,
                amount REAL,
                shares TEXT,
                weight_pct REAL,
                cost REAL,
                asset_type TEXT,
                asset_class TEXT,
                theme TEXT,
                holding_profit_rate REAL,
                daily_profit REAL,
                cumulative_profit REAL,
                year_profit REAL,
                amount_nav_date TEXT,
                amount_basis_source TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

    @staticmethod
    def _ensure_holding_columns(conn: sqlite3.Connection) -> None:
        existing = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(holdings)").fetchall()
        }
        for name, column_type in ADDITIVE_HOLDING_COLUMNS.items():
            if name not in existing:
                conn.execute(f'ALTER TABLE holdings ADD COLUMN "{name}" {column_type}')

    @staticmethod
    def _create_fund_market_snapshots_table(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fund_market_snapshots (
                code TEXT PRIMARY KEY,
                name TEXT,
                latest_nav REAL,
                nav_date TEXT,
                daily_return_pct REAL,
                source TEXT,
                fetched_at TEXT,
                payload_json TEXT NOT NULL,
                warning_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

    @staticmethod
    def _create_fund_intraday_estimates_table(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fund_intraday_estimates (
                code TEXT PRIMARY KEY,
                name TEXT,
                previous_nav REAL,
                previous_nav_date TEXT,
                estimated_nav REAL,
                estimated_return_pct REAL,
                estimated_at TEXT,
                source TEXT NOT NULL,
                source_url TEXT,
                fetched_at TEXT NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                warning_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

    @staticmethod
    def _create_data_source_runs_table(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS data_source_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_key TEXT NOT NULL,
                job_type TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                fetched_at TEXT,
                min_data_date TEXT,
                max_data_date TEXT,
                row_count INTEGER,
                error_message TEXT,
                payload_hash TEXT,
                evidence_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_data_source_runs_source_job
            ON data_source_runs(source_key, job_type, completed_at DESC)
            """
        )

    @staticmethod
    def _create_market_quote_snapshots_table(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS market_quote_snapshots (
                symbol TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                instrument_type TEXT NOT NULL,
                market TEXT NOT NULL,
                currency TEXT NOT NULL,
                last_price REAL NOT NULL,
                previous_close REAL NOT NULL,
                change_value REAL NOT NULL,
                change_pct REAL NOT NULL,
                trade_date TEXT NOT NULL,
                quoted_at TEXT NOT NULL,
                source TEXT NOT NULL,
                source_url TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                warning_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

    @staticmethod
    def _create_estimate_daily_accuracy_table(conn: sqlite3.Connection) -> None:
        columns = [row["name"] for row in conn.execute("PRAGMA table_info(fund_estimate_daily_accuracy)")]
        migrate = bool(columns) and "evidence_json" not in columns
        if migrate:
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            conn.execute("ALTER TABLE fund_estimate_daily_accuracy RENAME TO estimate_accuracy_legacy")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fund_estimate_daily_accuracy (
                id                   INTEGER PRIMARY KEY AUTOINCREMENT,
                code                 TEXT NOT NULL,
                observed_date        TEXT NOT NULL,
                target_nav_date      TEXT,
                estimated_nav        REAL,
                estimated_return_pct REAL,
                estimated_at         TEXT,
                estimate_source      TEXT,
                official_nav         REAL,
                official_return_pct  REAL,
                official_nav_date    TEXT,
                error_pct_points     REAL,
                reconciled_at        TEXT,
                created_at           TEXT NOT NULL,
                updated_at           TEXT NOT NULL,
                evidence_json        TEXT,
                attribution_reason   TEXT DEFAULT 'legacy_evidence_missing',
                estimate_fingerprint TEXT,
                UNIQUE(code, estimate_source, estimate_fingerprint)
            )
            """
        )
        if migrate:
            names = ", ".join(f'"{name}"' for name in columns)
            conn.execute(
                f"INSERT INTO fund_estimate_daily_accuracy ({names}) "
                f"SELECT {names} FROM estimate_accuracy_legacy"
            )
            conn.execute("DROP TABLE estimate_accuracy_legacy")
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_feda_code_date
            ON fund_estimate_daily_accuracy(code, observed_date DESC)
            """
        )

    @staticmethod
    def _create_official_daily_profit_table(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fund_official_daily_profit (
                code TEXT NOT NULL,
                nav_date TEXT NOT NULL,
                holding_amount REAL NOT NULL,
                official_nav REAL,
                official_return_pct REAL NOT NULL,
                profit_amount REAL NOT NULL,
                source TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (code, nav_date)
            )
            """
        )

    @staticmethod
    def _create_holding_nav_tables(conn: sqlite3.Connection) -> None:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        tables = (
            ("fund_unit_nav_observations", """
                code TEXT NOT NULL, nav_date TEXT NOT NULL, nav TEXT NOT NULL,
                return_pct TEXT, evidence_json TEXT NOT NULL, updated_at TEXT NOT NULL,
                PRIMARY KEY (code, nav_date)
            """),
            ("holding_nav_daily", """
                baseline_id INTEGER NOT NULL, nav_date TEXT NOT NULL,
                nav TEXT NOT NULL, previous_nav_date TEXT NOT NULL, previous_nav TEXT NOT NULL,
                amount TEXT NOT NULL, daily_profit TEXT NOT NULL, holding_profit TEXT,
                return_pct TEXT, evidence_json TEXT NOT NULL, updated_at TEXT NOT NULL,
                PRIMARY KEY (baseline_id, nav_date)
            """),
        )
        for table, columns in tables:
            conn.execute(f"CREATE TABLE IF NOT EXISTS {table} ({columns})")
            required_rate = conn.execute(
                """SELECT "notnull" FROM pragma_table_info(?) WHERE name = 'return_pct'""", (table,)
            ).fetchone()[0]
            if required_rate:
                # 两个表仅放宽涨幅为空的约束，列顺序和主键保持一致。
                conn.execute(f"ALTER TABLE {table} RENAME TO {table}_legacy")
                conn.execute(f"CREATE TABLE {table} ({columns})")
                conn.execute(f"INSERT INTO {table} SELECT * FROM {table}_legacy")
                conn.execute(f"DROP TABLE {table}_legacy")
        conn.execute("""CREATE TABLE IF NOT EXISTS holding_nav_baselines (
            id INTEGER PRIMARY KEY AUTOINCREMENT, holding_id INTEGER NOT NULL,
            code TEXT NOT NULL, amount TEXT NOT NULL, nav_date TEXT, nav TEXT,
            holding_profit TEXT, snapshot_date TEXT NOT NULL, source TEXT NOT NULL,
            evidence_json TEXT NOT NULL, created_at TEXT NOT NULL, invalidated_at TEXT,
            status TEXT NOT NULL, reason TEXT, last_history_json TEXT, last_checked_at TEXT
        )""")
        conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_holding_nav_active
            ON holding_nav_baselines(holding_id) WHERE invalidated_at IS NULL""")
        conn.execute("""CREATE TABLE IF NOT EXISTS fund_nav_updates (
            code TEXT NOT NULL, nav_date TEXT NOT NULL, first_seen_at TEXT NOT NULL,
            PRIMARY KEY (code, nav_date)
        )""")
        conn.execute("""CREATE INDEX IF NOT EXISTS idx_fund_nav_updates_seen_at
            ON fund_nav_updates(first_seen_at)""")

    @staticmethod
    def _record_nav_update(conn: sqlite3.Connection, code: str, day: str, now: str) -> None:
        seen_at = datetime.fromisoformat(now).astimezone(CHINA_TZ)
        latest = conn.execute("""SELECT MAX(nav_date) FROM (
            SELECT nav_date FROM fund_market_snapshots WHERE code = ?
            UNION ALL SELECT MAX(nav_date) FROM fund_unit_nav_observations WHERE code = ?
            UNION ALL SELECT MAX(nav_date) FROM holding_nav_baselines WHERE code = ? AND invalidated_at IS NULL
        )""", (code, code, code)).fetchone()[0]
        # 首次建档和历史补录没有披露时间证据。
        if latest and latest < day <= seen_at.date().isoformat():
            conn.execute("""INSERT INTO fund_nav_updates(code, nav_date, first_seen_at)
                VALUES (?, ?, ?) ON CONFLICT(code, nav_date) DO NOTHING""", (code, day, seen_at.isoformat()))

    def get_fund_nav_updates(self, day: date) -> list[dict[str, Any]]:
        with contextlib.closing(self._get_conn()) as conn:
            return read_fund_nav_updates(conn, day)

    def get_retroactive_verifications(self, day: date) -> list[dict[str, Any]]:
        with contextlib.closing(self._get_conn()) as conn:
            return read_retroactive_verifications(conn, day)

    @staticmethod
    def _record_unit_nav(conn: sqlite3.Connection, code: str, day: str, nav: Any,
                         rate: Any, evidence: Any, now: str) -> None:
        return_pct = nav_return_pct(rate)
        conn.execute("""INSERT INTO fund_unit_nav_observations
            (code, nav_date, nav, return_pct, evidence_json, updated_at) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(code, nav_date) DO UPDATE SET nav = excluded.nav,
            return_pct = excluded.return_pct, evidence_json = excluded.evidence_json,
            updated_at = excluded.updated_at
            WHERE fund_unit_nav_observations.nav IS NOT excluded.nav
             OR fund_unit_nav_observations.return_pct IS NOT excluded.return_pct
             OR fund_unit_nav_observations.evidence_json IS NOT excluded.evidence_json""",
            (code, day, str(number(nav)), str(return_pct) if return_pct is not None else None,
             json.dumps(evidence, ensure_ascii=False), now))

    @staticmethod
    def _invalidate_nav_baseline(conn: sqlite3.Connection, holding_id: int) -> None:
        invalidated = conn.execute("""UPDATE holding_nav_baselines SET invalidated_at = ?,
            status = 'invalidated', reason = 'manual_edit' WHERE holding_id = ? AND invalidated_at IS NULL""",
            (datetime.now().astimezone().isoformat(), holding_id))
        if invalidated.rowcount:
            conn.execute("""UPDATE holdings SET imported_holding_profit = NULL,
                profit_snapshot_date = NULL, holding_profit_rate = NULL WHERE id = ?""", (holding_id,))

    def get_nav_baselines(self) -> list[dict[str, Any]]:
        with contextlib.closing(self._get_conn()) as conn:
            return [dict(row) for row in conn.execute("""SELECT b.* FROM holding_nav_baselines b
                JOIN holdings h ON h.id = b.holding_id AND h.code = b.code
                WHERE b.invalidated_at IS NULL""")]

    @staticmethod
    def holdings_fingerprint(rows: Sequence[Mapping[str, Any]]) -> str:
        return hashlib.sha256(json.dumps([dict(row) for row in rows], sort_keys=True,
            ensure_ascii=False).encode()).hexdigest()

    def import_nav_baselines(self, document: Mapping[str, Any], *, apply: bool = False) -> list[dict[str, Any]]:
        """管理员文件导入；默认仅预览，全部持仓以同一事务确认。"""
        items = document["items"]
        if not items or len({item["code"] for item in items}) != len(items):
            raise ValueError("基准清单为空或代码重复")
        now = datetime.now().astimezone().isoformat()
        with contextlib.closing(self._get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = [dict(row) for row in conn.execute("SELECT * FROM holdings ORDER BY id")]
            if self.holdings_fingerprint(existing) != document["expected_holdings_sha256"]:
                raise ValueError("持仓已变化，须重新核对导入清单")
            by_code = {row["code"]: row for row in existing}
            plan = []
            for item in items:
                code = item["code"]
                if len(code) != 6 or not code.isdigit():
                    raise ValueError("基金代码无效")
                amount = money(number(item["amount"]))
                if number(amount) < 0:
                    raise ValueError("金额不可为负")
                profit = money(number(item["holding_profit"]))
                snapshot = date.fromisoformat(item["snapshot_date"]).isoformat()
                nav_date = item.get("nav_date")
                nav = item.get("nav")
                if bool(nav_date) != bool(nav):
                    raise ValueError("基准净值与日期必须同时确认")
                if nav_date:
                    nav_date = date.fromisoformat(nav_date).isoformat()
                    if nav_date > snapshot or number(nav) <= 0:
                        raise ValueError("基准日期或单位净值无效")
                    evidence_rows = validate_nav_rows(item["evidence"]["nav_rows"])
                    if not any(row["FSRQ"] == nav_date and number(row["DWJZ"]) == number(nav) for row in evidence_rows):
                        raise ValueError("基准缺少同日官方单位净值证据")
                if not item["evidence"] or not item["source"] or not item["name"]:
                    raise ValueError("缺少基准来源和证据")
                old = by_code.get(code)
                plan.append({"code": code, "name": item["name"], "old_amount": old["amount"] if old else None,
                    "amount": amount, "holding_profit": profit, "nav_date": nav_date, "nav": nav})
                # 清除过时收益展示，原始持仓完整保存在基准证据里；成本不反推或覆盖。
                values = {"code": code, "name": item["name"], "amount": amount,
                    "amount_nav_date": nav_date, "amount_basis_source": "confirmed_snapshot" if nav_date else None,
                    "imported_holding_profit": profit, "profit_snapshot_date": snapshot,
                    "profit_source": item["source"], "holding_profit_rate": None,
                    "daily_profit": item.get("daily_profit"), "daily_profit_date": item.get("daily_profit_date"),
                    "cumulative_profit": None, "year_profit": None}
                if item.get("daily_profit") is not None:
                    values["daily_profit"] = money(number(item["daily_profit"]))
                validate_profit_snapshot(values)
                if not apply:
                    continue
                if old:
                    holding_id = old["id"]
                    self._invalidate_nav_baseline(conn, holding_id)
                    assignments = ', '.join(f'{key} = :{key}' for key in values)
                    conn.execute(f"UPDATE holdings SET {assignments}, updated_at = :now WHERE id = :id",
                        {**values, "now": now, "id": holding_id})
                else:
                    holding_id = self._insert_holding(conn, values, now)
                conn.execute("""INSERT INTO holding_nav_baselines
                    (holding_id, code, amount, nav_date, nav, holding_profit, snapshot_date,
                     source, evidence_json, created_at, status, reason)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (holding_id, code, amount, nav_date, str(nav) if nav_date else None, profit,
                     snapshot, item["source"], json.dumps({"confirmation": item["evidence"], "previous_holding": old},
                     ensure_ascii=False), now, "ready" if nav_date else "blocked", None if nav_date else "basis_unconfirmed"))
            return plan

    def apply_nav_history(self, baseline_id: int, rows: Sequence[Mapping[str, Any]]) -> str | None:
        """网络请求在事务外；事务内重读有效基准，日记录与当前持仓一起提交。"""
        now = datetime.now(CHINA_TZ).isoformat()
        with contextlib.closing(self._get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            baseline = conn.execute("""SELECT b.* FROM holding_nav_baselines b
                JOIN holdings h ON h.id = b.holding_id AND h.code = b.code
                WHERE b.id = ? AND b.invalidated_at IS NULL""", (baseline_id,)).fetchone()
            if baseline is None:
                return "baseline_invalidated"
            baseline = dict(baseline)
            validated_rows = validate_nav_rows(rows)
            updates, reason = calculate_nav_updates(baseline, validated_rows)
            current_date = conn.execute("SELECT amount_nav_date FROM holdings WHERE id = ?",
                (baseline["holding_id"],)).fetchone()[0]
            if not reason and current_date and (not validated_rows or max(row["FSRQ"] for row in validated_rows) < current_date):
                return "older_history_ignored"
            if not reason and validated_rows:
                incoming_dates = {row["FSRQ"] for row in validated_rows}
                max_incoming_date = max(incoming_dates)
                start_date = str(baseline["nav_date"])
                existing_dates = {
                    str(r[0])
                    for r in conn.execute(
                        "SELECT nav_date FROM holding_nav_daily WHERE baseline_id = ?",
                        (baseline_id,),
                    ).fetchall()
                }
                if any(start_date < day <= max_incoming_date and day not in incoming_dates for day in existing_dates):
                    reason = "history_gap_detected"
            evidence = json.dumps(list(rows), ensure_ascii=False)
            if validated_rows:
                self._record_nav_update(conn, baseline["code"], validated_rows[-1]["FSRQ"], now)
            for row in validated_rows:
                self._record_unit_nav(conn, baseline["code"], row["FSRQ"], row["DWJZ"], row.get("JZZZL"), row, now)
            if reason:
                updates = []
            by_date = {row["FSRQ"]: row for row in validated_rows}
            for row in updates:
                day_evidence = json.dumps([by_date[row["previous_nav_date"]], by_date[row["nav_date"]]], ensure_ascii=False)
                conn.execute("""INSERT INTO holding_nav_daily
                    (baseline_id, nav_date, nav, previous_nav_date, previous_nav, amount,
                     daily_profit, holding_profit, return_pct, evidence_json, updated_at)
                    VALUES (:baseline_id, :nav_date, :nav, :previous_nav_date, :previous_nav,
                     :amount, :daily_profit, :holding_profit, :return_pct, :evidence, :now)
                    ON CONFLICT(baseline_id, nav_date) DO UPDATE SET nav = excluded.nav,
                     previous_nav = excluded.previous_nav, previous_nav_date = excluded.previous_nav_date,
                     amount = excluded.amount, daily_profit = excluded.daily_profit,
                     holding_profit = excluded.holding_profit, return_pct = excluded.return_pct,
                     evidence_json = excluded.evidence_json, updated_at = excluded.updated_at
                    WHERE holding_nav_daily.nav IS NOT excluded.nav
                     OR holding_nav_daily.previous_nav IS NOT excluded.previous_nav
                     OR holding_nav_daily.previous_nav_date IS NOT excluded.previous_nav_date
                     OR holding_nav_daily.amount IS NOT excluded.amount
                     OR holding_nav_daily.daily_profit IS NOT excluded.daily_profit
                     OR holding_nav_daily.holding_profit IS NOT excluded.holding_profit
                     OR holding_nav_daily.return_pct IS NOT excluded.return_pct""",
                     {**row, "baseline_id": baseline_id, "evidence": day_evidence, "now": now})
            conn.execute("""UPDATE holding_nav_baselines SET status = ?, reason = ?,
                last_history_json = ?, last_checked_at = ? WHERE id = ?""",
                ("blocked" if reason else "ready", reason, evidence, now, baseline_id))
            # 异常后不发布部分结果，避免把旧日期当成当前；保留上次持仓与全部证据。
            if not reason and updates:
                latest = updates[-1]
                # 重采相同净值时保留持仓版本，避免误报编辑冲突。
                conn.execute("""UPDATE holdings SET amount = :amount, amount_nav_date = :nav_date,
                    amount_basis_source = 'official_nav_ratio', updated_at = :now
                    WHERE id = :holding_id AND (
                        amount IS NOT :amount OR amount_nav_date IS NOT :nav_date
                        OR amount_basis_source IS NOT 'official_nav_ratio'
                    )""",
                    {"amount": latest["amount"], "nav_date": latest["nav_date"],
                     "now": now, "holding_id": baseline["holding_id"]})
            return reason

    def record_nav_failure(self, baseline_id: int, error: str, *, reason: str = "history_fetch_failed") -> None:
        with contextlib.closing(self._get_conn()) as conn, conn:
            conn.execute("""UPDATE holding_nav_baselines SET status = 'blocked',
                reason = ?, last_history_json = ?, last_checked_at = ?
                WHERE id = ? AND invalidated_at IS NULL""",
                (reason, json.dumps({"error": error}, ensure_ascii=False), datetime.now().astimezone().isoformat(), baseline_id))

    def get_valuation_holdings(self) -> list[dict[str, Any]]:
        with contextlib.closing(self._get_conn()) as conn, conn:
            conn.execute("BEGIN")
            holdings = [dict(row) for row in conn.execute("SELECT * FROM holdings ORDER BY id")]
            baselines = {row["holding_id"]: dict(row) for row in conn.execute(
                "SELECT * FROM holding_nav_baselines WHERE invalidated_at IS NULL")}
            for row in holdings:
                baseline = baselines.get(row["id"])
                row["nav_tracking"] = None
                if baseline is None:
                    continue
                latest = conn.execute("""SELECT * FROM holding_nav_daily WHERE baseline_id = ?
                    ORDER BY nav_date DESC LIMIT 1""", (baseline["id"],)).fetchone()
                row["nav_tracking"] = {key: baseline[key] for key in
                    ("id", "amount", "nav_date", "nav", "holding_profit", "snapshot_date", "source", "status", "reason", "last_checked_at")}
                row["nav_tracking"]["current_holding_profit"] = (
                    money(number(baseline["holding_profit"]) + number(row["amount"]) - number(baseline["amount"]))
                    if baseline["holding_profit"] is not None else None
                )
                row["nav_tracking"]["latest"] = dict(latest) if latest and baseline["status"] == "ready" else None
            return holdings

    def get_nav_daily_records(self, code: str) -> list[dict[str, Any]]:
        with contextlib.closing(self._get_conn()) as conn:
            return [dict(row) for row in conn.execute("""SELECT d.*, b.code FROM holding_nav_daily d
                JOIN holding_nav_baselines b ON b.id = d.baseline_id
                JOIN holdings h ON h.id = b.holding_id
                WHERE b.code = ? AND b.invalidated_at IS NULL AND b.status = 'ready'
                ORDER BY d.nav_date""", (code,))]

    @staticmethod
    def _create_fund_valuation_profiles_table(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fund_valuation_profiles (
                code TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                fund_type TEXT NOT NULL,
                fund_type_label TEXT NOT NULL,
                market TEXT NOT NULL,
                calendar TEXT NOT NULL,
                nav_disclosure_rule TEXT NOT NULL,
                benchmark_name TEXT,
                benchmark_code TEXT,
                source_url TEXT,
                verified_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

    @staticmethod
    def _holding_to_data(holding: PortfolioHolding) -> dict[str, Any]:
        return {
            "code": holding.code,
            "name": holding.name,
            "amount": holding.amount,
            "weight_pct": holding.reported_weight_pct,
            "cost": holding.cost,
            "asset_type": holding.asset_type,
            "asset_class": holding.asset_class,
            "theme": holding.theme,
            "holding_profit_rate": holding.holding_profit_rate,
            "daily_profit": holding.daily_profit,
            "cumulative_profit": holding.cumulative_profit,
            "year_profit": holding.year_profit,
            "amount_nav_date": holding.amount_nav_date,
            "amount_basis_source": "manual" if holding.amount_nav_date else None,
        }

    @staticmethod
    def _normalized_holding(data: Mapping[str, Any]) -> dict[str, Any]:
        return {name: data.get(name) for name in HOLDING_COLUMNS}

    @classmethod
    def _insert_holding(
        cls,
        conn: sqlite3.Connection,
        data: Mapping[str, Any],
        now: str,
    ) -> int:
        row = cls._apply_amount_basis_fields(cls._normalized_holding(data))
        columns = list(HOLDING_COLUMNS)
        quoted = ", ".join(f'"{name}"' for name in columns)
        placeholders = ", ".join(f":{name}" for name in columns)
        cursor = conn.execute(
            f"""
            INSERT INTO holdings (
                {quoted}, created_at, updated_at
            ) VALUES (
                {placeholders}, :created_at, :updated_at
            )
            """,
            {**row, "created_at": now, "updated_at": now},
        )
        return _lastrowid(cursor)

    @staticmethod
    def _amounts_differ(left: Any, right: Any) -> bool:
        left_number = _decimal_or_none(left)
        right_number = _decimal_or_none(right)
        if left_number is None and right_number is None:
            return False
        if left_number is None or right_number is None:
            return True
        return left_number.quantize(CNY_QUANT, rounding=ROUND_HALF_UP) != right_number.quantize(
            CNY_QUANT, rounding=ROUND_HALF_UP
        )

    @classmethod
    def _apply_amount_basis_fields(
        cls,
        row: dict[str, Any],
        *,
        existing: Mapping[str, Any] | None = None,
        incoming: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = dict(incoming or row)
        validate_profit_snapshot(payload)
        # 金额、份额或基金变化后，未重新确认的截图持有收益失效；历史日收益保留日期。
        changed = existing is not None and any(
            key in payload and (
                cls._amounts_differ(existing.get(key), payload.get(key)) if key == "amount"
                else str(existing.get(key) or "") != str(payload.get(key) or "")
            ) for key in ("amount", "shares", "code")
        )
        source_changed = existing is not None and "profit_source" in payload and payload["profit_source"] != existing.get("profit_source")
        if (changed or source_changed) and "imported_holding_profit" not in payload:
            row["imported_holding_profit"] = None
            row["profit_snapshot_date"] = None
            if "holding_profit_rate" not in payload:
                row["holding_profit_rate"] = None
        if "imported_holding_profit" in payload and "holding_profit_rate" not in payload:
            row["holding_profit_rate"] = None
        if source_changed and "daily_profit" not in payload:
            row["daily_profit"] = None
            row["daily_profit_date"] = None
        if "daily_profit" in payload and "daily_profit_date" not in payload:
            row["daily_profit_date"] = None
        date_in_payload = incoming is None or "amount_nav_date" in payload
        raw_date = payload.get("amount_nav_date") if date_in_payload else None
        date_text = str(raw_date).strip()[:10] if raw_date not in (None, "") else None
        if date_text:
            parsed = _nav_date_key(date_text)
            if parsed is None:
                raise ValueError("amount_nav_date must be YYYY-MM-DD")
            row["amount_nav_date"] = parsed
            row["amount_basis_source"] = str(payload.get("amount_basis_source") or "").strip() or "manual"
            return row
        amount_changed = existing is not None and "amount" in payload and cls._amounts_differ(
            existing.get("amount"), payload.get("amount")
        )
        if date_in_payload:
            row["amount_nav_date"] = None
            row["amount_basis_source"] = None
        elif amount_changed:
            row["amount_nav_date"] = None
            row["amount_basis_source"] = None
        elif existing is not None:
            row.pop("amount_nav_date", None)
            row.pop("amount_basis_source", None)
        else:
            row["amount_nav_date"] = None
            row["amount_basis_source"] = None
        return row

    def personal_operations(self, code: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM personal_operations"
        if code is not None:
            sql += " WHERE code = ?"
        with contextlib.closing(self._get_conn()) as conn:
            rows = conn.execute(sql + " ORDER BY created_at DESC, id DESC", (code,) if code is not None else ())
            return [{**row, "tags": json.loads(row["tags"]),
                     "cash_in_starting_balance": None if row["cash_in_starting_balance"] is None else bool(row["cash_in_starting_balance"]),
                     "channel_pending_included": bool(row["channel_pending_included"]),
                     "channel_usage_included": None if row["channel_usage_included"] is None else bool(row["channel_usage_included"])}
                    for row in rows]

    def write_operation(self, data: dict[str, Any] | None, operation_id: int | None = None,
                        expected: str | None = None) -> int:
        with contextlib.closing(self._get_conn()) as conn, conn:
            if data is not None:
                now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
                values = {**data, "tags": json.dumps(data["tags"], ensure_ascii=False), "updated_at": now}
                # 字段取自校验后的模型，客户端不能指定 SQL 列名。
                if operation_id is None:
                    values["created_at"] = now
                    columns = ", ".join(values)
                    placeholders = ", ".join("?" for _ in values)
                    return _lastrowid(conn.execute(
                        f"INSERT INTO personal_operations ({columns}) VALUES ({placeholders})",
                        tuple(values.values())))
                assignments = ", ".join(f"{key} = ?" for key in values)
                cursor = conn.execute(f"UPDATE personal_operations SET {assignments} WHERE id = ? AND updated_at = ?",
                                      (*values.values(), operation_id, expected))
            else:
                cursor = conn.execute("DELETE FROM personal_operations WHERE id = ? AND updated_at = ?",
                                      (operation_id, expected))
            if not cursor.rowcount:
                if conn.execute("SELECT 1 FROM personal_operations WHERE id = ?", (operation_id,)).fetchone():
                    raise OperationConflictError("日记已被修正，请重新打开最新记录")
                raise KeyError(operation_id)
            assert operation_id is not None
            return operation_id

    def get_all_holdings(self) -> list[dict[str, Any]]:
        with contextlib.closing(self._get_conn()) as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM holdings ORDER BY id")]

    def get_holding(self, holding_id: int) -> dict[str, Any] | None:
        with contextlib.closing(self._get_conn()) as conn:
            row = conn.execute("SELECT * FROM holdings WHERE id = ?", (holding_id,)).fetchone()
            return dict(row) if row else None

    def add_holding(self, data: Mapping[str, Any]) -> int:
        now = datetime.now().astimezone().isoformat()
        with contextlib.closing(self._get_conn()) as conn, conn:
            self._ensure_holding_code_available(conn, data.get("code"))
            return self._insert_holding(conn, data, now)

    def update_holding(
        self,
        holding_id: int,
        data: Mapping[str, Any],
        *,
        expected_updated_at: str | None = None,
    ) -> None:
        row = {name: data[name] for name in HOLDING_COLUMNS if name in data}
        if not row:
            raise ValueError("holding update is empty")
        with contextlib.closing(self._get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT * FROM holdings WHERE id = ?",
                (holding_id,),
            ).fetchone()
            if existing is None:
                raise KeyError(holding_id)
            financial_changed = any(
                key in data and (
                    self._amounts_differ(existing[key], data[key]) if key in {"amount", "cost", "imported_holding_profit"}
                    else str(existing[key] or "") != str(data[key] or "")
                ) for key in ("amount", "shares", "code", "cost", "amount_nav_date", "imported_holding_profit")
            )
            if (
                financial_changed
                and expected_updated_at is not None
                and str(existing["updated_at"] or "") != str(expected_updated_at)
            ):
                raise HoldingConflictError("持仓金额或净值日已在后台更新，请刷新后重试")
            if financial_changed:
                self._invalidate_nav_baseline(conn, holding_id)
            row = self._apply_amount_basis_fields(row, existing=dict(existing), incoming=data)
            if not row:
                raise ValueError("holding update is empty")
            assignments = ", ".join(f'"{name}" = :{name}' for name in row)
            if "code" in row:
                self._ensure_holding_code_available(conn, row["code"], exclude_id=holding_id)
            conn.execute(
                f"UPDATE holdings SET {assignments}, updated_at = :updated_at WHERE id = :id",
                {**row, "updated_at": datetime.now().astimezone().isoformat(), "id": holding_id},
            )

    def delete_holding(self, holding_id: int) -> None:
        with contextlib.closing(self._get_conn()) as conn, conn:
            self._invalidate_nav_baseline(conn, holding_id)
            cursor = conn.execute("DELETE FROM holdings WHERE id = ?", (holding_id,))
            if cursor.rowcount == 0:
                raise KeyError(holding_id)

    def replace_holdings(self, holdings: list[PortfolioHolding]) -> int:
        seen_codes: set[str] = set()
        for holding in holdings:
            normalized_code = holding.code.strip().casefold()
            if normalized_code in seen_codes:
                raise ValueError(f"基金代码 {holding.code} 在导入文件中重复")
            seen_codes.add(normalized_code)
        now = datetime.now().astimezone().isoformat()
        with contextlib.closing(self._get_conn()) as conn, conn:
            conn.execute("""UPDATE holding_nav_baselines SET invalidated_at = ?, status = 'invalidated',
                reason = 'manual_edit' WHERE invalidated_at IS NULL""", (now,))
            conn.execute("DELETE FROM holdings")
            for holding in holdings:
                self._insert_holding(conn, self._holding_to_data(holding), now)
        return len(holdings)

    def preview_holdings_entry(self, items: Sequence[Mapping[str, Any]], mode: str) -> dict[str, Any]:
        with contextlib.closing(self._get_conn()) as conn, conn:
            conn.execute("BEGIN")
            return self._entry_plan(conn, items, mode)[0]

    def _entry_plan(self, conn: sqlite3.Connection, items: Sequence[Mapping[str, Any]], mode: str):
        holdings = [dict(row) for row in conn.execute("SELECT * FROM holdings ORDER BY id")]
        baselines = [dict(row) for row in conn.execute(
            # 同一历史的定时重采只刷新 last_checked_at，不改变预览。
            """SELECT id, holding_id, code, amount, nav_date, nav, holding_profit, snapshot_date,
                      source, status, reason, last_history_json
               FROM holding_nav_baselines WHERE invalidated_at IS NULL ORDER BY id"""
        )]
        existing = {row["code"].strip().casefold(): row for row in holdings}
        preview = build_entry_preview(
            items, holdings, mode, baseline_status={b["holding_id"]: b["status"] for b in baselines}
        )
        state = [mode, items, holdings, baselines]
        preview["preview_version"] = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
        updates = {}
        for item, row in zip(items, preview["rows"]):
            if row["action"] == "add":
                row["changes"] = {key: item[key] for key in ENTRY_OPTIONAL_FIELDS if key in item}
            if row["action"] != "update":
                continue
            code = item["code"].strip().casefold()
            changes = {"name": item["name"], "amount": item["amount"], "weight_pct": None}
            if row["invalidates_nav_baseline"]:
                changes.update(imported_holding_profit=None, profit_snapshot_date=None, holding_profit_rate=None)
                if existing[code].get("daily_profit") is None and "daily_profit" not in item:
                    changes["profit_source"] = None
            changes.update({field: item[field] for field in ENTRY_OPTIONAL_FIELDS if field in item})
            updates[code] = self._apply_amount_basis_fields(changes, existing=existing[code], incoming=item)
            row["changes"] = {
                key: value for key, value in updates[code].items()
                if key != "amount" and self._preview_field_differs(key, existing[code].get(key), value)
            }
        return preview, existing, updates

    @staticmethod
    def _preview_field_differs(key: str, current: Any, upcoming: Any) -> bool:
        if current is None and upcoming is None:
            return False
        if current is None or upcoming is None:
            return True
        if key in {"shares", "cost", "holding_profit_rate", "imported_holding_profit", "daily_profit", "cumulative_profit", "weight_pct"}:
            try:
                return Decimal(str(current)) != Decimal(str(upcoming))
            except InvalidOperation:
                pass
        return str(current) != str(upcoming)

    def apply_holdings_entry(
        self,
        items: Sequence[Mapping[str, Any]],
        mode: str,
        *,
        preview_version: str,
        confirm_remove: bool = False,
        remove_codes: Sequence[str] = (),
    ) -> dict[str, int]:
        if mode not in {"merge", "replace"}:
            raise ValueError("mode 只接受 merge 或 replace")
        seen_codes: set[str] = set()
        for item in items:
            code = str(item.get("code") or "").strip()
            normalized = code.casefold()
            if normalized in seen_codes:
                raise ValueError(f"基金代码 {code} 在确认列表中重复")
            seen_codes.add(normalized)

        now = datetime.now().astimezone().isoformat()
        with contextlib.closing(self._get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            preview, existing_by_code, updates = self._entry_plan(conn, items, mode)
            if preview_version != preview["preview_version"]:
                raise HoldingConflictError("持仓、净值基准或候选已变化，请重新预览")
            removals = {row["code"].casefold() for row in preview["rows"] if row["action"] == "remove"}
            if removals and not confirm_remove:
                raise ValueError("替换全部需要确认待删除持仓")
            if mode == "replace" and removals != {str(code).strip().casefold() for code in remove_codes}:
                raise HoldingConflictError("待删除持仓与当前数据不一致，请重新预览")

            for item, row in zip(items, preview["rows"]):
                if row["action"] == "add":
                    self._insert_holding(conn, item, now)
                    continue
                if row["action"] != "update":
                    continue
                normalized = item["code"].strip().casefold()
                existing = existing_by_code[normalized]
                self._invalidate_nav_baseline(conn, existing["id"])
                changes = updates[normalized]
                assignments = ", ".join(f'"{field}" = :{field}' for field in changes)
                conn.execute(
                    f"UPDATE holdings SET {assignments}, updated_at = :updated_at WHERE id = :id",
                    {**changes, "updated_at": now, "id": existing["id"]},
                )

            for code in removals:
                holding_id = existing_by_code[code]["id"]
                self._invalidate_nav_baseline(conn, holding_id)
                conn.execute("DELETE FROM holdings WHERE id = ?", (holding_id,))
        return {key: preview[key] for key in ("add_count", "update_count", "keep_count", "skip_count", "remove_count")}

    @staticmethod
    def _ensure_holding_code_available(
        conn: sqlite3.Connection,
        code: Any,
        *,
        exclude_id: int | None = None,
    ) -> None:
        normalized_code = str(code or "").strip()
        if not normalized_code:
            return
        query = "SELECT id FROM holdings WHERE TRIM(code) = ? COLLATE NOCASE"
        parameters: list[Any] = [normalized_code]
        if exclude_id is not None:
            query += " AND id != ?"
            parameters.append(exclude_id)
        if conn.execute(query, parameters).fetchone() is not None:
            raise ValueError(f"基金代码 {normalized_code} 已存在")

    def save_fund_market_snapshot(self, data: FundMarketData) -> None:
        payload = data.to_dict()
        payload.pop("historical_nav", None)
        now = datetime.now().astimezone().isoformat()
        with contextlib.closing(self._get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            nav = _decimal_or_none(data.latest_nav)
            rate = _decimal_or_none(data.daily_return_pct)
            day = _nav_date_key(data.nav_date)
            if day and nav is not None and nav > 0:
                self._record_nav_update(conn, data.code, day, now)
                if rate is not None:
                    self._record_unit_nav(conn, data.code, day, nav, rate, payload, now)
            conn.execute(
                """
                INSERT INTO fund_market_snapshots (
                    code, name, latest_nav, nav_date, daily_return_pct, source,
                    fetched_at, payload_json, warning_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(code) DO UPDATE SET
                    name = excluded.name, latest_nav = excluded.latest_nav,
                    nav_date = excluded.nav_date,
                    daily_return_pct = excluded.daily_return_pct,
                    source = excluded.source, fetched_at = excluded.fetched_at,
                    payload_json = excluded.payload_json,
                    warning_json = excluded.warning_json,
                    updated_at = excluded.updated_at
                WHERE excluded.nav_date >= fund_market_snapshots.nav_date
                   OR fund_market_snapshots.nav_date IS NULL
                """,
                (
                    data.code,
                    data.name,
                    data.latest_nav,
                    data.nav_date,
                    data.daily_return_pct,
                    data.source,
                    data.fetched_at,
                    json.dumps(payload, ensure_ascii=False),
                    json.dumps(data.warnings, ensure_ascii=False),
                    now,
                ),
            )

    def get_fund_market_snapshots(self) -> list[dict[str, Any]]:
        with contextlib.closing(self._get_conn()) as conn:
            return [
                dict(row)
                for row in conn.execute("SELECT * FROM fund_market_snapshots ORDER BY code")
            ]

    def get_fund_market_snapshots_by_code(self) -> dict[str, dict[str, Any]]:
        return {str(row["code"]): row for row in self.get_fund_market_snapshots()}

    def save_fund_intraday_estimate(self, data: FundIntradayEstimate) -> None:
        now = datetime.now().astimezone().isoformat()
        with contextlib.closing(self._get_conn()) as conn, conn:
            existing = conn.execute(
                """SELECT estimated_at, source, previous_nav, previous_nav_date, estimated_nav,
                          estimated_return_pct FROM fund_intraday_estimates WHERE code = ?""",
                (data.code,),
            ).fetchone()
            if existing is not None:
                new_at = parse_estimate_datetime(data.estimated_at)
                old_at = parse_estimate_datetime(existing["estimated_at"])
                metadata = self.get_fund_metadata(data.code) or {}
                if (
                    metadata.get("nav_disclosure_rule") == RULE_CN_SAME_DAY_NIGHT
                    and not is_overseas_estimate(metadata, None)
                    and data.source in DOMESTIC_DATED_ESTIMATE_SOURCES
                    and existing["source"] in DOMESTIC_DATED_ESTIMATE_SOURCES
                ):
                    new_at = _beijing_quote_time(data.estimated_at)
                    old_at = _beijing_quote_time(existing["estimated_at"])
                if new_at is None:
                    return
                if old_at is not None and not is_cdb_carry_forward(data.code, dict(existing)):
                    comparable = (new_at.tzinfo is None) == (old_at.tzinfo is None)
                    if comparable and (new_at.tzinfo is not None or data.source == existing["source"]):
                        if new_at < old_at:
                            return
                    elif data.source == existing["source"]:
                        return
            conn.execute(
                """
                INSERT INTO fund_intraday_estimates (
                    code, name, previous_nav, previous_nav_date, estimated_nav,
                    estimated_return_pct, estimated_at, source, source_url,
                    fetched_at, status, payload_json, warning_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(code) DO UPDATE SET
                    name = excluded.name, previous_nav = excluded.previous_nav,
                    previous_nav_date = excluded.previous_nav_date,
                    estimated_nav = excluded.estimated_nav,
                    estimated_return_pct = excluded.estimated_return_pct,
                    estimated_at = excluded.estimated_at, source = excluded.source,
                    source_url = excluded.source_url, fetched_at = excluded.fetched_at,
                    status = excluded.status, payload_json = excluded.payload_json,
                    warning_json = excluded.warning_json,
                    updated_at = excluded.updated_at
                """,
                (
                    data.code,
                    data.name,
                    data.previous_nav,
                    data.previous_nav_date,
                    data.estimated_nav,
                    data.estimated_return_pct,
                    data.estimated_at,
                    data.source,
                    data.source_url,
                    data.fetched_at,
                    data.status,
                    json.dumps(data.payload, ensure_ascii=False),
                    json.dumps(data.warnings, ensure_ascii=False),
                    now,
                ),
            )

    def get_fund_intraday_estimates(self) -> list[dict[str, Any]]:
        with contextlib.closing(self._get_conn()) as conn:
            return [
                dict(row)
                for row in conn.execute("SELECT * FROM fund_intraday_estimates ORDER BY code")
            ]

    def get_fund_intraday_estimates_by_code(self) -> dict[str, dict[str, Any]]:
        return {str(row["code"]): row for row in self.get_fund_intraday_estimates()}

    def save_market_quote_snapshot(self, quote: MarketQuote) -> None:
        now = datetime.now().astimezone().isoformat()
        with contextlib.closing(self._get_conn()) as conn, conn:
            conn.execute(
                """
                INSERT INTO market_quote_snapshots (
                    symbol, name, instrument_type, market, currency, last_price,
                    previous_close, change_value, change_pct, trade_date, quoted_at,
                    source, source_url, fetched_at, payload_json, warning_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    name = excluded.name,
                    instrument_type = excluded.instrument_type,
                    market = excluded.market,
                    currency = excluded.currency,
                    last_price = excluded.last_price,
                    previous_close = excluded.previous_close,
                    change_value = excluded.change_value,
                    change_pct = excluded.change_pct,
                    trade_date = excluded.trade_date,
                    quoted_at = excluded.quoted_at,
                    source = excluded.source,
                    source_url = excluded.source_url,
                    fetched_at = excluded.fetched_at,
                    payload_json = excluded.payload_json,
                    warning_json = excluded.warning_json,
                    updated_at = excluded.updated_at
                """,
                (
                    quote.symbol,
                    quote.name,
                    quote.instrument_type,
                    quote.market,
                    quote.currency,
                    quote.last_price,
                    quote.previous_close,
                    quote.change_value,
                    quote.change_pct,
                    quote.trade_date,
                    quote.quoted_at,
                    quote.source,
                    quote.source_url,
                    quote.fetched_at,
                    json.dumps(quote.payload, ensure_ascii=False),
                    json.dumps(quote.warnings, ensure_ascii=False),
                    now,
                ),
            )

    def get_market_quote_snapshots(self) -> list[dict[str, Any]]:
        with contextlib.closing(self._get_conn()) as conn:
            return [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM market_quote_snapshots ORDER BY symbol"
                )
            ]

    def record_data_source_run(
        self,
        *,
        source_key: str,
        job_type: str,
        status: str,
        started_at: str,
        completed_at: str,
        fetched_at: str | None = None,
        min_data_date: str | None = None,
        max_data_date: str | None = None,
        row_count: int | None = None,
        error_message: str | None = None,
        evidence: Mapping[str, Any] | None = None,
    ) -> int:
        if not source_key.strip() or not job_type.strip():
            raise ValueError("source_key and job_type are required")
        if status not in DATA_SOURCE_RUN_STATUS_VALUES:
            raise ValueError(f"unsupported data-source status: {status}")
        if row_count is not None and row_count < 0:
            raise ValueError("row_count must be non-negative")
        evidence_json = json.dumps(dict(evidence or {}), ensure_ascii=False, sort_keys=True)
        payload_hash = hashlib.sha256(evidence_json.encode("utf-8")).hexdigest()
        with contextlib.closing(self._get_conn()) as conn, conn:
            return _lastrowid(
                conn.execute(
                    """
                    INSERT INTO data_source_runs (
                        source_key, job_type, status, started_at, completed_at,
                        fetched_at, min_data_date, max_data_date, row_count,
                        error_message, payload_hash, evidence_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_key,
                        job_type,
                        status,
                        started_at,
                        completed_at,
                        fetched_at,
                        min_data_date,
                        max_data_date,
                        row_count,
                        error_message,
                        payload_hash,
                        evidence_json,
                        datetime.now().astimezone().isoformat(),
                    ),
                )
            )

    def get_latest_data_source_runs(self) -> list[dict[str, Any]]:
        with contextlib.closing(self._get_conn()) as conn:
            return [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT run.*
                    FROM data_source_runs AS run
                    JOIN (
                        SELECT source_key, job_type, MAX(id) AS id
                        FROM data_source_runs
                        GROUP BY source_key, job_type
                    ) AS latest ON latest.id = run.id
                    ORDER BY run.source_key, run.job_type
                    """
                )
            ]

    @staticmethod
    def _resolve_target_nav_date(
        estimate: FundIntradayEstimate, allow_same_day_target: bool, metadata: Mapping[str, Any] | None,
    ) -> tuple[str | None, str]:
        overseas = overseas_close_date(estimate.to_dict(), metadata)
        if not allow_same_day_target and not overseas:
            return None, "source_date_unverified"
        if not overseas and estimate.source not in DOMESTIC_DATED_ESTIMATE_SOURCES:
            return None, "source_mode_unverified"
        if estimate.payload.get("PTYPE") not in (None, "F"):
            return None, "source_mode_unverified"
        stamp = parse_estimate_datetime(estimate.estimated_at)
        fetched = parse_estimate_datetime(estimate.fetched_at)
        if stamp is None or fetched is None or fetched.tzinfo is None:
            return None, "quote_time_invalid"
        local = (stamp.replace(tzinfo=CHINA_TZ) if stamp.tzinfo is None else stamp).astimezone(CHINA_TZ)
        if local > fetched + timedelta(minutes=5):
            return None, "quote_time_invalid"
        if overseas:
            previous = parse_iso_date(estimate.previous_nav_date)
            if previous is None or previous >= overseas:
                return None, "baseline_mismatch"
            return overseas.isoformat(), "official_missing"
        try:
            trading = is_trading_day(CALENDAR_CN_STOCK, local.date())
        except ValueError:
            return None, "calendar_uncovered"
        if not trading or not time(15) <= local.time() < time(20):
            return None, "not_session_close"
        return local.date().isoformat(), "official_missing"

    def upsert_estimate_daily_sample(
        self,
        estimate: FundIntradayEstimate,
        observed_date: str,
        *,
        allow_same_day_target: bool = False,
    ) -> None:
        """追加报价候选；重复采集保留首次证据，允许有效采集解除临时时间阻断。"""
        if estimate.estimated_return_pct is None:
            return
        metadata = self.get_fund_metadata(estimate.code)
        domestic = allow_same_day_target and not is_overseas_estimate(metadata, None)
        target_nav_date, reason = self._resolve_target_nav_date(estimate, domestic, metadata)
        stamp = parse_estimate_datetime(estimate.estimated_at)
        if stamp is not None and stamp.tzinfo is None and domestic:
            stamp = stamp.replace(tzinfo=CHINA_TZ)
        canonical_stamp = (
            stamp.astimezone(timezone.utc).isoformat() if stamp and stamp.tzinfo
            else stamp.isoformat() if stamp else estimate.estimated_at
        )
        endpoint = urlsplit(estimate.source_url or "")
        # 不把名称、告警、采集时间、URL 批次参数或未选中的估值组写入指纹。
        identity = {
            "quoted_at": canonical_stamp,
            "estimated_nav": estimate.estimated_nav,
            "estimated_return_pct": estimate.estimated_return_pct,
            "previous_nav": estimate.previous_nav,
            "previous_nav_date": str(parse_iso_date(estimate.previous_nav_date)),
            "domestic_rule": domestic,
            "endpoint": (endpoint.netloc, endpoint.path),
            "mode": {key: estimate.payload.get(key) for key in (
                "PTYPE", "field_pair", "time_range", "detail_page_type",
                "zx_page_type", "heavy_stock_us_flag",
            )},
        }
        fingerprint = hashlib.sha256(
            json.dumps(identity, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        evidence = estimate.to_dict()
        evidence["domestic_rule_confirmed"] = domestic
        evidence["last_fetched_at"] = estimate.fetched_at
        if target_nav_date is not None:
            evidence["first_valid_fetched_at"] = estimate.fetched_at
        now = datetime.now().astimezone().isoformat()
        with contextlib.closing(self._get_conn()) as conn, conn:
            existing = conn.execute(
                """SELECT id, evidence_json, target_nav_date, attribution_reason
                   FROM fund_estimate_daily_accuracy
                   WHERE code = ? AND estimate_source = ? AND estimate_fingerprint = ?""",
                (estimate.code, estimate.source, fingerprint),
            ).fetchone()
            if existing is not None:
                saved = json.loads(existing["evidence_json"])
                old_fetched = parse_estimate_datetime(saved["last_fetched_at"])
                new_fetched = parse_estimate_datetime(estimate.fetched_at)
                recovered = (
                    existing["attribution_reason"] in ("quote_time_invalid", "source_date_unverified")
                    and target_nav_date is not None
                )
                updated = False
                if (
                    new_fetched is not None and new_fetched.tzinfo is not None
                    and (old_fetched is None or old_fetched.tzinfo is None or new_fetched > old_fetched)
                ):
                    saved["last_fetched_at"] = estimate.fetched_at
                    updated = True
                if recovered:
                    saved["first_valid_fetched_at"] = estimate.fetched_at
                if updated or recovered:
                    conn.execute(
                        """UPDATE fund_estimate_daily_accuracy SET evidence_json = ?, updated_at = ?,
                           target_nav_date = ?, attribution_reason = ? WHERE id = ?""",
                        (json.dumps(saved, ensure_ascii=False), now,
                         target_nav_date if recovered else existing["target_nav_date"],
                         reason if recovered else existing["attribution_reason"], existing["id"]),
                    )
                return
            conn.execute(
                """INSERT INTO fund_estimate_daily_accuracy (
                    code, observed_date, target_nav_date, estimated_nav, estimated_return_pct,
                    estimated_at, estimate_source, evidence_json, attribution_reason,
                    estimate_fingerprint, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (estimate.code, observed_date, target_nav_date, estimate.estimated_nav,
                 estimate.estimated_return_pct, estimate.estimated_at, estimate.source,
                 json.dumps(evidence, ensure_ascii=False), reason, fingerprint, now, now),
            )

    def reconcile_accuracy_samples(
        self, code: str, official_nav: float | None = None,
        official_return_pct: float | None = None, official_nav_date: str | None = None,
    ) -> None:
        """按收盘候选与历史官方基准对账；历史无证据结果保留但不重新认证。"""
        now = datetime.now().astimezone().isoformat()
        with contextlib.closing(self._get_conn()) as conn, conn:
            official = {}
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'fund_nav_history'").fetchone():
                official.update({row["trade_date"]: (row["unit_nav"], row["daily_return_pct"])
                                 for row in conn.execute(
                                     "SELECT trade_date, unit_nav, daily_return_pct FROM fund_nav_history WHERE fund_code = ?",
                                     (code,),
                                 )})
            official.update({row["nav_date"]: (row["official_nav"], row["official_return_pct"])
                             for row in conn.execute(
                                 "SELECT nav_date, official_nav, official_return_pct FROM fund_official_daily_profit WHERE code = ?",
                                 (code,),
                             )})
            if official_nav_date and official_nav is not None and official_return_pct is not None:
                official[official_nav_date] = (official_nav, official_return_pct)
            for row in conn.execute(
                "SELECT nav_date, nav, return_pct FROM fund_unit_nav_observations WHERE code = ?", (code,)
            ):
                observed_date, nav, rate = row
                existing = official.get(observed_date)
                if rate is None and existing and _decimal_or_none(existing[0]) == _decimal_or_none(nav):
                    rate = existing[1]
                official[observed_date] = (nav, rate)
            groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
            revisions: dict[tuple[str, datetime], list[dict[str, Any]]] = {}
            for row in conn.execute(
                """SELECT * FROM fund_estimate_daily_accuracy
                   WHERE code = ? AND evidence_json IS NOT NULL""",
                (code,),
            ):
                sample = dict(row)
                evidence = json.loads(sample["evidence_json"])
                if (
                    evidence.get("domestic_rule_confirmed")
                    and sample["estimate_source"] in DOMESTIC_DATED_ESTIMATE_SOURCES
                ):
                    stamp = _beijing_quote_time(evidence["estimated_at"])
                    if stamp is not None:
                        revisions.setdefault((sample["estimate_source"], stamp), []).append(sample)
                if sample["target_nav_date"] is not None:
                    groups.setdefault((sample["target_nav_date"], sample["estimate_source"]), []).append(sample)
            for (target, _source), candidates in groups.items():
                def quote_time(row: Mapping[str, Any]) -> datetime:
                    evidence = json.loads(row["evidence_json"])
                    stamp = _beijing_quote_time(evidence["estimated_at"])
                    assert stamp is not None
                    return stamp

                nav_date = date.fromisoformat(target)
                overseas = not json.loads(candidates[0]["evidence_json"]).get("domestic_rule_confirmed")
                if overseas:
                    previous_date = max(
                        (day for day, (value, _) in official.items()
                         if day < target and (_decimal_or_none(value) or 0) > 0),
                        default=None,
                    )
                    # 同一收盘时间可能在周一修订。仅选官方首次披露前最后采到的有效版本。
                    disclosure = conn.execute(
                        "SELECT first_seen_at FROM fund_nav_updates WHERE code = ? AND nav_date = ?",
                        (code, target),
                    ).fetchone()
                    cutoff = _beijing_quote_time(disclosure[0]) if disclosure else None
                    versions: dict[datetime, list[dict[str, Any]]] = {}
                    for row in candidates:
                        evidence = json.loads(row["evidence_json"])
                        fetched = _beijing_quote_time(evidence.get("first_valid_fetched_at") or evidence["fetched_at"])
                        if fetched and (not cutoff or fetched < cutoff) and overseas_basis_matches(evidence, nav_date):
                            versions.setdefault(fetched, []).append(row)
                    finalists = versions[max(versions)] if versions else []
                else:
                    latest = max(quote_time(row) for row in candidates)
                    finalists = [row for row in candidates if quote_time(row) == latest]
                    try:
                        previous_date = get_previous_trading_day(CALENDAR_CN_STOCK, nav_date).isoformat()
                    except ValueError:
                        previous_date = None
                previous = official.get(previous_date) if previous_date else None
                for row in candidates:
                    candidate_reason = "quote_revision_ambiguous" if row in finalists else "superseded"
                    conn.execute(
                        """UPDATE fund_estimate_daily_accuracy SET attribution_reason = ?, official_nav = NULL,
                            official_return_pct = NULL, official_nav_date = NULL, error_pct_points = NULL,
                            reconciled_at = NULL WHERE id = ?""",
                        (candidate_reason, row["id"]),
                    )
                # 官方披露后可能只滚动前值，原收盘报价未发生修订。
                rolled_ids = set()
                result = official.get(target)
                for row in finalists:
                    evidence = json.loads(row["evidence_json"])
                    if (not result or parse_iso_date(evidence.get("previous_nav_date")) != date.fromisoformat(target)
                            or _decimal_or_none(evidence.get("previous_nav")) != _decimal_or_none(result[0])):
                        continue
                    for earlier in finalists:
                        original = json.loads(earlier["evidence_json"])
                        before = parse_iso_date(original.get("previous_nav_date"))
                        rolled_fetch = parse_estimate_datetime(evidence.get("first_valid_fetched_at") or evidence["fetched_at"])
                        original_fetch = parse_estimate_datetime(original.get("first_valid_fetched_at") or original["fetched_at"])
                        if (before is not None and before.isoformat() == previous_date and previous
                                and _decimal_or_none(original.get("previous_nav")) == _decimal_or_none(previous[0])
                                and assess_estimate_basis(original, today=nav_date, metadata={"market": "CN"})["usable_for_inclusion"]
                                and rolled_fetch is not None and original_fetch is not None
                                and rolled_fetch.tzinfo is not None and original_fetch.tzinfo is not None
                                and rolled_fetch > original_fetch
                                and all(evidence.get(key) == original.get(key) for key in (
                                    "estimated_nav", "estimated_return_pct", "domestic_rule_confirmed"))
                                and all(evidence.get("payload", {}).get(key) == original.get("payload", {}).get(key)
                                        for key in ("PTYPE", "field_pair", "time_range", "detail_page_type",
                                                    "zx_page_type", "heavy_stock_us_flag"))
                                and urlsplit(evidence.get("source_url") or "")[:3]
                                    == urlsplit(original.get("source_url") or "")[:3]):
                            rolled_ids.add(row["id"])
                            break
                for row_id in rolled_ids:
                    conn.execute(
                        "UPDATE fund_estimate_daily_accuracy SET attribution_reason = ? WHERE id = ?",
                        ("official_baseline_rolled", row_id),
                    )
                finalists = [row for row in finalists if row["id"] not in rolled_ids]
                remaining = finalists if overseas else [
                    row for row in revisions[(_source, latest)] if row["id"] not in rolled_ids
                ]
                if len(finalists) != 1 or len(remaining) != 1:
                    continue
                selected = finalists[0]
                evidence = json.loads(selected["evidence_json"])
                reason = None
                nav = _decimal_or_none(result[0]) if result else None
                rate = _decimal_or_none(result[1]) if result else None
                previous_nav = _decimal_or_none(previous[0]) if previous else None
                estimate_previous = _decimal_or_none(evidence.get("previous_nav"))
                if previous_date is None:
                    reason = "baseline_missing" if overseas else "calendar_uncovered"
                elif nav is None or nav <= 0 or rate is None:
                    reason = "official_missing"
                elif (
                    previous_nav is None or previous_nav <= 0 or estimate_previous is None
                    or parse_iso_date(evidence.get("previous_nav_date")) is None
                ):
                    reason = "baseline_missing"
                elif (
                    str(parse_iso_date(evidence.get("previous_nav_date"))) != previous_date
                    or abs(estimate_previous - previous_nav) > Decimal("0.00005")
                    or abs((nav / previous_nav - 1) * 100 - rate) > NAV_RATIO_TOLERANCE_PCT
                    or (not overseas and not assess_estimate_basis(
                        evidence, today=nav_date, metadata={"market": "CN"},
                    )["usable_for_inclusion"])
                ):
                    reason = "baseline_mismatch"
                matched_nav = float(nav) if nav is not None and reason is None else None
                matched_rate = float(rate) if rate is not None and reason is None else None
                conn.execute(
                    """UPDATE fund_estimate_daily_accuracy SET
                        official_nav = ?, official_return_pct = ?, official_nav_date = ?,
                        error_pct_points = ?, reconciled_at = ?, attribution_reason = ?, updated_at = ?
                        WHERE id = ?""",
                    (matched_nav, matched_rate,
                     target if reason is None else None,
                     float(Decimal(str(selected["estimated_return_pct"])) - Decimal(str(matched_rate))) if matched_rate is not None else None,
                     now if reason is None else None, reason, now, selected["id"]),
                )

    def get_accuracy_summary(
        self, code: str, estimate_source: str, window: int = 30,
    ) -> dict[str, Any] | None:
        """只统计通过新校验的唯一净值日；待核验按观察日去重。"""
        with contextlib.closing(self._get_conn()) as conn:
            rows = conn.execute(
                """SELECT official_nav_date, error_pct_points
                   FROM fund_estimate_daily_accuracy
                   WHERE code = ? AND estimate_source = ? AND evidence_json IS NOT NULL
                     AND attribution_reason IS NULL AND reconciled_at IS NOT NULL
                     AND error_pct_points IS NOT NULL
                   ORDER BY official_nav_date DESC LIMIT ?""",
                (code, estimate_source, window),
            ).fetchall()
            pending_count = conn.execute(
                """SELECT COUNT(DISTINCT observed_date) FROM fund_estimate_daily_accuracy
                   WHERE code = ? AND estimate_source = ? AND estimated_return_pct IS NOT NULL
                     AND attribution_reason IS NOT NULL AND attribution_reason != 'superseded'
                     AND observed_date NOT IN (
                         SELECT observed_date FROM fund_estimate_daily_accuracy
                         WHERE code = ? AND estimate_source = ? AND evidence_json IS NOT NULL
                           AND attribution_reason IS NULL AND reconciled_at IS NOT NULL
                           AND error_pct_points IS NOT NULL
                     )""",
                (code, estimate_source, code, estimate_source),
            ).fetchone()[0]
            recent_samples = [dict(row) for row in conn.execute(
                """WITH ranked AS (
                    SELECT *, ROW_NUMBER() OVER (
                        PARTITION BY COALESCE(target_nav_date, observed_date), attribution_reason ORDER BY id DESC
                    ) AS rn FROM fund_estimate_daily_accuracy
                    WHERE code = ? AND estimate_source = ?
                    AND (attribution_reason IS NULL OR attribution_reason NOT IN ('superseded', 'not_session_close'))
                ) SELECT observed_date, target_nav_date, estimated_return_pct,
                    CASE WHEN attribution_reason IS NULL THEN official_return_pct END AS official_return_pct,
                    CASE WHEN attribution_reason IS NULL THEN error_pct_points END AS error_pct_points,
                    attribution_reason FROM ranked WHERE rn = 1
                    ORDER BY COALESCE(target_nav_date, observed_date) DESC, (attribution_reason IS NULL) DESC, id DESC
                    LIMIT 8""", (code, estimate_source))]
            reason_counts = {row["attribution_reason"]: row["count"] for row in conn.execute(
                """SELECT attribution_reason, COUNT(*) AS count FROM fund_estimate_daily_accuracy
                    WHERE code = ? AND estimate_source = ? AND attribution_reason IS NOT NULL
                    GROUP BY attribution_reason""", (code, estimate_source))}
        sample_count = len(rows)
        if sample_count == 0 and pending_count == 0:
            return None
        result: dict[str, Any] = {
            "recent_samples": recent_samples, "reason_counts": reason_counts,
            "source": estimate_source, "sample_count": sample_count,
            "pending_count": int(pending_count), "window": window,
        }
        if sample_count >= 3:
            errors = [float(row["error_pct_points"]) for row in rows]
            result["mae_pct_points"] = round(sum(abs(e) for e in errors) / sample_count, 4)
            result["bias_pct_points"] = round(sum(errors) / sample_count, 4)
            result["max_abs_error_pct_points"] = round(max(abs(e) for e in errors), 4)
        return result

    def get_accuracy_summaries_by_code(
        self,
        sources_by_code: Mapping[str, str],
        window: int = 30,
    ) -> dict[str, dict[str, Any]]:
        """按每只基金当前估值来源批量获取误差摘要。"""
        return {
            code: summary
            for code, source in sources_by_code.items()
            if (summary := self.get_accuracy_summary(code, source, window)) is not None
        }

    def record_official_daily_profit(
        self,
        data: FundMarketData,
        holding_amount: Any,
    ) -> bool:
        """Record observed official daily profit for one fund/nav_date.

        First write locks holding_amount. Later refreshes of the same day keep
        that amount and only update official fields / recompute profit_amount.
        Missing required fields skip the write instead of inserting zeros.
        """
        code = str(data.code or "").strip()
        nav_date = _nav_date_key(data.nav_date)
        amount = _decimal_or_none(holding_amount)
        official_return_pct = _decimal_or_none(data.daily_return_pct)
        if not code or nav_date is None or amount is None or official_return_pct is None:
            return False
        official_nav = _decimal_or_none(data.latest_nav)
        source = str(data.source or "").strip()
        now = datetime.now().astimezone().isoformat()
        with contextlib.closing(self._get_conn()) as conn, conn:
            existing = conn.execute(
                """
                SELECT holding_amount, official_nav, official_return_pct, source
                FROM fund_official_daily_profit
                WHERE code = ? AND nav_date = ?
                """,
                (code, nav_date),
            ).fetchone()
            if existing is None:
                profit_amount = compute_official_daily_profit_amount(
                    amount, official_return_pct
                )
                conn.execute(
                    """
                    INSERT INTO fund_official_daily_profit (
                        code, nav_date, holding_amount, official_nav,
                        official_return_pct, profit_amount, source,
                        recorded_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        code,
                        nav_date,
                        float(amount),
                        float(official_nav) if official_nav is not None else None,
                        float(official_return_pct),
                        float(profit_amount),
                        source,
                        now,
                        now,
                    ),
                )
                return True

            locked_amount = _decimal_or_none(existing["holding_amount"])
            if locked_amount is None:
                return False
            existing_nav = _decimal_or_none(existing["official_nav"])
            existing_return = _decimal_or_none(existing["official_return_pct"])
            existing_source = str(existing["source"] or "")
            if (
                existing_nav == official_nav
                and existing_return == official_return_pct
                and existing_source == source
            ):
                return False
            profit_amount = compute_official_daily_profit_amount(
                locked_amount, official_return_pct
            )
            conn.execute(
                """
                UPDATE fund_official_daily_profit
                SET official_nav = ?,
                    official_return_pct = ?,
                    profit_amount = ?,
                    source = ?,
                    updated_at = ?
                WHERE code = ? AND nav_date = ?
                """,
                (
                    float(official_nav) if official_nav is not None else None,
                    float(official_return_pct),
                    float(profit_amount),
                    source,
                    now,
                    code,
                    nav_date,
                ),
            )
            return True

    def get_official_daily_profit_records(self, code: str) -> list[dict[str, Any]]:
        normalized = str(code or "").strip()
        if not normalized:
            return []
        with contextlib.closing(self._get_conn()) as conn:
            return [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT code, nav_date, holding_amount, official_nav,
                           official_return_pct, profit_amount, source,
                           recorded_at, updated_at
                    FROM fund_official_daily_profit
                    WHERE code = ?
                    ORDER BY nav_date ASC
                    """,
                    (normalized,),
                )
            ]

    def get_official_daily_profit_map(self) -> dict[tuple[str, str], dict[str, Any]]:
        """批量读取所有 fund_official_daily_profit 记录，返回以 (code, nav_date) 为键的字典。"""
        with contextlib.closing(self._get_conn()) as conn:
            return {
                (str(row["code"]), str(row["nav_date"])): dict(row)
                for row in conn.execute(
                    """
                    SELECT code, nav_date, holding_amount, official_nav,
                           official_return_pct, profit_amount, source,
                           recorded_at, updated_at
                    FROM fund_official_daily_profit
                    ORDER BY nav_date ASC
                    """
                )
            }

    def seed_initial_metadata_if_needed(
        self,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        """为当前持仓基金及现金初始化最小元数据记录（若尚未存在）。"""
        def _do_seed(c: sqlite3.Connection) -> None:
            existing = {
                str(row["code"])
                for row in c.execute("SELECT code FROM fund_valuation_profiles").fetchall()
            }
            now = datetime.now().astimezone().isoformat()
            for code, meta in INITIAL_FUND_METADATA.items():
                if code not in existing:
                    c.execute(
                        """
                        INSERT INTO fund_valuation_profiles (
                            code, name, fund_type, fund_type_label, market, calendar,
                            nav_disclosure_rule, benchmark_name, benchmark_code,
                            source_url, verified_at, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            meta.code,
                            meta.name,
                            meta.fund_type,
                            meta.fund_type_label,
                            meta.market,
                            meta.calendar,
                            meta.nav_disclosure_rule,
                            meta.benchmark_name,
                            meta.benchmark_code,
                            meta.source_url,
                            meta.verified_at,
                            now,
                            now,
                        ),
                    )
                    continue
                c.execute(
                    """
                    UPDATE fund_valuation_profiles
                    SET benchmark_name = ?, benchmark_code = ?, updated_at = ?,
                        verified_at = CASE
                            WHEN code = '021011' AND source_url = ?
                                AND COALESCE(verified_at, '') < ? THEN ?
                            ELSE verified_at
                        END
                    WHERE code = ?
                    """,
                    (
                        meta.benchmark_name, meta.benchmark_code, now,
                        meta.source_url, meta.verified_at, meta.verified_at, code,
                    ),
                )

        if conn is not None:
            _do_seed(conn)
        else:
            with contextlib.closing(self._get_conn()) as new_conn, new_conn:
                _do_seed(new_conn)

    def get_fund_metadata(self, code: str) -> dict[str, Any] | None:
        """获取指定基金的元数据字典。"""
        with contextlib.closing(self._get_conn()) as conn:
            row = conn.execute(
                """
                SELECT code, name, fund_type, fund_type_label, market, calendar,
                       nav_disclosure_rule, benchmark_name, benchmark_code,
                       source_url, verified_at, created_at, updated_at
                FROM fund_valuation_profiles
                WHERE code = ?
                """,
                (code.strip(),),
            ).fetchone()
            return dict(row) if row else None

    def get_all_fund_metadata(self) -> dict[str, dict[str, Any]]:
        """获取所有基金元数据字典，按 code 索引。"""
        with contextlib.closing(self._get_conn()) as conn:
            rows = conn.execute(
                """
                SELECT code, name, fund_type, fund_type_label, market, calendar,
                       nav_disclosure_rule, benchmark_name, benchmark_code,
                       source_url, verified_at, created_at, updated_at
                FROM fund_valuation_profiles
                """
            ).fetchall()
            return {str(row["code"]): dict(row) for row in rows}

    def upsert_fund_metadata(
        self,
        metadata: Mapping[str, Any] | FundMetadata,
    ) -> None:
        """新增或更新单只基金元数据。"""
        data = metadata.to_dict() if isinstance(metadata, FundMetadata) else dict(metadata)
        required_fields = (
            "code",
            "name",
            "fund_type",
            "fund_type_label",
            "market",
            "calendar",
            "nav_disclosure_rule",
        )
        missing_fields = [name for name in required_fields if not str(data.get(name) or "").strip()]
        if missing_fields:
            raise ValueError(f"fund metadata missing required fields: {', '.join(missing_fields)}")
        now = datetime.now().astimezone().isoformat()
        with contextlib.closing(self._get_conn()) as conn, conn:
            conn.execute(
                """
                INSERT INTO fund_valuation_profiles (
                    code, name, fund_type, fund_type_label, market, calendar,
                    nav_disclosure_rule, benchmark_name, benchmark_code,
                    source_url, verified_at, created_at, updated_at
                ) VALUES (
                    :code, :name, :fund_type, :fund_type_label, :market, :calendar,
                    :nav_disclosure_rule, :benchmark_name, :benchmark_code,
                    :source_url, :verified_at, :created_at, :updated_at
                )
                ON CONFLICT(code) DO UPDATE SET
                    name = excluded.name,
                    fund_type = excluded.fund_type,
                    fund_type_label = excluded.fund_type_label,
                    market = excluded.market,
                    calendar = excluded.calendar,
                    nav_disclosure_rule = excluded.nav_disclosure_rule,
                    benchmark_name = excluded.benchmark_name,
                    benchmark_code = excluded.benchmark_code,
                    source_url = excluded.source_url,
                    verified_at = excluded.verified_at,
                    updated_at = excluded.updated_at
                """,
                {
                    "code": str(data["code"]).strip(),
                    "name": str(data["name"]).strip(),
                    "fund_type": str(data["fund_type"]).strip(),
                    "fund_type_label": str(data["fund_type_label"]).strip(),
                    "market": str(data["market"]).strip(),
                    "calendar": str(data["calendar"]).strip(),
                    "nav_disclosure_rule": str(data["nav_disclosure_rule"]).strip(),
                    "benchmark_name": data.get("benchmark_name"),
                    "benchmark_code": data.get("benchmark_code"),
                    "source_url": data.get("source_url"),
                    "verified_at": data.get("verified_at"),
                    "created_at": str(data.get("created_at") or now),
                    "updated_at": now,
                },
            )
