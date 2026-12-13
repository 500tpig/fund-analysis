"""Read-only SQLite snapshot reader for the main fund_analysis database.

Strictly opens the main database with SQLite read-only URI mode inside a single
read transaction, never instantiating LocalStorage (which runs DDL/migrations
and metadata seeding).
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..holding_nav import money, number, read_fund_nav_updates, read_retroactive_verifications
from ..market_quotes import build_market_quotes_payload
from ..portfolio_analysis import build_portfolio_analysis
from ..today_profit import beijing_now, beijing_today
from ..web.api_payloads import (
    build_data_freshness_api_payload,
    build_holdings_api_payload,
    estimate_failures_from_runs,
    snapshot_failures_from_runs,
)

from .daily_brief import post_hoc_check, read_brief_nav_evidence

try:
    from ..market_linkage import build_portfolio_market_linkage, build_row_market_linkage
except ImportError:  # pragma: no cover - production baseline without market_linkage
    build_portfolio_market_linkage = None  # type: ignore[assignment]
    build_row_market_linkage = None  # type: ignore[assignment]


@contextlib.contextmanager
def _read_transaction(path: Path) -> Iterator[sqlite3.Connection]:
    with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, isolation_level=None)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        conn.execute("BEGIN")
        try:
            yield conn
        finally:
            conn.execute("ROLLBACK")


def read_daily_brief_check(main_db_path: Path, report: dict[str, Any], *, now: datetime) -> list[dict[str, Any]]:
    today = beijing_today(now).isoformat()
    if not main_db_path.exists():
        return post_hoc_check(None, set(), report, today)
    with _read_transaction(main_db_path) as conn:
        return post_hoc_check(conn, _existing_tables(conn), report, today)


def _existing_tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {str(row["name"]) for row in rows}


def read_tracking_records(path: Path, *, operation_id: int | None = None,
                          decision_id: str | None = None, action: str | None = None,
                          include_linked: bool = False) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with _read_transaction(path) as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(personal_operations)")}
        if not columns or (decision_id is not None and "decision_id" not in columns):
            return []
        if operation_id is not None:
            row = conn.execute("SELECT * FROM personal_operations WHERE id = ?", (operation_id,)).fetchone()
            if row is None:
                return []
            entry = dict(row)
            decision_id, action = entry.get("decision_id"), entry.get("decision_action")
            if not include_linked or not decision_id:
                return [entry]
        rows = conn.execute("""SELECT * FROM personal_operations WHERE decision_id = ? AND decision_action = ?
                              ORDER BY nav_date, applied_on, id""", (decision_id, action))
        return [dict(row) for row in rows]


def read_tracking_nav(path: Path, codes: set[str], start: str, end: str) -> dict[str, list[dict[str, Any]]]:
    histories: dict[str, list[dict[str, Any]]] = {code: [] for code in codes}
    if not codes or not path.exists():
        return histories
    with _read_transaction(path) as conn:
        if "fund_unit_nav_observations" not in _existing_tables(conn):
            return histories
        placeholders = ", ".join("?" for _ in codes)
        rows = conn.execute(f"""SELECT code, nav_date, nav, return_pct, evidence_json
                               FROM fund_unit_nav_observations WHERE code IN ({placeholders})
                               AND nav_date BETWEEN ? AND ? ORDER BY nav_date""", (*sorted(codes), start, end))
        for row in rows:
            evidence = json.loads(row["evidence_json"])
            histories[row["code"]].append({**evidence, "FSRQ": row["nav_date"], "DWJZ": row["nav"],
                                            "JZZZL": row["return_pct"]})
    return histories


def _read_valuation_holdings(conn: sqlite3.Connection, tables: set[str]) -> list[dict[str, Any]]:
    if "holdings" not in tables:
        return []
    holdings = [dict(row) for row in conn.execute("SELECT * FROM holdings ORDER BY id")]
    baselines: dict[int, dict[str, Any]] = {}
    if "holding_nav_baselines" in tables:
        baselines = {
            int(row["holding_id"]): dict(row)
            for row in conn.execute(
                "SELECT * FROM holding_nav_baselines WHERE invalidated_at IS NULL"
            )
        }
    has_daily = "holding_nav_daily" in tables
    for row in holdings:
        baseline = baselines.get(int(row["id"]))
        row["nav_tracking"] = None
        if baseline is None:
            continue
        latest = None
        if has_daily:
            latest = conn.execute(
                """SELECT * FROM holding_nav_daily WHERE baseline_id = ?
                ORDER BY nav_date DESC LIMIT 1""",
                (baseline["id"],),
            ).fetchone()
        row["nav_tracking"] = {
            key: baseline.get(key)
            for key in (
                "id",
                "amount",
                "nav_date",
                "nav",
                "holding_profit",
                "snapshot_date",
                "source",
                "status",
                "reason",
                "last_checked_at",
            )
        }
        row["nav_tracking"]["current_holding_profit"] = (
            money(number(baseline["holding_profit"]) + number(row["amount"]) - number(baseline["amount"]))
            if baseline.get("holding_profit") is not None and row.get("amount") is not None
            else None
        )
        row["nav_tracking"]["latest"] = (
            dict(latest) if latest is not None and baseline.get("status") == "ready" else None
        )
    return holdings


def _read_latest_runs(conn: sqlite3.Connection, tables: set[str]) -> list[dict[str, Any]]:
    if "data_source_runs" not in tables:
        return []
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


def _read_accuracy_summaries(
    conn: sqlite3.Connection,
    tables: set[str],
    sources_by_code: dict[str, str],
    window: int = 30,
) -> dict[str, dict[str, Any]]:
    if "fund_estimate_daily_accuracy" not in tables:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for code, source in sources_by_code.items():
        rows = conn.execute(
            """SELECT official_nav_date, error_pct_points
               FROM fund_estimate_daily_accuracy
               WHERE code = ? AND estimate_source = ? AND evidence_json IS NOT NULL
                 AND attribution_reason IS NULL AND reconciled_at IS NOT NULL
                 AND error_pct_points IS NOT NULL
               ORDER BY official_nav_date DESC LIMIT ?""",
            (code, source, window),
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
            (code, source, code, source),
        ).fetchone()[0]
        sample_count = len(rows)
        if sample_count == 0 and pending_count == 0:
            continue
        summary: dict[str, Any] = {
            "source": source,
            "sample_count": sample_count,
            "pending_count": int(pending_count),
            "window": window,
        }
        if sample_count >= 3:
            errors = [float(row["error_pct_points"]) for row in rows]
            summary["mae_pct_points"] = round(sum(abs(e) for e in errors) / sample_count, 4)
            summary["bias_pct_points"] = round(sum(errors) / sample_count, 4)
            summary["max_abs_error_pct_points"] = round(max(abs(e) for e in errors), 4)
        result[code] = summary
    return result


def read_main_db_snapshot(
    main_db_path: Path,
    *,
    now: datetime,
    include_brief_evidence: bool = False,
    include_decision_history: bool = False,
    operations_start_on: str | None = None,
) -> dict[str, Any]:
    """Freeze a point-in-time read-only view of holdings, quotes, metadata, and operations."""
    as_of = beijing_now(now)
    today = beijing_today(as_of)
    resolved = Path(main_db_path).resolve()
    if not resolved.exists():
        empty_payload = build_holdings_api_payload(
            [],
            {},
            {},
            today=today,
            as_of=as_of,
        )
        empty_quotes = build_market_quotes_payload([], [], now=as_of)
        empty_payload["data_freshness"] = build_data_freshness_api_payload([], today=today)
        empty_payload["market_quotes"] = empty_quotes
        if build_portfolio_market_linkage is not None:
            empty_payload["market_linkage"] = build_portfolio_market_linkage([], empty_quotes)
        empty_payload["portfolio_analysis"] = build_portfolio_analysis([])
        return {
            "db_exists": False,
            "holdings_payload": empty_payload,
            "market_snapshots_by_code": {},
            "metadata_by_code": {},
            "personal_operations": [],
            "latest_runs": [],
            "brief_nav_evidence": {},
            "nav_updates": [],
            "decision_nav_history": {},
        }

    with _read_transaction(resolved) as conn:
        tables = _existing_tables(conn)
        latest_runs = _read_latest_runs(conn, tables)
        all_holdings = _read_valuation_holdings(conn, tables)
        market_snapshots = (
            {
                str(row["code"]): dict(row)
                for row in conn.execute("SELECT * FROM fund_market_snapshots ORDER BY code")
            }
            if "fund_market_snapshots" in tables
            else {}
        )
        estimates_by_code = (
            {
                str(row["code"]): dict(row)
                for row in conn.execute("SELECT * FROM fund_intraday_estimates ORDER BY code")
            }
            if "fund_intraday_estimates" in tables
            else {}
        )
        estimate_sources_by_code = {
            code: str(est.get("source") or "").strip()
            for code, est in estimates_by_code.items()
            if str(est.get("source") or "").strip()
        }
        accuracy_by_code = _read_accuracy_summaries(conn, tables, estimate_sources_by_code)
        metadata_by_code = (
            {
                str(row["code"]): dict(row)
                for row in conn.execute(
                    """SELECT code, name, fund_type, fund_type_label, market, calendar,
                              nav_disclosure_rule, benchmark_name, benchmark_code,
                              source_url, verified_at, created_at, updated_at
                       FROM fund_valuation_profiles"""
                )
            }
            if "fund_valuation_profiles" in tables
            else {}
        )
        official_daily_profits = (
            {
                (str(row["code"]), str(row["nav_date"])): dict(row)
                for row in conn.execute(
                    """SELECT code, nav_date, holding_amount, official_nav,
                              official_return_pct, profit_amount, source,
                              recorded_at, updated_at
                       FROM fund_official_daily_profit ORDER BY nav_date ASC"""
                )
            }
            if "fund_official_daily_profit" in tables
            else {}
        )
        quote_rows = (
            [dict(row) for row in conn.execute("SELECT * FROM market_quote_snapshots ORDER BY symbol")]
            if "market_quote_snapshots" in tables
            else []
        )
        operations = (
            [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM personal_operations ORDER BY created_at DESC, id DESC"
                    + ("" if operations_start_on or include_decision_history else " LIMIT 100")
                )
            ]
            if "personal_operations" in tables
            else []
        )
        nav_updates = []
        retroactive_verifications = []
        if {"fund_nav_updates", "holding_nav_baselines", "holding_nav_daily", "holdings"} <= tables:
            nav_updates = read_fund_nav_updates(conn, today)
            retroactive_verifications = read_retroactive_verifications(conn, today)
        brief_nav_evidence = (
            read_brief_nav_evidence(conn, tables, all_holdings, metadata_by_code, as_of)
            if include_brief_evidence else {}
        )
        decision_nav_history: dict[str, list[dict[str, Any]]] = {}
        if include_decision_history and "fund_unit_nav_observations" in tables:
            start = (today - timedelta(days=120)).isoformat()
            has_updates = "fund_nav_updates" in tables
            seen = "COALESCE(u.first_seen_at, n.updated_at)" if has_updates else "n.updated_at"
            first_seen = "u.first_seen_at" if has_updates else "NULL"
            join = ("LEFT JOIN fund_nav_updates AS u ON u.code = n.code AND u.nav_date = n.nav_date"
                    if has_updates else "")
            for row in conn.execute(
                f"""SELECT n.code, n.nav_date, n.nav, n.return_pct, {seen} AS seen_at, {first_seen} AS first_seen_at
                    FROM fund_unit_nav_observations AS n {join}
                    WHERE n.nav_date BETWEEN ? AND ? ORDER BY n.nav_date""",
                (start, today.isoformat()),
            ):
                decision_nav_history.setdefault(row["code"], []).append(dict(row))

    payload = build_holdings_api_payload(
        all_holdings,
        market_snapshots,
        estimates_by_code,
        estimate_failures_by_code=estimate_failures_from_runs(latest_runs),
        snapshot_failures_by_code=snapshot_failures_from_runs(latest_runs),
        accuracy_by_code=accuracy_by_code,
        metadata_by_code=metadata_by_code,
        official_daily_profits_by_code=official_daily_profits,
        nav_updates=nav_updates,
        retroactive_verifications=retroactive_verifications,
        today=today,
        as_of=as_of,
    )
    payload["data_freshness"] = build_data_freshness_api_payload(latest_runs, today=today)
    market_quotes = build_market_quotes_payload(quote_rows, latest_runs, now=as_of)
    payload["market_quotes"] = market_quotes
    if build_row_market_linkage is not None and build_portfolio_market_linkage is not None:
        quotes_by_symbol = {
            str(item.get("symbol") or ""): item
            for item in market_quotes["items"]
            if item.get("symbol")
        }
        for row in payload["rows"]:
            row["market_linkage"] = build_row_market_linkage(row, quotes_by_symbol)
        payload["market_linkage"] = build_portfolio_market_linkage(payload["rows"], market_quotes)
    payload["portfolio_analysis"] = build_portfolio_analysis(payload["rows"])

    return {
        "db_exists": True,
        "holdings_payload": payload,
        "market_snapshots_by_code": market_snapshots,
        "metadata_by_code": metadata_by_code,
        "personal_operations": operations,
        "latest_runs": latest_runs,
        "brief_nav_evidence": brief_nav_evidence,
        "nav_updates": nav_updates,
        "decision_nav_history": decision_nav_history,
    }


def read_profit_calendar_source(main_db_path: Path) -> dict[str, list[dict[str, Any]]]:
    """Read active holdings, baselines, and verified daily profits in one read-only transaction."""
    resolved = main_db_path.resolve()
    if not resolved.exists():
        return {"holdings": [], "baselines": [], "daily": []}
    with _read_transaction(resolved) as conn:
        tables = _existing_tables(conn)
        if "holdings" not in tables:
            return {"holdings": [], "baselines": [], "daily": []}
        holdings = [
            dict(row)
            for row in conn.execute("SELECT id, code, name, amount, asset_type FROM holdings ORDER BY id")
        ]
        baselines: list[dict[str, Any]] = []
        if "holding_nav_baselines" in tables:
            baselines = [
                dict(row)
                for row in conn.execute(
                    """SELECT id, holding_id, code, amount, nav_date, status, reason, invalidated_at
                       FROM holding_nav_baselines
                       WHERE invalidated_at IS NULL
                       ORDER BY id"""
                )
            ]
        daily: list[dict[str, Any]] = []
        if {"holding_nav_baselines", "holding_nav_daily"} <= tables:
            has_updates = "fund_nav_updates" in tables
            seen_col = "u.first_seen_at" if has_updates else "NULL"
            join_updates = (
                "LEFT JOIN fund_nav_updates AS u ON u.code = b.code AND u.nav_date = d.nav_date"
                if has_updates
                else ""
            )
            daily = [
                dict(row)
                for row in conn.execute(
                    f"""SELECT d.baseline_id, d.nav_date, d.previous_nav_date, d.nav, d.amount,
                               d.daily_profit, d.return_pct, b.code, h.name, {seen_col} AS first_seen_at
                        FROM holding_nav_daily AS d
                        JOIN holding_nav_baselines AS b ON b.id = d.baseline_id
                        JOIN holdings AS h ON h.id = b.holding_id AND h.code = b.code
                        {join_updates}
                        WHERE b.invalidated_at IS NULL AND b.status = 'ready'
                        ORDER BY d.nav_date ASC, d.baseline_id ASC"""
                )
            ]
    return {"holdings": holdings, "baselines": baselines, "daily": daily}
