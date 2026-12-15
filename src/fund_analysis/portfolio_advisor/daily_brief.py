"""Frozen daily market facts and read-only official NAV comparisons."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any, Iterator

from ..fund_metadata import RULE_QDII_NEXT_DAY_NIGHT
from ..holding_nav import money, number
from ..nav_status import STATUS_UNKNOWN_RULE, _qdii_nav_day_before, resolve_nav_status
from ..today_profit import build_display_change, parse_iso_date
from ..trading_calendar import (
    CALENDAR_CN_STOCK,
    get_next_trading_day,
    get_previous_trading_day,
    is_trading_day,
)
from ..web.api_payloads import is_fund_asset

MAX_MISSING_NAV_DETAILS = 5


def _dates_after(start: date, end: date) -> Iterator[date]:
    for offset in range(1, (end - start).days + 1):
        yield start + timedelta(days=offset)


def _period_rule(metadata: dict[str, Any], as_of: datetime) -> dict[str, Any]:
    status = resolve_nav_status(metadata=metadata, nav_date=None, as_of=as_of)
    if status.status == STATUS_UNKNOWN_RULE or status.target_nav_date is None:
        return {}
    qdii = str(metadata.get("nav_disclosure_rule") or "").strip().lower() == RULE_QDII_NEXT_DAY_NIGHT
    calendar = metadata.get("calendar") if qdii else CALENDAR_CN_STOCK
    if not calendar:
        return {}
    target = date.fromisoformat(status.target_nav_date)
    try:
        previous = (
            _qdii_nav_day_before(calendar, target)
            if qdii else get_previous_trading_day(calendar, target)
        )
        covered = [day.isoformat() for day in _dates_after(previous, target)
                   if is_trading_day(calendar, day)]
        disclosure = get_next_trading_day(CALENDAR_CN_STOCK, target) if qdii else target
    except ValueError:
        return {}
    return {
        "target_nav_date": target.isoformat(),
        "expected_previous_nav_date": previous.isoformat(),
        "covered_trading_dates": covered,
        "expected_disclosure_date": disclosure.isoformat(),
        "calendar": calendar,
        "is_qdii": qdii,
    }


def read_brief_nav_evidence(
    conn: sqlite3.Connection,
    tables: set[str],
    holdings: list[dict[str, Any]],
    metadata: dict[str, dict[str, Any]],
    as_of: datetime,
) -> dict[str, Any]:
    evidence = {}
    for holding in holdings:
        if not is_fund_asset(holding):
            continue
        code = holding["code"]
        rule = _period_rule(metadata.get(code, {}), as_of)
        target = rule.get("target_nav_date")
        tracking = holding.get("nav_tracking") or {}
        basis_id = tracking.get("id") if tracking.get("status") == "ready" else None
        latest = target_observation = target_verified = None
        if "fund_unit_nav_observations" in tables:
            latest = conn.execute(
                """SELECT nav_date, nav, return_pct FROM fund_unit_nav_observations
                   WHERE code = ? AND nav_date <= ? ORDER BY nav_date DESC LIMIT 1""",
                (code, as_of.date().isoformat()),
            ).fetchone()
            if target and latest and latest["nav_date"] >= target:
                target_observation = conn.execute(
                    """SELECT nav_date, nav, return_pct FROM fund_unit_nav_observations
                       WHERE code = ? AND nav_date = ?""",
                    (code, target),
                ).fetchone()
        if target and basis_id is not None and "holding_nav_daily" in tables:
            target_verified = _verified_record(conn, basis_id, target)
        evidence[code] = {
            "rule": rule,
            "basis_id": basis_id,
            "latest": dict(latest) if latest else None,
            "target": dict(target_verified or target_observation) if target_verified or target_observation else None,
        }
    return evidence


def _verified_record(conn: sqlite3.Connection, basis_id: int, target: str) -> sqlite3.Row | None:
    return conn.execute(
        """SELECT nav_date, nav, previous_nav_date, return_pct, daily_profit
           FROM holding_nav_daily WHERE baseline_id = ? AND nav_date = ?""",
        (basis_id, target),
    ).fetchone()


def _nav_period(rule: dict[str, Any], latest: str | None, today: str) -> dict[str, Any]:
    if not rule:
        return {
            "status": "period_unknown",
            "target_nav_date": None,
            "expected_previous_nav_date": None,
            "expected_disclosure_date": None,
            "covered_trading_dates": [],
            "snapshot_latest_nav_date": latest,
            "missing_nav_dates": [],
            "missing_nav_total": 0,
            "missing_nav_truncated": 0,
        }
    target = rule["target_nav_date"]
    disclosure = rule["expected_disclosure_date"]
    previous = rule["expected_previous_nav_date"]
    missing = []
    if latest and latest < previous:
        for day in _dates_after(date.fromisoformat(latest), date.fromisoformat(previous)):
            # Earlier observations can predate the maintained calendar.
            try:
                if not is_trading_day(CALENDAR_CN_STOCK, day):
                    continue
                if rule["is_qdii"] and not is_trading_day(rule["calendar"], day):
                    continue
                due = get_next_trading_day(CALENDAR_CN_STOCK, day) if rule["is_qdii"] else day
            except ValueError:
                continue
            missing.append({"nav_date": day.isoformat(), "status": "overdue" if due.isoformat() < today else "pending"})
    missing_total = len(missing)
    truncated = max(0, missing_total - MAX_MISSING_NAV_DETAILS)
    if truncated:
        missing = missing[-MAX_MISSING_NAV_DETAILS:]
    status = "overdue" if disclosure < today else "pending"
    if latest and target <= latest:
        status = "disclosed_at_report"
    return {
        "status": status,
        "target_nav_date": target,
        "expected_previous_nav_date": previous,
        "expected_disclosure_date": disclosure,
        "covered_trading_dates": rule["covered_trading_dates"],
        "snapshot_latest_nav_date": latest,
        "missing_nav_dates": missing,
        "missing_nav_total": missing_total,
        "missing_nav_truncated": truncated,
    }


def _quote_quality(quote: dict[str, Any]) -> str:
    if quote["session_status"] == "unknown":
        return str(quote.get("session_reason") or "calendar_unknown")
    return quote["status"]


def build_daily_brief(snapshot: dict[str, Any], codes: list[str] | None, as_of: datetime) -> dict[str, Any]:
    payload = snapshot["holdings_payload"]
    rows = {row["code"]: row for row in payload["rows"] if row["is_fund_asset"]}
    if codes is not None and not rows.keys() >= set(codes):
        raise ValueError("所选基金包含当前持仓中不存在的代码")
    selected = sorted((rows[code] for code in dict.fromkeys(codes)) if codes is not None else rows.values(),
                      key=lambda row: (-(row["amount"] or 0), row["code"]))
    if not selected:
        raise ValueError("当前没有可分析的基金持仓")
    today = as_of.date().isoformat()
    funds = []
    for row in selected:
        code = row["code"]
        evidence = snapshot["brief_nav_evidence"][code]
        latest = None
        snapshot_date = parse_iso_date(row["nav_date"])
        if snapshot_date and snapshot_date <= as_of.date() and row["latest_nav"] is not None:
            latest = {
                "nav_date": snapshot_date.isoformat(),
                "nav": row["latest_nav"],
                "return_pct": row["daily_return_pct"],
            }
        observation = evidence["latest"]
        if observation and (latest is None or observation["nav_date"] > latest["nav_date"]):
            latest = observation
        period = _nav_period(evidence["rule"], latest["nav_date"] if latest else None, today)
        target = evidence["target"]
        if target is None and latest and latest["nav_date"] == period["target_nav_date"]:
            target = latest
        if target and latest and target["nav_date"] == latest["nav_date"]:
            rate = target["return_pct"] if target["return_pct"] is not None else latest["return_pct"]
            latest = {**latest, **target, "return_pct": rate}
            target = latest
        monitoring = row["monitoring_profit"]
        estimate = monitoring if monitoring["kind"] == "estimate" else None
        funds.append({
            "code": code,
            "name": row["name"],
            "amount": row["amount"],
            "basis_id": evidence["basis_id"],
            "nav_period": period,
            "official_nav": latest,
            "target_official_nav": target,
            "nav_update": row["today_nav_update"],
            "estimate": estimate,
            "estimate_unavailable_reason": row["estimated_warning"] or row["estimated_unavailable_reason"],
            "market_linkage": row.get("market_linkage"),
        })
    selected_codes = {fund["code"] for fund in funds}
    received = [fund for fund in funds if fund["nav_update"]]
    verified = [fund for fund in received if fund["nav_update"]["verified_profit"] is not None]
    estimated = [fund for fund in funds if fund["estimate"] and fund["estimate"]["amount"] is not None]
    total_amount = sum(number(fund["amount"] or 0) for fund in funds)
    verified_amount = sum(number(fund["amount"] or 0) for fund in verified)
    estimated_amount = sum(number(fund["amount"] or 0) for fund in estimated)
    return {
        "schema_version": "daily_brief.v1",
        "as_of": as_of.isoformat(),
        "today": today,
        "scope": "all" if codes is None else "selected",
        "funds": funds,
        "change": payload["summary"]["today"]["change"] if codes is None else build_display_change(
            selected, payload["summary"]["today"]["display_session"],
        ),
        "market_quotes": [
            {**quote, "quality": _quote_quality(quote)}
            for quote in payload["market_quotes"]["items"]
        ],
        "market_strip_symbols": payload["market_quotes"]["strip_symbols"],
        "nav_updates": [item for item in snapshot["nav_updates"] if item["code"] in selected_codes],
        "nav_update_summary": {
            "received_count": len(received),
            "verified_count": len(verified),
            "verified_profit": money(sum(number(fund["nav_update"]["verified_profit"]) for fund in verified))
            if verified else None,
            "verified_weight_pct": float(verified_amount * 100 / total_amount) if total_amount else None,
        },
        "estimate_summary": {
            "count": len(estimated),
            "profit": money(sum(number(fund["estimate"]["amount"]) for fund in estimated)) if estimated else None,
            "weight_pct": float(estimated_amount * 100 / total_amount) if total_amount else None,
        },
        "retroactive_verifications": [
            item for item in payload["summary"]["today"]["retroactive_verifications"]
            if item["code"] in selected_codes
        ],
    }


def post_hoc_check(
    conn: sqlite3.Connection | None,
    tables: set[str],
    report: dict[str, Any],
    today: str,
) -> list[dict[str, Any]]:
    checks = []
    for fund in report["funds"]:
        period = fund["nav_period"]
        if period["status"] == "disclosed_at_report":
            continue
        check = {"code": fund["code"], "status": "awaiting_nav", "result": None}
        checks.append(check)
        if conn is None:
            continue
        code = fund["code"]
        target = period["target_nav_date"]
        basis_id = fund["basis_id"]
        last_known = period["snapshot_latest_nav_date"]
        record = None
        if target and target <= today and basis_id is not None and "holding_nav_daily" in tables:
            record = _verified_record(conn, basis_id, target)
        if record:
            source = "holding_nav_daily"
            result = dict(record)
        else:
            source, observation = _later_nav(conn, tables, code, target, last_known, report["as_of"], today)
            if observation is None or source is None:
                continue
            previous = None
            if source == "fund_unit_nav_observations":
                previous = conn.execute(
                    """SELECT MAX(nav_date) FROM fund_unit_nav_observations WHERE code = ? AND nav_date < ?""",
                    (code, observation["nav_date"]),
                ).fetchone()[0]
            result = {**dict(observation), "previous_nav_date": previous, "daily_profit": None}

        previous_date = result["previous_nav_date"]
        if target is None:
            status = "period_unknown"
        elif record is None and basis_id is not None:
            status = (
                "basis_invalidated"
                if _is_basis_invalidated(conn, tables, basis_id)
                else "awaiting_verification"
            )
        elif previous_date and previous_date != period["expected_previous_nav_date"]:
            status = "rule_calendar_mismatch"
        elif len(period["covered_trading_dates"]) > 1:
            status = "multi_day"
        elif previous_date and len(period["covered_trading_dates"]) == 1:
            status = "verified_single_day" if record else "observed_single_day"
        else:
            status = "result_only"
        if status != "verified_single_day":
            result["daily_profit"] = None
        check.update(
            status=status,
            result={
                **result,
                "source": source,
                "span_days": (date.fromisoformat(result["nav_date"]) - date.fromisoformat(previous_date)).days
                if previous_date else None,
            },
        )
    return checks


def _is_basis_invalidated(conn: sqlite3.Connection, tables: set[str], basis_id: int) -> bool:
    if "holding_nav_baselines" not in tables:
        return False
    row = conn.execute(
        "SELECT invalidated_at FROM holding_nav_baselines WHERE id = ?",
        (basis_id,),
    ).fetchone()
    return row is None or row["invalidated_at"] is not None


def _later_nav(
    conn: sqlite3.Connection, tables: set[str], code: str, target: str | None,
    last_known: str | None, as_of: str, today: str,
) -> tuple[str | None, sqlite3.Row | None]:
    if target:
        clause = "nav_date = ?"
        params = (target,)
    elif last_known:
        clause = "nav_date > ? ORDER BY nav_date LIMIT 1"
        params = (last_known,)
    else:
        clause = "julianday(updated_at) > julianday(?) ORDER BY nav_date DESC LIMIT 1"
        params = (as_of,)
    for table, fields in (
        ("fund_unit_nav_observations", "nav, return_pct"),
        ("fund_market_snapshots", "latest_nav AS nav, daily_return_pct AS return_pct"),
    ):
        if table in tables:
            row = conn.execute(
                f"SELECT nav_date, {fields} FROM {table} WHERE code = ? AND nav_date <= ? AND {clause}",
                (code, today, *params),
            ).fetchone()
            if row and row["nav"] is not None:
                return table, row
    return None, None
