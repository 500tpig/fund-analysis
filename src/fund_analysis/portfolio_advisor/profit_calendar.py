"""Verified holding profit calendar aggregation (read-only, disclosure_date / nav_date basis)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, Mapping, Sequence

from ..fund_data import CHINA_TZ
from ..holding_nav import money, number

DateBasis = Literal["disclosure_date", "nav_date"]
VALID_DATE_BASES = {"disclosure_date", "nav_date"}

CENT = Decimal("0.01")
ZERO = Decimal("0")
ACCOUNT_CURVE_NOTE = "待补齐全部持仓净值基准并积累连续完整交易日后，再开放整账户收益率与基准走势。"


def _is_fund_holding(row: Mapping[str, Any]) -> bool:
    code = str(row.get("code") or "").strip().upper()
    if not code or code == "CASH":
        return False
    asset_type = str(row.get("asset_type") or "").strip().lower()
    if asset_type == "cash":
        return False
    amount_raw = row.get("amount")
    if amount_raw in (None, ""):
        return True
    try:
        return number(amount_raw) > ZERO
    except ValueError:
        return True


def _beijing_date_text(raw: Any) -> str | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return parsed.astimezone(CHINA_TZ).date().isoformat()
        return parsed.date().isoformat()
    except ValueError:
        if len(text) >= 10:
            try:
                return date.fromisoformat(text[:10]).isoformat()
            except ValueError:
                return None
        return None


def _parse_month(month: str | None) -> tuple[int, int] | None:
    if month is None or not str(month).strip():
        return None
    text = str(month).strip()
    parts = text.split("-")
    if len(parts) != 2 or len(parts[0]) != 4 or len(parts[1]) != 2:
        raise ValueError("月份格式须为 YYYY-MM")
    try:
        year_val = int(parts[0])
        month_val = int(parts[1])
    except ValueError as exc:
        raise ValueError("月份格式须为 YYYY-MM") from exc
    if not (2000 <= year_val <= 2100 and 1 <= month_val <= 12):
        raise ValueError("月份超出支持范围")
    return year_val, month_val


def _parse_year(year: int | None) -> int | None:
    if year is None:
        return None
    if not (2000 <= year <= 2100):
        raise ValueError("年份超出支持范围")
    return year


def _parse_date_basis(date_basis: str | None) -> DateBasis:
    if date_basis is None or not str(date_basis).strip():
        return "disclosure_date"
    cleaned = str(date_basis).strip()
    if cleaned not in VALID_DATE_BASES:
        raise ValueError("日期口径仅支持 disclosure_date 或 nav_date")
    return cleaned  # type: ignore[return-value]


def _coverage_status(*, recorded_count: int, total_holdings: int, has_unconfirmed: bool) -> str:
    if recorded_count <= 0:
        return "none"
    if total_holdings > 0 and recorded_count >= total_holdings and not has_unconfirmed:
        return "complete"
    return "partial"


def _summarize_month(
    month_key: str,
    day_entries: Sequence[Mapping[str, Any]],
    *,
    total_holdings: int,
    has_unconfirmed: bool,
) -> dict[str, Any]:
    if not day_entries:
        return {
            "month": month_key,
            "verified_profit": None,
            "recorded_days": 0,
            "positive_days": 0,
            "negative_days": 0,
            "flat_days": 0,
            "min_covered_holdings": 0,
            "max_covered_holdings": 0,
            "total_holdings": total_holdings,
            "coverage_status": "none",
            "return_rate": None,
        }

    total_profit = ZERO
    positive_days = 0
    negative_days = 0
    flat_days = 0
    counts: list[int] = []
    all_complete = True

    for day in day_entries:
        profit = number(day["verified_profit"])
        total_profit += profit
        if profit > ZERO:
            positive_days += 1
        elif profit < ZERO:
            negative_days += 1
        else:
            flat_days += 1
        counts.append(int(day["verified_count"]))
        if day["coverage_status"] != "complete":
            all_complete = False

    status = "complete" if (all_complete and not has_unconfirmed and total_holdings > 0) else "partial"
    return {
        "month": month_key,
        "verified_profit": money(total_profit),
        "recorded_days": len(day_entries),
        "positive_days": positive_days,
        "negative_days": negative_days,
        "flat_days": flat_days,
        "min_covered_holdings": min(counts),
        "max_covered_holdings": max(counts),
        "total_holdings": total_holdings,
        "coverage_status": status,
        "return_rate": None,
    }


def build_profit_calendar_payload(
    holdings_rows: Sequence[Mapping[str, Any]],
    baseline_rows: Sequence[Mapping[str, Any]],
    daily_rows: Sequence[Mapping[str, Any]],
    *,
    month: str | None = None,
    year: int | None = None,
    date_basis: str | None = None,
    today: date,
) -> dict[str, Any]:
    parsed_month = _parse_month(month)
    parsed_year = _parse_year(year)
    basis = _parse_date_basis(date_basis)
    if parsed_month is not None and parsed_year is not None and parsed_month[0] != parsed_year:
        raise ValueError("年份与月份参数不一致")

    active_holdings = [dict(row) for row in holdings_rows if _is_fund_holding(row)]
    holding_by_id = {int(row["id"]): row for row in active_holdings}
    active_codes = {str(row["code"]).strip() for row in active_holdings}

    # 按 holding_id 保留最新有效基准（invalidated_at IS NULL）
    active_baselines_by_holding: dict[int, dict[str, Any]] = {}
    for row in sorted(baseline_rows, key=lambda item: int(item.get("id") or 0)):
        if row.get("invalidated_at") is not None:
            continue
        holding_id = int(row["holding_id"])
        if holding_id not in holding_by_id:
            continue
        if str(row.get("code") or "").strip() != str(holding_by_id[holding_id]["code"]).strip():
            continue
        active_baselines_by_holding[holding_id] = dict(row)

    verified_holdings_count = 0
    verified_amount = ZERO
    total_amount = ZERO
    unconfirmed_holdings: list[dict[str, Any]] = []

    for holding in active_holdings:
        holding_id = int(holding["id"])
        amount_val = number(holding["amount"]) if holding.get("amount") not in (None, "") else ZERO
        total_amount += amount_val
        baseline = active_baselines_by_holding.get(holding_id)
        if baseline is not None and str(baseline.get("status") or "") == "ready":
            verified_holdings_count += 1
            verified_amount += amount_val
        else:
            unconfirmed_holdings.append({
                "code": str(holding["code"]),
                "name": str(holding.get("name") or holding["code"]),
                "amount": money(amount_val),
                "status": str(baseline.get("status") or "missing") if baseline is not None else "missing",
                "reason": str(baseline.get("reason") or "basis_unconfirmed") if baseline is not None else "basis_missing",
            })

    unconfirmed_holdings.sort(key=lambda item: (-number(item["amount"]), item["code"]))
    total_holdings = len(active_holdings)
    has_unconfirmed = len(unconfirmed_holdings) > 0
    verified_amount_pct = (
        money((verified_amount / total_amount) * Decimal("100"))
        if total_amount > ZERO
        else "0.00"
    )

    # 先按 (nav_date, code) 去重，保留最大 baseline_id，杜绝重复统计
    deduped_daily: dict[tuple[str, str], dict[str, Any]] = {}
    for row in sorted(daily_rows, key=lambda item: (str(item.get("nav_date") or ""), int(item.get("baseline_id") or 0))):
        code = str(row.get("code") or "").strip()
        nav_date_raw = str(row.get("nav_date") or "").strip()
        if not code or code not in active_codes or not nav_date_raw:
            continue
        try:
            nav_day = date.fromisoformat(nav_date_raw).isoformat()
            profit_val = number(row.get("daily_profit"))
        except ValueError:
            continue
        first_seen_date = _beijing_date_text(row.get("first_seen_at"))
        deduped_daily[(nav_day, code)] = {
            "code": code,
            "name": str(row.get("name") or code),
            "daily_profit": money(profit_val),
            "return_pct": (
                money(number(row["return_pct"]))
                if row.get("return_pct") not in (None, "", "--")
                else None
            ),
            "nav_date": nav_day,
            "previous_nav_date": str(row.get("previous_nav_date") or "") or None,
            "nav": str(row.get("nav") or "") or None,
            "amount": money(number(row["amount"])) if row.get("amount") not in (None, "") else None,
            "first_seen_date": first_seen_date,
            "is_delayed_disclosure": bool(first_seen_date and first_seen_date > nav_day),
        }

    items_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unattributed_records = 0
    for (_nav_day, _code), item in deduped_daily.items():
        if basis == "disclosure_date":
            bucket_day = item["first_seen_date"]
            if not bucket_day:
                unattributed_records += 1
                continue
        else:
            bucket_day = item["nav_date"]
        items_by_day[bucket_day].append(item)

    day_entries_by_month: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for bucket_day in sorted(items_by_day.keys()):
        items = sorted(
            items_by_day[bucket_day],
            key=lambda item: (-abs(number(item["daily_profit"])), item["code"], item["nav_date"]),
        )
        day_profit = sum((number(item["daily_profit"]) for item in items), ZERO)
        verified_count = len({item["code"] for item in items})
        day_entry = {
            "date": bucket_day,
            "nav_date": bucket_day,
            "verified_profit": money(day_profit),
            "verified_count": verified_count,
            "total_holdings": total_holdings,
            "coverage_status": _coverage_status(
                recorded_count=verified_count,
                total_holdings=total_holdings,
                has_unconfirmed=has_unconfirmed,
            ),
            "has_delayed_disclosure": any(item["is_delayed_disclosure"] for item in items),
            "items": items,
        }
        day_entries_by_month[bucket_day[:7]].append(day_entry)

    today_month = today.strftime("%Y-%m")
    available_months = sorted(set(day_entries_by_month.keys()) | {today_month})
    available_years = sorted({int(key[:4]) for key in available_months})

    if parsed_month is not None:
        target_year, target_month_num = parsed_month
    elif parsed_year is not None:
        target_year = parsed_year
        if parsed_year == today.year:
            target_month_num = today.month
        else:
            year_months = [m for m in available_months if m.startswith(f"{parsed_year:04d}-")]
            target_month_num = int(year_months[-1][5:7]) if year_months else 12
    else:
        target_year, target_month_num = today.year, today.month

    target_month = f"{target_year:04d}-{target_month_num:02d}"
    target_days = day_entries_by_month.get(target_month, [])
    month_summary = _summarize_month(
        target_month,
        target_days,
        total_holdings=total_holdings,
        has_unconfirmed=has_unconfirmed,
    )

    year_months_list = [
        _summarize_month(
            f"{target_year:04d}-{m:02d}",
            day_entries_by_month.get(f"{target_year:04d}-{m:02d}", []),
            total_holdings=total_holdings,
            has_unconfirmed=has_unconfirmed,
        )
        for m in range(1, 13)
    ]

    return {
        "as_of_date": today.isoformat(),
        "date_basis": basis,
        "scope": "fund_holdings_only",
        "month": target_month,
        "year": target_year,
        "unattributed_records": unattributed_records,
        "account_coverage": {
            "total_holdings": total_holdings,
            "verified_holdings": verified_holdings_count,
            "unconfirmed_count": len(unconfirmed_holdings),
            "verified_amount": money(verified_amount),
            "total_amount": money(total_amount),
            "verified_amount_pct": verified_amount_pct,
            "unconfirmed_holdings": unconfirmed_holdings,
            "account_curve_ready": False,
            "account_curve_note": ACCOUNT_CURVE_NOTE,
        },
        "month_summary": month_summary,
        "days": target_days,
        "months": year_months_list,
        "available_months": available_months,
        "available_years": available_years,
    }
