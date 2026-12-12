"""Deterministic cash ledger, 5-scenario stress test, action timing, and 36-month runway.

All monetary math uses Decimal rounded to 0.01 (ROUND_HALF_UP).
This module stays strictly inside the private backend and never touches main or simulation DBs.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping, Sequence

from ..trading_calendar import CALENDAR_CN_STOCK, SUPPORTED_CALENDAR_YEARS, is_trading_day

ZERO = Decimal("0")
CENT = Decimal("0.01")
CUTOFF_TIME = time(15, 0, 0)
RUNWAY_MONTHS = 36
_ISO_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")

SCENARIO_KEYS = (
    "normal",
    "salary_delayed",
    "redemption_delayed",
    "without_pending",
    "combined_stress",
)

SCENARIO_LABELS = {
    "normal": "正常按期",
    "salary_delayed": "仅工资晚到",
    "redemption_delayed": "仅赎回款晚到",
    "without_pending": "赎回全程未到",
    "combined_stress": "组合压力（工资晚到+赎回未到）",
}


def d_val(value: Any) -> Decimal | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        val = value if isinstance(value, Decimal) else Decimal(str(value))
    except Exception:
        return None
    return val if val.is_finite() else None


def money_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(CENT, rounding=ROUND_HALF_UP), ".2f")


def format_yuan(value: Decimal | None) -> str:
    if value is None:
        return "未知"
    return f"{value.quantize(CENT, rounding=ROUND_HALF_UP):,.2f} 元"


def month_end(day: date) -> date:
    last = calendar.monthrange(day.year, day.month)[1]
    return date(day.year, day.month, last)


def add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta
    return total // 12, (total % 12) + 1


def parse_verified_date(text: str | None) -> date | None:
    if not text:
        return None
    match = _ISO_DATE_RE.match(str(text).strip())
    if not match:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


@dataclass(frozen=True)
class FlowEntry:
    day: date
    direction: str  # inflow | outflow
    amount: Decimal
    category: str
    label: str
    is_pending_arrival: bool = False
    fund_code: str | None = None
    event_id: str | None = None
    original_day: date | None = None


# ---- 安全交易日历封装（跨未覆盖年份不抛错，且绝不拿工作日冒充正式交易日） --------


def safe_is_trading_day(cal_name: str, day: date) -> bool | None:
    """Return True/False when calendar covers day.year, or None if uncovered."""
    if day.year not in SUPPORTED_CALENDAR_YEARS:
        return None
    try:
        return is_trading_day(cal_name, day)
    except ValueError:
        return None


def safe_next_trading_day(
    cal_name: str,
    after_day: date,
    *,
    closed_dates: set[str] | None = None,
    max_scan_days: int = 45,
) -> tuple[date | None, str]:
    """Find next verified trading day strictly after after_day without raising on uncovered years."""
    closed = closed_dates or set()
    cur = after_day + timedelta(days=1)
    for _ in range(max_scan_days):
        status = safe_is_trading_day(cal_name, cur)
        if status is None:
            return None, "calendar_unverified"
        if status and cur.isoformat() not in closed:
            return cur, "verified"
        cur += timedelta(days=1)
    return None, "calendar_unverified"


def safe_add_trading_days(
    cal_name: str,
    base_day: date,
    count: int,
    *,
    max_scan_days: int = 60,
) -> tuple[date | None, str]:
    """Advance `count` verified trading days strictly after base_day."""
    cur = base_day
    added = 0
    steps = 0
    while added < count and steps < max_scan_days:
        cur += timedelta(days=1)
        steps += 1
        status = safe_is_trading_day(cal_name, cur)
        if status is None:
            return None, "calendar_unverified"
        if status:
            added += 1
    if added == count:
        return cur, "verified"
    return None, "calendar_unverified"


def resolve_first_valid_trade_day(
    local_now: datetime,
    *,
    cal_name: str = CALENDAR_CN_STOCK,
    closed_dates: set[str] | None = None,
) -> dict[str, Any]:
    """Resolve the earliest valid application trade day applying Beijing 15:00 cutoff.

    Strictly: < 15:00:00 on an open trading day -> today; >= 15:00:00 or non-trading -> next trading day.
    """
    closed = closed_dates or set()
    today = local_now.date()
    before_cutoff = local_now.time() < CUTOFF_TIME
    today_trading = safe_is_trading_day(cal_name, today)

    if today_trading is None:
        return {
            "effective_trade_date": None,
            "is_today": False,
            "before_cutoff": before_cutoff,
            "calendar_status": "calendar_unverified",
            "reason": f"{today.year} 年正式休市日历尚未取得，有效交易日待核对",
        }

    if today_trading and today.isoformat() not in closed and before_cutoff:
        return {
            "effective_trade_date": today,
            "is_today": True,
            "before_cutoff": True,
            "calendar_status": "verified",
            "reason": f"当前处于交易日 15:00 前，{today.isoformat()} 15:00 前提交归属当日交易日",
        }

    nxt, nxt_status = safe_next_trading_day(cal_name, today, closed_dates=closed)
    if not today_trading:
        shift_reason = "今日为非交易日"
    elif today.isoformat() in closed:
        shift_reason = "今日为基金非开放日"
    else:
        shift_reason = "已过北京时间 15:00 申购截止时间"

    if nxt is None:
        return {
            "effective_trade_date": None,
            "is_today": False,
            "before_cutoff": before_cutoff,
            "calendar_status": "calendar_unverified",
            "reason": f"{shift_reason}，顺延至次一交易日跨入未覆盖日历年份，待核对",
        }

    return {
        "effective_trade_date": nxt,
        "is_today": False,
        "before_cutoff": before_cutoff,
        "calendar_status": nxt_status,
        "reason": f"{shift_reason}，顺延至下一有效交易日 {nxt.isoformat()}（15:00 前提交）",
    }


def estimate_confirm_date(
    trade_date: date | None,
    *,
    is_qdii: bool = False,
    cal_name: str = CALENDAR_CN_STOCK,
) -> dict[str, Any]:
    """Estimate confirmation date from trade_date; never fabricates across uncovered years."""
    confirm_days = 2 if is_qdii else 1
    rule_label = "QDII 常见 T+2 交易日确认（参考，以支付宝下单页为准）" if is_qdii else "境内常规 T+1 交易日确认（参考，以支付宝下单页为准）"
    if trade_date is None:
        return {
            "date": None,
            "status": "calendar_unverified",
            "confirm_working_days": confirm_days,
            "note": "有效交易日未核实，预计确认日待核对",
        }
    cday, status = safe_add_trading_days(cal_name, trade_date, confirm_days)
    if cday is None:
        return {
            "date": None,
            "status": "calendar_unverified",
            "confirm_working_days": confirm_days,
            "note": f"确认日跨入未覆盖日历年份（{rule_label}），待核对",
        }
    return {
        "date": cday.isoformat(),
        "status": "reference",
        "confirm_working_days": confirm_days,
        "note": rule_label,
    }


def _next_weekday(day: date, *, closed_dates: set[str]) -> date:
    cur = day
    while cur.weekday() >= 5 or cur.isoformat() in closed_dates:
        cur += timedelta(days=1)
    return cur


# ---- 现金事件与定投展开（支持按月固定发生日+精确去重、逾期保守处理、跨年按频率保守估扣） --------


def expand_cash_events(
    cash_events: Sequence[Mapping[str, Any]],
    *,
    start_day: date,
    end_day: date,
    profile_updated_at: str | None,
    add_private_evidence,
    gaps: list[dict[str, Any]],
    record_evidence: bool = True,
) -> dict[str, Any]:
    """Expand one-time and monthly cash events into FlowEntries with strict reconciliation."""
    flows: list[FlowEntry] = []
    reconciliation_items: list[dict[str, Any]] = []
    pending_redemption_total = ZERO
    has_overdue_unreconciled = False
    monthly_salary_total = ZERO
    monthly_living_total = ZERO

    for event in cash_events:
        amt = d_val(event.get("amount")) or ZERO
        if amt <= ZERO:
            continue
        direction = str(event.get("direction") or "outflow")
        category = str(event.get("category") or "other")
        status = str(event.get("status") or "planned")
        recurrence = str(event.get("recurrence") or "once")
        included = bool(event.get("included_in_starting_cash", False))
        day_text = event.get("event_date")
        ev_day = date.fromisoformat(day_text) if day_text else None
        end_text = event.get("end_date")
        rule_end = date.fromisoformat(end_text) if end_text else None
        dom_raw = event.get("day_of_month")
        dom = int(dom_raw) if dom_raw is not None else None
        inc_occ_text = event.get("included_occurrence_date")
        inc_occ = date.fromisoformat(inc_occ_text) if inc_occ_text else None
        is_pending_arrival = category == "pending_redemption" or status == "pending_arrival"

        ev_id = None
        if record_evidence:
            details: dict[str, Any] = {
                "类别": category,
                "重复方式": f"每月 {dom} 日" if recurrence == "monthly" and dom is not None else "单次",
                "生效/预计日期": day_text or "待定",
                "已计入起点现金": (
                    f"已结清至 {inc_occ_text} 期"
                    if (included and recurrence == "monthly" and inc_occ_text)
                    else ("是（不重复计算）" if included else "否")
                ),
                "凭证": event.get("voucher_ref"),
            }
            if end_text:
                details["规则结束日"] = end_text
            ev_id = add_private_evidence(
                kind="cash_event",
                source="个人现金事件",
                record=f"{event['label']}（{'入账' if direction == 'inflow' else '支出'} {format_yuan(amt)}）",
                obtained_at=profile_updated_at,
                status=status,
                details=details,
            )

        if recurrence == "monthly":
            if direction == "inflow" and category == "salary":
                monthly_salary_total += amt
            elif direction == "outflow" and category == "living_expense":
                monthly_living_total += amt

            eff_day = ev_day
            if eff_day is None or dom is None:
                if record_evidence:
                    gaps.append(
                        {
                            "code": "monthly_event_incomplete",
                            "fund_code": event.get("fund_code"),
                            "severity": "warning",
                            "label": f"按月事件「{event['label']}」缺少生效日或每月发生日，暂未展开。",
                            "evidence_ids": [ev_id] if ev_id else [],
                        }
                    )
                continue

            effective_end = min(end_day, rule_end) if rule_end is not None else end_day
            if eff_day > effective_end:
                continue

            cur_y, cur_m = eff_day.year, eff_day.month
            end_ym = (effective_end.year, effective_end.month)
            while (cur_y, cur_m) <= end_ym:
                last_dom = calendar.monthrange(cur_y, cur_m)[1]
                occ = date(cur_y, cur_m, min(dom, last_dom))
                cur_y, cur_m = add_months(cur_y, cur_m, 1)
                if occ < eff_day or occ > effective_end:
                    continue
                if included and inc_occ is not None and occ <= inc_occ:
                    if record_evidence and occ == inc_occ:
                        reconciliation_items.append(
                            {
                                "id": f"{event['id']}@{occ.isoformat()}",
                                "label": f"{event['label']}（{occ.isoformat()} 期）",
                                "amount": money_str(amt),
                                "direction": direction,
                                "category": category,
                                "status": status,
                                "event_date": occ.isoformat(),
                                "included_in_starting_cash": True,
                                "treatment": f"已结清至 {occ.isoformat()} 期，后续月份照常扣加。",
                                "evidence_id": ev_id,
                            }
                        )
                    continue

                if occ < start_day:
                    # 报告日前未核对的往期发生日：支出按今日待扣保守计入，收入列为在途待核对
                    has_overdue_unreconciled = True
                    if direction == "outflow":
                        flows.append(
                            FlowEntry(
                                day=start_day,
                                direction="outflow",
                                amount=amt,
                                category=category,
                                label=f"{event['label']}（原 {occ.isoformat()} 待核，保守按今日待扣）",
                                is_pending_arrival=False,
                                fund_code=event.get("fund_code"),
                                event_id=event["id"],
                                original_day=occ,
                            )
                        )
                        if record_evidence:
                            gaps.append(
                                {
                                    "code": "overdue_outflow_unreconciled",
                                    "fund_code": event.get("fund_code"),
                                    "severity": "warning",
                                    "label": f"支出「{event['label']}」({occ.isoformat()}) 早于报告日且未标已含起点，保守按今日待扣测算，请先核对是否已扣款。",
                                    "evidence_ids": [ev_id] if ev_id else [],
                                }
                            )
                            reconciliation_items.append(
                                {
                                    "id": f"{event['id']}@{occ.isoformat()}",
                                    "label": f"{event['label']}（原 {occ.isoformat()}）",
                                    "amount": money_str(amt),
                                    "direction": direction,
                                    "category": category,
                                    "status": "overdue_unreconciled",
                                    "event_date": occ.isoformat(),
                                    "included_in_starting_cash": False,
                                    "treatment": f"早于报告日且未标已含起点，保守按今日（{start_day.isoformat()}）待扣计入。",
                                    "evidence_id": ev_id,
                                }
                            )
                    else:
                        if record_evidence:
                            gaps.append(
                                {
                                    "code": "overdue_inflow_pending",
                                    "fund_code": event.get("fund_code"),
                                    "severity": "warning",
                                    "label": f"收入「{event['label']}」({occ.isoformat()}) 早于报告日且未标已入起点，继续列为在途待核对，未计入可用现金。",
                                    "evidence_ids": [ev_id] if ev_id else [],
                                }
                            )
                            reconciliation_items.append(
                                {
                                    "id": f"{event['id']}@{occ.isoformat()}",
                                    "label": f"{event['label']}（原 {occ.isoformat()}）",
                                    "amount": money_str(amt),
                                    "direction": direction,
                                    "category": category,
                                    "status": "overdue_pending",
                                    "event_date": occ.isoformat(),
                                    "included_in_starting_cash": False,
                                    "treatment": "早于报告日且未确认入账，继续列为在途，不计入可用现金。",
                                    "evidence_id": ev_id,
                                }
                            )
                    continue

                flows.append(
                    FlowEntry(
                        day=occ,
                        direction=direction,
                        amount=amt,
                        category=category,
                        label=event["label"],
                        is_pending_arrival=is_pending_arrival and direction == "inflow",
                        fund_code=event.get("fund_code"),
                        event_id=event["id"],
                        original_day=occ,
                    )
                )
            continue

        # 单次事件
        if included:
            if record_evidence:
                reconciliation_items.append(
                    {
                        "id": event["id"],
                        "label": event["label"],
                        "amount": money_str(amt),
                        "direction": direction,
                        "category": category,
                        "status": status,
                        "event_date": day_text,
                        "included_in_starting_cash": True,
                        "treatment": "已包含在起点现金中，本次测算不重复扣加。",
                        "evidence_id": ev_id,
                    }
                )
            continue

        if is_pending_arrival and direction == "inflow":
            pending_redemption_total += amt
            if ev_day is not None and ev_day < start_day:
                has_overdue_unreconciled = True
                if record_evidence:
                    gaps.append(
                        {
                            "code": "overdue_inflow_pending",
                            "fund_code": event.get("fund_code"),
                            "severity": "warning",
                            "label": f"待到账款项「{event['label']}」预计日（{day_text}）已过且未标已含起点，继续列为在途，未计入可用现金。",
                            "evidence_ids": [ev_id] if ev_id else [],
                        }
                    )
                    reconciliation_items.append(
                        {
                            "id": event["id"],
                            "label": event["label"],
                            "amount": money_str(amt),
                            "direction": direction,
                            "category": category,
                            "status": "overdue_pending",
                            "event_date": day_text,
                            "included_in_starting_cash": False,
                            "treatment": "预计到账日已过且未确认入账，继续列为在途，不增加可用现金。",
                            "evidence_id": ev_id,
                        }
                    )
                continue

            if ev_day is not None:
                flows.append(
                    FlowEntry(
                        day=ev_day,
                        direction="inflow",
                        amount=amt,
                        category="pending_redemption",
                        label=event["label"],
                        is_pending_arrival=True,
                        fund_code=event.get("fund_code"),
                        event_id=event["id"],
                        original_day=ev_day,
                    )
                )
                treatment = f"到账前不增加保守可用现金；正常情景按 {day_text} 到账计入，赎回晚到与未到账情景单列压力检验。"
            else:
                treatment = "到账日期未知，本次测算按 0 元增加可用现金，实到后再入账。"
            if record_evidence:
                reconciliation_items.append(
                    {
                        "id": event["id"],
                        "label": event["label"],
                        "amount": money_str(amt),
                        "direction": direction,
                        "category": category,
                        "status": status,
                        "event_date": day_text,
                        "included_in_starting_cash": False,
                        "treatment": treatment,
                        "evidence_id": ev_id,
                    }
                )
            continue

        if direction == "inflow" and ev_day is None:
            if record_evidence:
                gaps.append(
                    {
                        "code": "inflow_date_missing",
                        "fund_code": event.get("fund_code"),
                        "severity": "warning",
                        "label": f"入账项目「{event['label']}」缺少预计到账日，保守未计入可用现金。",
                        "evidence_ids": [ev_id] if ev_id else [],
                    }
                )
                reconciliation_items.append(
                    {
                        "id": event["id"],
                        "label": event["label"],
                        "amount": money_str(amt),
                        "direction": direction,
                        "category": category,
                        "status": status,
                        "event_date": None,
                        "included_in_starting_cash": False,
                        "treatment": "缺预计到账日，保守未计入。",
                        "evidence_id": ev_id,
                    }
                )
            continue

        if ev_day is not None and ev_day < start_day:
            has_overdue_unreconciled = True
            if direction == "outflow":
                flows.append(
                    FlowEntry(
                        day=start_day,
                        direction="outflow",
                        amount=amt,
                        category=category,
                        label=f"{event['label']}（原 {day_text} 待核，保守按今日待扣）",
                        is_pending_arrival=False,
                        fund_code=event.get("fund_code"),
                        event_id=event["id"],
                        original_day=ev_day,
                    )
                )
                if record_evidence:
                    gaps.append(
                        {
                            "code": "overdue_outflow_unreconciled",
                            "fund_code": event.get("fund_code"),
                            "severity": "warning",
                            "label": f"支出「{event['label']}」（原定 {day_text}）早于报告日且未标已含起点，已按今日待扣做保守测算，请核对是否已支出。",
                            "evidence_ids": [ev_id] if ev_id else [],
                        }
                    )
                    reconciliation_items.append(
                        {
                            "id": event["id"],
                            "label": event["label"],
                            "amount": money_str(amt),
                            "direction": direction,
                            "category": category,
                            "status": "overdue_unreconciled",
                            "event_date": day_text,
                            "included_in_starting_cash": False,
                            "treatment": f"预计支出日（{day_text}）已过且未核对，保守按今日（{start_day.isoformat()}）待扣计入。",
                            "evidence_id": ev_id,
                        }
                    )
            else:
                if record_evidence:
                    gaps.append(
                        {
                            "code": "overdue_inflow_pending",
                            "fund_code": event.get("fund_code"),
                            "severity": "warning",
                            "label": f"收入「{event['label']}」（原定 {day_text}）早于报告日且未确认入起点，继续列为在途，未计入可用现金。",
                            "evidence_ids": [ev_id] if ev_id else [],
                        }
                    )
                    reconciliation_items.append(
                        {
                            "id": event["id"],
                            "label": event["label"],
                            "amount": money_str(amt),
                            "direction": direction,
                            "category": category,
                            "status": "overdue_pending",
                            "event_date": day_text,
                            "included_in_starting_cash": False,
                            "treatment": "预计入账日已过且未确认到账，继续列为在途，不计入可用现金。",
                            "evidence_id": ev_id,
                        }
                    )
            continue

        effective_day = ev_day or start_day
        flows.append(
            FlowEntry(
                day=effective_day,
                direction=direction,
                amount=amt,
                category=category,
                label=event["label"],
                is_pending_arrival=False,
                fund_code=event.get("fund_code"),
                event_id=event["id"],
                original_day=ev_day,
            )
        )
        if record_evidence and (
            status in {"pending_confirmation", "pending_arrival"}
            or category in {"pending_purchase", "pending_redemption"}
        ):
            reconciliation_items.append(
                {
                    "id": event["id"],
                    "label": event["label"],
                    "amount": money_str(amt),
                    "direction": direction,
                    "category": category,
                    "status": status,
                    "event_date": effective_day.isoformat(),
                    "included_in_starting_cash": False,
                    "treatment": f"按 {effective_day.isoformat()} {'入账' if direction == 'inflow' else '扣款'}计入推算。",
                    "evidence_id": ev_id,
                }
            )

    return {
        "flows": flows,
        "reconciliation_items": reconciliation_items,
        "pending_redemption_total": pending_redemption_total,
        "has_overdue_unreconciled": has_overdue_unreconciled,
        "monthly_salary_total": monthly_salary_total,
        "monthly_living_total": monthly_living_total,
    }


def expand_recurring_flows(
    plan: Mapping[str, Any],
    *,
    start_day: date,
    end_day: date,
    closed_dates: set[str],
    amount_override: Decimal | None,
    gaps: list[dict[str, Any]],
    assumptions: list[str] | None = None,
) -> tuple[list[FlowEntry], Decimal]:
    """Expand one recurring plan into dated outflow entries.

    Uncovered calendar years (e.g. 2027+) use explicit frequency-specific conservative
    workday estimates for cash outflow projection only:
    - daily_calendar: every calendar day (excluding closed_dates)
    - daily_trading: Mon-Fri workdays (excluding closed_dates)
    - weekly / biweekly: keep original weekday (1-5) and 1w/2w cadence
    - monthly: keep once-per-month cadence; if target date falls on non-trading/weekend,
      shift to next trading day / workday; drop if shifted beyond window_end.
    - period_remaining: deduct strictly ONCE at window_start (never repeated monthly).
    """
    status = str(plan.get("status") or "active")
    if status == "paused":
        return [], ZERO
    base_amount = amount_override if amount_override is not None else (d_val(plan.get("amount")) or ZERO)
    if base_amount <= ZERO:
        return [], ZERO

    plan_start = date.fromisoformat(plan["start_date"]) if plan.get("start_date") else start_day
    plan_end = date.fromisoformat(plan["end_date"]) if plan.get("end_date") else end_day
    window_start = max(start_day, plan_start)
    window_end = min(end_day, plan_end)
    if window_start > window_end:
        return [], ZERO

    freq = str(plan.get("frequency") or "daily_trading")
    cal_name = str(plan.get("calendar") or CALENDAR_CN_STOCK)
    fund_code = str(plan.get("fund_code") or "")
    fund_name = str(plan.get("fund_name") or fund_code)
    occupied_today = d_val(plan.get("today_occupied_amount")) or ZERO
    today_included = bool(plan.get("today_included_in_starting_cash", True))

    if freq == "period_remaining":
        return [
            FlowEntry(
                day=window_start,
                direction="outflow",
                amount=base_amount,
                category="recurring",
                label=f"{fund_code} {fund_name} 本期其余定投",
                fund_code=fund_code,
                event_id=plan.get("id"),
            )
        ], ZERO

    days: list[tuple[date, str | None]] = []  # (deduction_day, extra_note)
    uncovered_years: set[int] = set()
    cross_month_shifts: list[str] = []
    target_weekday = int(plan.get("weekday") or plan_start.isoweekday())
    target_dom = int(plan.get("day_of_month") or plan_start.day)

    if freq == "monthly":
        cur_y, cur_m = plan_start.year, plan_start.month
        end_ym = (window_end.year, window_end.month)
        while (cur_y, cur_m) <= end_ym:
            last_day = calendar.monthrange(cur_y, cur_m)[1]
            target_day = date(cur_y, cur_m, min(target_dom, last_day))
            cur_y, cur_m = add_months(cur_y, cur_m, 1)
            if target_day < plan_start:
                continue

            scheduled = target_day
            note: str | None = None
            while scheduled <= window_end:
                t_status = safe_is_trading_day(cal_name, scheduled)
                if t_status is None:
                    uncovered_years.add(scheduled.year)
                    if scheduled.weekday() < 5 and scheduled.isoformat() not in closed_dates:
                        break
                    scheduled += timedelta(days=1)
                else:
                    if t_status and scheduled.isoformat() not in closed_dates:
                        break
                    scheduled += timedelta(days=1)
            if scheduled > window_end:
                continue
            if scheduled < window_start:
                continue
            if scheduled.month != target_day.month:
                note = f"原定 {target_day.isoformat()} 遇非交易日/周末顺延至 {scheduled.isoformat()}"
                cross_month_shifts.append(note)
            days.append((scheduled, note))
    else:
        cur = window_start
        while cur <= window_end:
            cur_iso = cur.isoformat()
            if cur_iso in closed_dates:
                cur += timedelta(days=1)
                continue
            if freq == "daily_calendar":
                days.append((cur, None))
            elif freq == "daily_trading":
                t_status = safe_is_trading_day(cal_name, cur)
                if t_status is None:
                    uncovered_years.add(cur.year)
                    if cur.weekday() < 5:
                        days.append((cur, None))
                elif t_status:
                    days.append((cur, None))
            elif freq in {"weekly", "biweekly"}:
                weeks_diff = (cur - plan_start).days // 7
                step_ok = True if freq == "weekly" else (weeks_diff % 2 == 0)
                if cur.isoweekday() == target_weekday and step_ok:
                    t_status = safe_is_trading_day(cal_name, cur)
                    if t_status is None:
                        uncovered_years.add(cur.year)
                        if cur.weekday() < 5:
                            days.append((cur, None))
                    elif t_status:
                        days.append((cur, None))
            cur += timedelta(days=1)

    if uncovered_years:
        years_text = "、".join(str(y) for y in sorted(uncovered_years))
        freq_rule_desc = {
            "daily_trading": "按每个工作日（周一至周五）保守估扣",
            "weekly": f"保留每周（周{target_weekday}）原频率保守估扣",
            "biweekly": f"保留每两周（周{target_weekday}）原频率保守估扣",
            "monthly": f"保留每月 {target_dom} 日原频率（遇周末顺延至下个工作日，超截止日不扣）保守估扣",
        }.get(freq, "按工作日保守估扣")
        msg = f"{fund_code} 定投排期跨入 {years_text} 年（正式休市日历未取得），支出估算已{freq_rule_desc}；仅用于现金底账支出测算。"
        if cross_month_shifts:
            msg += f"（其中 {'; '.join(cross_month_shifts[:2])}）"
        gaps.append(
            {
                "code": "calendar_unknown",
                "fund_code": fund_code,
                "severity": "warning",
                "label": msg,
            }
        )
        if assumptions is not None and msg not in assumptions:
            assumptions.append(msg)

    flows: list[FlowEntry] = []
    skipped_today = ZERO
    for d, note in days:
        amt = base_amount
        if d == start_day and occupied_today > ZERO and today_included:
            skipped = min(amt, occupied_today)
            amt = max(ZERO, amt - skipped)
            skipped_today += skipped
            if amt <= ZERO:
                continue
        lbl = f"{fund_code} {fund_name} 定投"
        if note:
            lbl = f"{lbl}（{note}）"
        flows.append(
            FlowEntry(
                day=d,
                direction="outflow",
                amount=amt,
                category="recurring",
                label=lbl,
                fund_code=fund_code,
                event_id=plan.get("id"),
            )
        )
    return flows, skipped_today


# ---- 五情景逐日现金流模拟（情景偏移后严格 [start_day, end_day] 截断，未入账留作期末在途） --------


def _run_single_scenario(
    *,
    starting_cash: Decimal,
    cash_floor: Decimal,
    entries: Sequence[FlowEntry],
    start_day: date,
    end_day: date,
    include_daily_rows: bool = True,
) -> dict[str, Any]:
    by_day: dict[date, list[FlowEntry]] = {}
    deferred_after_horizon: list[dict[str, Any]] = []
    deferred_total = ZERO

    for entry in entries:
        if entry.day > end_day:
            if entry.direction == "inflow":
                deferred_total += entry.amount
                deferred_after_horizon.append(
                    {
                        "label": entry.label,
                        "category": entry.category,
                        "amount": money_str(entry.amount),
                        "original_date": (entry.original_day or entry.day).isoformat(),
                        "shifted_date": entry.day.isoformat(),
                    }
                )
            continue
        if entry.day < start_day:
            continue
        by_day.setdefault(entry.day, []).append(entry)

    salary_dates = sorted(
        entry.day
        for day_entries in by_day.values()
        for entry in day_entries
        if entry.direction == "inflow" and entry.category == "salary"
    )
    first_salary_day = salary_dates[0] if salary_dates else None

    balance = starting_cash
    min_balance = starting_cash
    min_date = start_day
    pre_salary_min = starting_cash
    pre_salary_same_day_min = starting_cash
    total_outflow = ZERO
    total_inflow = ZERO

    daily_raw: list[dict[str, Any]] = []
    cur = start_day
    while cur <= end_day:
        day_items = by_day.get(cur, [])
        opening = balance
        outflows = sum((it.amount for it in day_items if it.direction == "outflow"), ZERO)
        inflows = sum((it.amount for it in day_items if it.direction == "inflow"), ZERO)
        total_outflow += outflows
        total_inflow += inflows

        # 同日先扣支出检查保留线
        intraday_min = opening - outflows
        if intraday_min < min_balance:
            min_balance = intraday_min
            min_date = cur
        if first_salary_day is not None:
            if cur < first_salary_day and intraday_min < pre_salary_min:
                pre_salary_min = intraday_min
            if cur <= first_salary_day and intraday_min < pre_salary_same_day_min:
                pre_salary_same_day_min = intraday_min

        closing = intraday_min + inflows
        if first_salary_day is not None and cur < first_salary_day and closing < pre_salary_min:
            pre_salary_min = closing

        balance = closing
        if include_daily_rows:
            daily_raw.append(
                {
                    "date_obj": cur,
                    "date": cur.isoformat(),
                    "opening_dec": opening,
                    "outflow_dec": outflows,
                    "intraday_min_dec": intraday_min,
                    "inflow_dec": inflows,
                    "closing_dec": closing,
                    "has_activity": bool(day_items),
                    "breaches_floor": intraday_min < cash_floor,
                    "touches_floor": intraday_min <= cash_floor,
                    "events": [
                        {
                            "direction": it.direction,
                            "category": it.category,
                            "label": it.label,
                            "amount": money_str(it.amount),
                            "is_pending_arrival": it.is_pending_arrival,
                            "event_id": it.event_id,
                        }
                        for it in day_items
                    ],
                }
            )
        cur += timedelta(days=1)

    if first_salary_day is None:
        pre_salary_min = min_balance
        pre_salary_same_day_min = min_balance

    daily_serialized: list[dict[str, Any]] = []
    if include_daily_rows:
        for row in daily_raw:
            daily_serialized.append(
                {
                    "date": row["date"],
                    "opening_balance": money_str(row["opening_dec"]),
                    "outflow_total": money_str(row["outflow_dec"]),
                    "intraday_min_balance": money_str(row["intraday_min_dec"]),
                    "inflow_total": money_str(row["inflow_dec"]),
                    "closing_balance": money_str(row["closing_dec"]),
                    "has_activity": row["has_activity"],
                    "is_min_day": row["date"] == min_date.isoformat(),
                    "breaches_floor": row["breaches_floor"],
                    "touches_floor": row["touches_floor"],
                    "events": row["events"],
                }
            )

    return {
        "min_balance": min_balance,
        "min_date": min_date.isoformat(),
        "pre_salary_min": pre_salary_min,
        "pre_salary_same_day_min": pre_salary_same_day_min,
        "end_balance": balance,
        "floor_buffer": min_balance - cash_floor,
        "breaches_floor": min_balance < cash_floor,
        "touches_floor": min_balance <= cash_floor,
        "floor_gap": max(ZERO, cash_floor - min_balance),
        "total_outflow": total_outflow,
        "total_inflow": total_inflow,
        "has_salary": first_salary_day is not None,
        "deferred_after_horizon_total": deferred_total,
        "deferred_after_horizon_inflows": deferred_after_horizon,
        "daily_raw": daily_raw,
        "daily": daily_serialized,
    }


def _shift_flows(
    flows: Sequence[FlowEntry],
    *,
    salary_delay_days: int = 0,
    redemption_delay_days: int = 0,
    drop_pending_arrivals: bool = False,
) -> list[FlowEntry]:
    result: list[FlowEntry] = []
    for entry in flows:
        if drop_pending_arrivals and entry.is_pending_arrival:
            continue
        new_day = entry.day
        if salary_delay_days and entry.direction == "inflow" and entry.category == "salary":
            new_day = entry.day + timedelta(days=salary_delay_days)
        elif redemption_delay_days and entry.direction == "inflow" and entry.is_pending_arrival:
            new_day = entry.day + timedelta(days=redemption_delay_days)
        result.append(
            FlowEntry(
                day=new_day,
                direction=entry.direction,
                amount=entry.amount,
                category=entry.category,
                label=entry.label,
                is_pending_arrival=entry.is_pending_arrival,
                fund_code=entry.fund_code,
                event_id=entry.event_id,
                original_day=entry.original_day or entry.day,
            )
        )
    return result


def simulate_five_scenarios(
    *,
    starting_cash: Decimal,
    cash_floor: Decimal,
    flows: Sequence[FlowEntry],
    start_day: date,
    end_day: date,
    salary_delay_days: int = 2,
    redemption_delay_days: int = 2,
    include_daily_rows: bool = True,
) -> dict[str, Any]:
    """Run all 5 scenarios with strict horizon truncation after shifting."""
    normal = _run_single_scenario(
        starting_cash=starting_cash,
        cash_floor=cash_floor,
        entries=_shift_flows(flows),
        start_day=start_day,
        end_day=end_day,
        include_daily_rows=include_daily_rows,
    )
    salary_delayed = _run_single_scenario(
        starting_cash=starting_cash,
        cash_floor=cash_floor,
        entries=_shift_flows(flows, salary_delay_days=salary_delay_days),
        start_day=start_day,
        end_day=end_day,
        include_daily_rows=include_daily_rows,
    )
    redemption_delayed = _run_single_scenario(
        starting_cash=starting_cash,
        cash_floor=cash_floor,
        entries=_shift_flows(flows, redemption_delay_days=redemption_delay_days),
        start_day=start_day,
        end_day=end_day,
        include_daily_rows=include_daily_rows,
    )
    without_pending = _run_single_scenario(
        starting_cash=starting_cash,
        cash_floor=cash_floor,
        entries=_shift_flows(flows, drop_pending_arrivals=True),
        start_day=start_day,
        end_day=end_day,
        include_daily_rows=include_daily_rows,
    )
    combined_stress = _run_single_scenario(
        starting_cash=starting_cash,
        cash_floor=cash_floor,
        entries=_shift_flows(flows, salary_delay_days=salary_delay_days, drop_pending_arrivals=True),
        start_day=start_day,
        end_day=end_day,
        include_daily_rows=include_daily_rows,
    )

    by_key = {
        "normal": normal,
        "salary_delayed": salary_delayed,
        "redemption_delayed": redemption_delayed,
        "without_pending": without_pending,
        "combined_stress": combined_stress,
    }
    hard_min_balance = min(sc["min_balance"] for sc in by_key.values())
    hard_allowable = max(ZERO, hard_min_balance - cash_floor)
    binding_scenarios = [
        key for key in SCENARIO_KEYS if by_key[key]["min_balance"] == hard_min_balance
    ]

    return {
        "normal": normal,
        "salary_delayed": salary_delayed,
        "redemption_delayed": redemption_delayed,
        "without_pending": without_pending,
        "combined_stress": combined_stress,
        # 兼容旧调用方键名
        "with_pending": normal,
        "delayed_salary": combined_stress,
        "salary_delay_days": salary_delay_days,
        "redemption_delay_days": redemption_delay_days,
        "hard_min_balance": hard_min_balance,
        "stress_safe_cash_allowable": hard_allowable,
        "binding_scenarios": binding_scenarios,
    }


def suffix_safe_allowable_on_day(
    sim: Mapping[str, Any],
    *,
    cash_floor: Decimal,
    candidate_day: date,
) -> dict[str, Any]:
    """Compute 5-scenario safe allowable amount if an outflow is deducted on candidate_day."""
    per_scenario_min: dict[str, Decimal] = {}
    prior_breach_scenarios: list[str] = []
    for key in SCENARIO_KEYS:
        rows = sim[key]["daily_raw"]
        suffix_vals = [r["intraday_min_dec"] for r in rows if r["date_obj"] >= candidate_day]
        if not suffix_vals:
            return {
                "safe_allowable": ZERO,
                "min_balance": ZERO,
                "prior_breach_scenarios": [],
                "in_horizon": False,
            }
        per_scenario_min[key] = min(suffix_vals)
        if any(r["intraday_min_dec"] < cash_floor for r in rows if r["date_obj"] < candidate_day):
            prior_breach_scenarios.append(key)

    hard_min = min(per_scenario_min.values())
    binding = [k for k in SCENARIO_KEYS if per_scenario_min[k] == hard_min]
    return {
        "safe_allowable": max(ZERO, hard_min - cash_floor),
        "min_balance": hard_min,
        "binding_scenarios": binding,
        "prior_breach_scenarios": prior_breach_scenarios,
        "in_horizon": True,
    }


# ---- 36 个月逐日跑道（固定扣款日、区分碰到/跌破、零追加缺口、period_remaining 仅扣一次） --------


def _simulate_runway_path(
    *,
    starting_cash: Decimal,
    cash_floor: Decimal,
    base_flows: Sequence[FlowEntry],
    extra_monthly_amount: Decimal,
    first_month_extra_amount: Decimal,
    first_month_day: date,
    start_day: date,
    runway_end: date,
    salary_delay_days: int,
) -> dict[str, Any]:
    """Run daily outflow-first projection over 36 months (combining salary delay & excluding pending)."""
    entries: list[FlowEntry] = list(
        _shift_flows(base_flows, salary_delay_days=salary_delay_days, drop_pending_arrivals=True)
    )
    if first_month_extra_amount > ZERO and start_day <= first_month_day <= runway_end:
        entries.append(
            FlowEntry(
                day=first_month_day,
                direction="outflow",
                amount=first_month_extra_amount,
                category="monthly_extra",
                label="首月额外追加",
            )
        )
    if extra_monthly_amount > ZERO:
        for offset in range(1, RUNWAY_MONTHS):
            y, m = add_months(start_day.year, start_day.month, offset)
            d = date(y, m, 1)
            if d > runway_end:
                break
            entries.append(
                FlowEntry(
                    day=d,
                    direction="outflow",
                    amount=extra_monthly_amount,
                    category="monthly_extra",
                    label=f"{y:04d}-{m:02d} 月度额外追加（固定每月 1 日）",
                )
            )

    by_day: dict[date, list[FlowEntry]] = {}
    for entry in entries:
        if start_day <= entry.day <= runway_end:
            by_day.setdefault(entry.day, []).append(entry)

    balance = starting_cash
    min_balance = starting_cash
    min_date = start_day
    first_touch: dict[str, Any] | None = None
    first_breach: dict[str, Any] | None = None

    cur = start_day
    while cur <= runway_end:
        day_items = by_day.get(cur, [])
        if day_items:
            outflows = sum((it.amount for it in day_items if it.direction == "outflow"), ZERO)
            inflows = sum((it.amount for it in day_items if it.direction == "inflow"), ZERO)
            intraday_min = balance - outflows
            if intraday_min < min_balance:
                min_balance = intraday_min
                min_date = cur
            month_idx = (cur.year - start_day.year) * 12 + (cur.month - start_day.month) + 1
            if first_touch is None and intraday_min <= cash_floor:
                first_touch = {
                    "month_index": month_idx,
                    "month": f"{cur.year:04d}-{cur.month:02d}",
                    "date": cur.isoformat(),
                    "min_balance": money_str(intraday_min),
                }
            if first_breach is None and intraday_min < cash_floor:
                first_breach = {
                    "month_index": month_idx,
                    "month": f"{cur.year:04d}-{cur.month:02d}",
                    "date": cur.isoformat(),
                    "min_balance": money_str(intraday_min),
                    "floor_gap": money_str(cash_floor - intraday_min),
                }
            balance = intraday_min + inflows
        else:
            month_idx = (cur.year - start_day.year) * 12 + (cur.month - start_day.month) + 1
            if first_touch is None and balance <= cash_floor:
                first_touch = {
                    "month_index": month_idx,
                    "month": f"{cur.year:04d}-{cur.month:02d}",
                    "date": cur.isoformat(),
                    "min_balance": money_str(balance),
                }
            if first_breach is None and balance < cash_floor:
                first_breach = {
                    "month_index": month_idx,
                    "month": f"{cur.year:04d}-{cur.month:02d}",
                    "date": cur.isoformat(),
                    "min_balance": money_str(balance),
                    "floor_gap": money_str(cash_floor - balance),
                }
        cur += timedelta(days=1)

    return {
        "min_balance": min_balance,
        "min_date": min_date.isoformat(),
        "end_balance": balance,
        "breaches_floor": first_breach is not None,
        "touches_floor": first_touch is not None,
        "floor_gap": max(ZERO, cash_floor - min_balance),
        "first_touch": first_touch,
        "first_breach": first_breach,
    }


def _find_max_sustainable_monthly_extra(
    *,
    starting_cash: Decimal,
    cash_floor: Decimal,
    base_flows: Sequence[FlowEntry],
    used_monthly_budget: Decimal,
    first_month_day: date,
    start_day: date,
    runway_end: date,
    salary_delay_days: int,
    baseline_breaches: bool,
) -> Decimal:
    """Binary search maximum monthly extra (0.01 precision) that never breaches floor over 36m."""
    if baseline_breaches:
        return ZERO

    def ok(monthly_amt: Decimal) -> bool:
        first_amt = max(ZERO, monthly_amt - used_monthly_budget)
        res = _simulate_runway_path(
            starting_cash=starting_cash,
            cash_floor=cash_floor,
            base_flows=base_flows,
            extra_monthly_amount=monthly_amt,
            first_month_extra_amount=first_amt,
            first_month_day=first_month_day,
            start_day=start_day,
            runway_end=runway_end,
            salary_delay_days=salary_delay_days,
        )
        return not res["breaches_floor"]

    lo_cents = 0
    # 上界估算：起始现金 + 36个月可能入账
    total_in = sum((f.amount for f in base_flows if f.direction == "inflow" and not f.is_pending_arrival), ZERO)
    hi_yuan = max(Decimal("1000.00"), (starting_cash + total_in) / Decimal(RUNWAY_MONTHS) + Decimal("1000.00"))
    hi_cents = int((hi_yuan * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    while ok(Decimal(hi_cents) / Decimal("100")) and hi_cents < 10_000_000_00:
        lo_cents = hi_cents
        hi_cents *= 2

    while lo_cents < hi_cents:
        mid = (lo_cents + hi_cents + 1) // 2
        if ok(Decimal(mid) / Decimal("100")):
            lo_cents = mid
        else:
            hi_cents = mid - 1
    return (Decimal(lo_cents) / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)


def compute_monthly_runway(
    *,
    starting_cash: Decimal,
    cash_floor: Decimal,
    cash_events: Sequence[Mapping[str, Any]],
    recurring_plans: Sequence[Mapping[str, Any]],
    channels_by_code: Mapping[str, Mapping[str, Any]],
    unincluded_channel_flows: Sequence[FlowEntry],
    monthly_extra_budget: Decimal | None,
    used_monthly_budget: Decimal,
    remaining_one_time_budget: Decimal | None,
    start_day: date,
    first_valid_trade_day: date | None,
    salary_delay_days: int,
    use_adjusted_recurring: bool = False,
) -> dict[str, Any]:
    """Project 36-month daily runway with explicit first-month & monthly-1st deduction dates."""
    end_y, end_m = add_months(start_day.year, start_day.month, RUNWAY_MONTHS - 1)
    runway_end = month_end(date(end_y, end_m, 1))
    assumptions: list[str] = []

    # 决定首月追加扣款日
    if first_valid_trade_day is not None and (
        first_valid_trade_day.year == start_day.year and first_valid_trade_day.month == start_day.month
    ):
        first_month_day = first_valid_trade_day
        first_month_rule = f"首月扣款日为首个有效交易日 {first_month_day.isoformat()}"
    else:
        # 首月无已核实交易日：采用显式标注的保守扣款假设（若当月仍有剩余工作日取首个工作日，否则取今日）
        cand = start_day
        month_last = month_end(start_day)
        while cand <= month_last and cand.weekday() >= 5:
            cand += timedelta(days=1)
        if cand > month_last:
            cand = start_day
        first_month_day = cand
        first_month_rule = (
            f"首月无已核实交易日，跑道按 {first_month_day.isoformat()} 保守假设扣减首月追加"
        )
        assumptions.append(first_month_rule)

    assumptions.append("第 2–36 个月固定在每月 1 日（发薪前最保守口径）扣减月度额外追加")
    assumptions.append(
        f"36 个月跑道按组合压力口径（工资顺延 {salary_delay_days} 自然日、待到账赎回不计入）逐日同日先扣复算"
    )

    # 展开 36 个月基线流水（不含额外追加）
    noop_ev = lambda **_kw: "noop"
    dummy_gaps: list[dict[str, Any]] = []
    ev_res = expand_cash_events(
        cash_events,
        start_day=start_day,
        end_day=runway_end,
        profile_updated_at=None,
        add_private_evidence=noop_ev,
        gaps=dummy_gaps,
        record_evidence=False,
    )
    rec_flows: list[FlowEntry] = []
    for plan in recurring_plans:
        if use_adjusted_recurring and str(plan.get("suggested_action") or "keep") == "pause":
            continue
        fcode = str(plan["fund_code"])
        closed_set = set((channels_by_code.get(fcode) or {}).get("closed_dates") or [])
        override = d_val(plan.get("suggested_amount")) if use_adjusted_recurring else None
        p_flows, _ = expand_recurring_flows(
            plan,
            start_day=start_day,
            end_day=runway_end,
            closed_dates=closed_set,
            amount_override=override,
            gaps=[],
            assumptions=assumptions,
        )
        rec_flows.extend(p_flows)

    base_flows = [*ev_res["flows"], *unincluded_channel_flows, *rec_flows]

    # 1) 零追加基线
    zero_baseline = _simulate_runway_path(
        starting_cash=starting_cash,
        cash_floor=cash_floor,
        base_flows=base_flows,
        extra_monthly_amount=ZERO,
        first_month_extra_amount=ZERO,
        first_month_day=first_month_day,
        start_day=start_day,
        runway_end=runway_end,
        salary_delay_days=salary_delay_days,
    )

    # 2) 按配置 monthly_extra_budget 跑道（当前起点）
    configured_extra = monthly_extra_budget if monthly_extra_budget is not None else ZERO
    first_month_extra = max(ZERO, configured_extra - used_monthly_budget) if monthly_extra_budget is not None else ZERO
    configured_path = _simulate_runway_path(
        starting_cash=starting_cash,
        cash_floor=cash_floor,
        base_flows=base_flows,
        extra_monthly_amount=configured_extra,
        first_month_extra_amount=first_month_extra,
        first_month_day=first_month_day,
        start_day=start_day,
        runway_end=runway_end,
        salary_delay_days=salary_delay_days,
    )

    # 3) 若同时先用完剩余一次性预算后再按月追加
    after_one_time_path: dict[str, Any] | None = None
    if remaining_one_time_budget is not None and remaining_one_time_budget > ZERO:
        one_time_flows = [
            *base_flows,
            FlowEntry(
                day=first_month_day,
                direction="outflow",
                amount=remaining_one_time_budget,
                category="one_time_full",
                label="用满剩余一次性预算",
            ),
        ]
        after_one_time_path = _simulate_runway_path(
            starting_cash=starting_cash,
            cash_floor=cash_floor,
            base_flows=one_time_flows,
            extra_monthly_amount=configured_extra,
            first_month_extra_amount=first_month_extra,
            first_month_day=first_month_day,
            start_day=start_day,
            runway_end=runway_end,
            salary_delay_days=salary_delay_days,
        )

    # 4) 36 个月内不跌破保留线的参考月度追加上限
    sustainable_max = _find_max_sustainable_monthly_extra(
        starting_cash=starting_cash,
        cash_floor=cash_floor,
        base_flows=base_flows,
        used_monthly_budget=used_monthly_budget,
        first_month_day=first_month_day,
        start_day=start_day,
        runway_end=runway_end,
        salary_delay_days=salary_delay_days,
        baseline_breaches=zero_baseline["breaches_floor"],
    )

    def _status_text(path: Mapping[str, Any], *, is_zero_baseline: bool = False) -> str:
        if path["breaches_floor"]:
            fb = path["first_breach"]
            if is_zero_baseline:
                return f"零追加仍有缺口：第 {fb['month_index']} 个月（{fb['date']}）首次跌破保留线（当次缺口 {format_yuan(d_val(fb['floor_gap']))}）"
            return f"第 {fb['month_index']} 个月（{fb['date']}）首次跌破保留线（当次缺口 {format_yuan(d_val(fb['floor_gap']))}）"
        if path["touches_floor"]:
            ft = path["first_touch"]
            return f"第 {ft['month_index']} 个月（{ft['date']}）碰到保留线，{RUNWAY_MONTHS} 个月内未跌破"
        return f"{RUNWAY_MONTHS} 个月内未触及保留线"

    def _serialize_path(path: Mapping[str, Any], *, is_zero_baseline: bool = False) -> dict[str, Any]:
        return {
            "min_balance": money_str(path["min_balance"]),
            "min_date": path["min_date"],
            "end_balance": money_str(path["end_balance"]),
            "touches_floor": path["touches_floor"],
            "breaches_floor": path["breaches_floor"],
            "floor_gap": money_str(path["floor_gap"]),
            "first_touch": path["first_touch"],
            "first_breach": path["first_breach"],
            "status_text": _status_text(path, is_zero_baseline=is_zero_baseline),
        }

    # 典型单月估算（取区间内非 period_remaining 周期性定投的 36 个月平均月支出）
    non_period_rec_total = sum(
        (f.amount for f in rec_flows if "本期其余定投" not in f.label),
        ZERO,
    )
    avg_monthly_recurring = (non_period_rec_total / Decimal(RUNWAY_MONTHS)).quantize(CENT, rounding=ROUND_HALF_UP)

    return {
        "horizon_months": RUNWAY_MONTHS,
        "start_date": start_day.isoformat(),
        "end_date": runway_end.isoformat(),
        "first_month_deduction_date": first_month_day.isoformat(),
        "first_month_rule": first_month_rule,
        "subsequent_monthly_deduction_day": 1,
        "configured_monthly_extra": money_str(monthly_extra_budget),
        "monthly_salary_configured": money_str(ev_res["monthly_salary_total"]),
        "monthly_living_configured": money_str(ev_res["monthly_living_total"]),
        "estimated_avg_monthly_recurring": money_str(avg_monthly_recurring),
        "baseline_zero_extra": _serialize_path(zero_baseline, is_zero_baseline=True),
        "with_configured_extra": (
            _serialize_path(configured_path) if monthly_extra_budget is not None else None
        ),
        "after_one_time_and_monthly_extra": (
            _serialize_path(after_one_time_path) if after_one_time_path is not None else None
        ),
        "max_sustainable_monthly_extra_36m": money_str(sustainable_max),
        "max_sustainable_note": (
            f"零追加仍有缺口（{RUNWAY_MONTHS} 个月内最大缺口 {format_yuan(zero_baseline['floor_gap'])}），{RUNWAY_MONTHS} 个月内可持续月度追加为 0.00 元"
            if zero_baseline["breaches_floor"]
            else f"{RUNWAY_MONTHS} 个月内不跌破保留线的参考月度追加上限为 {format_yuan(sustainable_max)}"
        ),
        "assumptions": assumptions,
    }


# ---- 汇总完整资金底账（无买入候选也可直接输出） --------------------------------


def serialize_scenario_result(key: str, raw: Mapping[str, Any], *, delay_days: int | None = None) -> dict[str, Any]:
    label = SCENARIO_LABELS[key]
    if key == "salary_delayed" and delay_days is not None:
        label = f"仅工资晚到 {delay_days} 天"
    elif key == "redemption_delayed" and delay_days is not None:
        label = f"仅赎回款晚到 {delay_days} 天"
    elif key == "combined_stress" and delay_days is not None:
        label = f"组合压力（工资晚到 {delay_days} 天 + 赎回未到）"
    return {
        "key": key,
        "label": label,
        "min_balance": money_str(raw["min_balance"]),
        "min_date": raw["min_date"],
        "end_balance": money_str(raw["end_balance"]),
        "floor_buffer": money_str(raw["floor_buffer"]),
        "touches_floor": raw["touches_floor"],
        "breaches_floor": raw["breaches_floor"],
        "floor_gap": money_str(raw["floor_gap"]),
        "total_outflow": money_str(raw["total_outflow"]),
        "total_inflow": money_str(raw["total_inflow"]),
        "deferred_after_horizon_total": money_str(raw["deferred_after_horizon_total"]),
        "deferred_after_horizon_inflows": raw["deferred_after_horizon_inflows"],
        "daily": raw["daily"],
    }


def build_cash_ledger(
    *,
    profile: Mapping[str, Any],
    base_sim: Mapping[str, Any] | None,
    cash_ready: bool,
    starting_cash: Decimal | None,
    cash_floor: Decimal | None,
    remaining_one_time: Decimal | None,
    remaining_monthly: Decimal | None,
    used_monthly: Decimal,
    monthly_extra_budget: Decimal | None,
    start_day: date,
    end_day: date,
    local_now: datetime,
    salary_delay_days: int,
    redemption_delay_days: int,
    has_overdue_unreconciled: bool,
    cash_events: Sequence[Mapping[str, Any]],
    recurring_plans: Sequence[Mapping[str, Any]],
    channels_by_code: Mapping[str, Mapping[str, Any]],
    unincluded_channel_flows: Sequence[FlowEntry],
    assumptions: list[str],
    gaps: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build standalone Stage-13 cash ledger payload usable even with zero action_intents."""
    verified_raw = profile.get("cash_verified_at")
    verified_date = parse_verified_date(verified_raw)
    verification_warnings: list[str] = list(profile.get("reconciliation_gaps") or [])

    if not cash_ready:
        capacity_status = "incomplete"
    else:
        if verified_date is None:
            msg = "缺少可识别的起点现金核对日期（cash_verified_at），以下可投额度仅为参考，请先核对最新可用现金。"
            verification_warnings.append(msg)
            gaps.append(
                {
                    "code": "cash_verified_at_missing",
                    "fund_code": None,
                    "severity": "warning",
                    "label": msg,
                }
            )
        elif verified_date != start_day:
            relation = "早于" if verified_date < start_day else "晚于"
            msg = (
                f"现金核对日（{verified_date}）{relation}报告日（{start_day}），"
                "请按当天实际余额和流水重新核对，额度仅供参考。"
            )
            verification_warnings.append(msg)
            gaps.append(
                {
                    "code": "cash_verified_stale",
                    "fund_code": None,
                    "severity": "warning",
                    "label": msg,
                }
            )
        if has_overdue_unreconciled:
            verification_warnings.append(
                "存在早于报告日且未核对的旧流水（支出已保守按今日待扣，收入列为在途），请先逐笔核对。"
            )
        capacity_status = "needs_verification" if verification_warnings else "ready"

    first_trade_info = resolve_first_valid_trade_day(local_now)
    first_trade_day: date | None = first_trade_info["effective_trade_date"]
    confirm_ref = estimate_confirm_date(first_trade_day, is_qdii=False)
    qdii_confirm_ref = estimate_confirm_date(first_trade_day, is_qdii=True)

    if not cash_ready or base_sim is None:
        return {
            "ready": False,
            "capacity_status": "incomplete",
            "verification_warnings": ["尚未填写可用现金起点或保留底线，无法完成资金底账测算。"],
            "horizon_start": start_day.isoformat(),
            "horizon_end": end_day.isoformat(),
            "salary_delay_days": salary_delay_days,
            "redemption_delay_days": redemption_delay_days,
            "shared_cash_pool": None,
            "max_investable_now": None,
            "monthly_additional_capacity": None,
            "earliest_action": {
                "scope": "cash_reference_only",
                "label": "最早有安全余量的交易日参考",
                "status": "incomplete",
                "payment_deduction_date": None,
                "effective_trade_date": first_trade_day.isoformat() if first_trade_day else None,
                "submit_deadline": f"{first_trade_day.isoformat()} 15:00（北京时间）" if first_trade_day else None,
                "estimated_confirm_date": confirm_ref["date"],
                "estimated_confirm_note": confirm_ref["note"],
                "qdii_confirm_date": qdii_confirm_ref["date"],
                "estimated_arrival_date": None,
                "reference_safe_amount": None,
                "calendar_status": first_trade_info["calendar_status"],
                "prior_breach_warning": None,
                "reason": "请先补齐可用现金起点与保留底线。",
            },
            "scenarios": {},
            "monthly_runway": None,
            "assumptions": list(dict.fromkeys(assumptions)),
        }

    assert starting_cash is not None and cash_floor is not None
    hard_allowable: Decimal = base_sim["stress_safe_cash_allowable"]
    binding_names = [SCENARIO_LABELS[k] for k in base_sim["binding_scenarios"]]

    # 1) 当前最多可投（择一一次性投入）
    one_time_constraints: list[tuple[str, Decimal]] = [
        (f"五情景压力底线（{'、'.join(binding_names)}）", hard_allowable),
    ]
    if remaining_one_time is not None:
        one_time_constraints.append(("一次性未用预算上限", remaining_one_time))
    max_investable_now = min(val for _, val in one_time_constraints)
    one_time_limiting = [name for name, val in one_time_constraints if val == max_investable_now]

    # 2) 本月还能追加（择一月度追加）
    monthly_constraints: list[tuple[str, Decimal]] = [
        (f"五情景压力底线（{'、'.join(binding_names)}）", hard_allowable),
    ]
    if remaining_monthly is not None:
        monthly_constraints.append(("本月未用额外追加上限", remaining_monthly))
    monthly_additional = min(val for _, val in monthly_constraints)
    monthly_limiting = [name for name, val in monthly_constraints if val == monthly_additional]

    # 3) 共用现金余量联动
    monthly_after_one_time = max(ZERO, hard_allowable - max_investable_now)
    if remaining_monthly is not None:
        monthly_after_one_time = min(monthly_after_one_time, remaining_monthly)
    one_time_after_monthly = max(ZERO, hard_allowable - monthly_additional)
    if remaining_one_time is not None:
        one_time_after_monthly = min(one_time_after_monthly, remaining_one_time)

    if remaining_one_time is not None and remaining_monthly is not None:
        combined_total_cap = min(hard_allowable, remaining_one_time + remaining_monthly)
    else:
        combined_total_cap = hard_allowable

    # 4) 最早有安全余量的交易日参考（无候选时）
    earliest_action: dict[str, Any]
    if first_trade_day is None:
        earliest_action = {
            "scope": "cash_reference_only",
            "label": "最早有安全余量的交易日参考",
            "status": "calendar_unverified",
            "payment_deduction_date": None,
            "effective_trade_date": None,
            "submit_deadline": None,
            "estimated_confirm_date": None,
            "estimated_confirm_note": "正式休市日历未覆盖，确认日待核对",
            "qdii_confirm_date": None,
            "estimated_arrival_date": None,
            "reference_safe_amount": money_str(hard_allowable),
            "calendar_status": "calendar_unverified",
            "prior_breach_warning": None,
            "reason": first_trade_info["reason"],
        }
    elif max_investable_now > ZERO and first_trade_day <= end_day:
        earliest_action = {
            "scope": "cash_reference_only",
            "label": "最早有安全余量的交易日参考",
            "status": "needs_verification" if capacity_status == "needs_verification" else "ready",
            "payment_deduction_date": first_trade_day.isoformat(),
            "effective_trade_date": first_trade_day.isoformat(),
            "submit_deadline": f"{first_trade_day.isoformat()} 15:00（北京时间）",
            "estimated_confirm_date": confirm_ref["date"],
            "estimated_confirm_note": confirm_ref["note"],
            "qdii_confirm_date": qdii_confirm_ref["date"],
            "estimated_arrival_date": None,
            "reference_safe_amount": money_str(max_investable_now),
            "calendar_status": confirm_ref["status"] if confirm_ref["status"] == "calendar_unverified" else "verified",
            "prior_breach_warning": None,
            "reason": (
                f"{first_trade_info['reason']}；按五情景压力校验当前可动参考上限 {format_yuan(max_investable_now)}"
                + ("（起点现金待核对）" if capacity_status == "needs_verification" else "")
                + "；具体基金仍须核对支付宝开放状态、起购额与日限额。"
            ),
        }
    else:
        # 今日/首日安全余量为 0（或超区间），向后逐日扫描未来候选交易日
        found_day: date | None = None
        found_info: dict[str, Any] | None = None
        hit_uncovered = False
        cur = first_trade_day
        while cur <= end_day:
            t_status = safe_is_trading_day(CALENDAR_CN_STOCK, cur)
            if t_status is None:
                hit_uncovered = True
                break
            if t_status:
                cand_res = suffix_safe_allowable_on_day(base_sim, cash_floor=cash_floor, candidate_day=cur)
                if cand_res["in_horizon"] and cand_res["safe_allowable"] > ZERO:
                    found_day = cur
                    found_info = cand_res
                    break
            cur += timedelta(days=1)

        if found_day is not None and found_info is not None:
            f_confirm = estimate_confirm_date(found_day, is_qdii=False)
            f_qdii = estimate_confirm_date(found_day, is_qdii=True)
            prior_warn = None
            if found_info["prior_breach_scenarios"]:
                p_names = "、".join(SCENARIO_LABELS[k] for k in found_info["prior_breach_scenarios"])
                prior_warn = (
                    f"{found_day.isoformat()} 之前在「{p_names}」情景下已存在底线缺口，"
                    "请先核对前期收支或确认入账，再决定是否动用该日余量。"
                )
            future_amt = found_info["safe_allowable"]
            if remaining_one_time is not None:
                future_amt = min(future_amt, remaining_one_time)
            earliest_action = {
                "scope": "cash_reference_only",
                "label": "最早有安全余量的交易日参考",
                "status": "future_cash_window",
                "payment_deduction_date": found_day.isoformat(),
                "effective_trade_date": found_day.isoformat(),
                "submit_deadline": f"{found_day.isoformat()} 15:00（北京时间）",
                "estimated_confirm_date": f_confirm["date"],
                "estimated_confirm_note": f_confirm["note"],
                "qdii_confirm_date": f_qdii["date"],
                "estimated_arrival_date": None,
                "reference_safe_amount": money_str(future_amt),
                "calendar_status": f_confirm["status"] if f_confirm["status"] == "calendar_unverified" else "verified",
                "prior_breach_warning": prior_warn,
                "reason": (
                    f"今日五情景压力上限为 0.00 元；按拟扣款日至期末（{end_day.isoformat()}）复算，"
                    f"最早于 {found_day.isoformat()}（15:00 前）出现安全现金余量 {format_yuan(future_amt)}，"
                    "届时仍须核对渠道开放状态与当日额度。"
                ),
            }
        elif hit_uncovered:
            earliest_action = {
                "scope": "cash_reference_only",
                "label": "最早有安全余量的交易日参考",
                "status": "calendar_unverified",
                "payment_deduction_date": None,
                "effective_trade_date": None,
                "submit_deadline": None,
                "estimated_confirm_date": None,
                "estimated_confirm_note": "正式休市日历未覆盖，待核对",
                "qdii_confirm_date": None,
                "estimated_arrival_date": None,
                "reference_safe_amount": "0.00",
                "calendar_status": "calendar_unverified",
                "prior_breach_warning": None,
                "reason": "已覆盖日历年份内无满足保留线的安全现金窗口，后续年份休市日历未取得，待核对。",
            }
        else:
            earliest_action = {
                "scope": "cash_reference_only",
                "label": "最早有安全余量的交易日参考",
                "status": "no_safe_window",
                "payment_deduction_date": None,
                "effective_trade_date": None,
                "submit_deadline": None,
                "estimated_confirm_date": None,
                "estimated_confirm_note": "测算期内无可投窗口",
                "qdii_confirm_date": None,
                "estimated_arrival_date": None,
                "reference_safe_amount": "0.00",
                "calendar_status": "verified",
                "prior_breach_warning": None,
                "reason": f"测算区间（{start_day.isoformat()} 至 {end_day.isoformat()}）内五情景下均无超出保留线的安全余量，建议暂不动。",
            }

    # 5) 36 个月月度跑道
    monthly_runway = compute_monthly_runway(
        starting_cash=starting_cash,
        cash_floor=cash_floor,
        cash_events=cash_events,
        recurring_plans=recurring_plans,
        channels_by_code=channels_by_code,
        unincluded_channel_flows=unincluded_channel_flows,
        monthly_extra_budget=monthly_extra_budget,
        used_monthly_budget=used_monthly,
        remaining_one_time_budget=remaining_one_time,
        start_day=start_day,
        first_valid_trade_day=first_trade_day,
        salary_delay_days=salary_delay_days,
        use_adjusted_recurring=False,
    )

    scenarios_serialized = {
        "normal": serialize_scenario_result("normal", base_sim["normal"]),
        "salary_delayed": serialize_scenario_result(
            "salary_delayed", base_sim["salary_delayed"], delay_days=salary_delay_days
        ),
        "redemption_delayed": serialize_scenario_result(
            "redemption_delayed", base_sim["redemption_delayed"], delay_days=redemption_delay_days
        ),
        "without_pending": serialize_scenario_result("without_pending", base_sim["without_pending"]),
        "combined_stress": serialize_scenario_result(
            "combined_stress", base_sim["combined_stress"], delay_days=salary_delay_days
        ),
    }

    return {
        "ready": True,
        "capacity_status": capacity_status,
        "verification_warnings": verification_warnings,
        "horizon_start": start_day.isoformat(),
        "horizon_end": end_day.isoformat(),
        "salary_delay_days": salary_delay_days,
        "redemption_delay_days": redemption_delay_days,
        "shared_cash_pool": {
            "stress_safe_cash_allowable": money_str(hard_allowable),
            "binding_scenarios": base_sim["binding_scenarios"],
            "binding_scenario_labels": binding_names,
            "combined_total_cap": money_str(combined_total_cap),
            "monthly_remaining_after_max_one_time": money_str(monthly_after_one_time),
            "one_time_remaining_after_max_monthly": money_str(one_time_after_monthly),
            "note": "「当前最多可投」与「本月还能追加」共用同一份五情景压力现金余量，不可直接相加。",
            "breakdown": {
                "normal_allowable": money_str(max(ZERO, base_sim["normal"]["min_balance"] - cash_floor)),
                "salary_delayed_allowable": money_str(max(ZERO, base_sim["salary_delayed"]["min_balance"] - cash_floor)),
                "redemption_delayed_allowable": money_str(max(ZERO, base_sim["redemption_delayed"]["min_balance"] - cash_floor)),
                "without_pending_allowable": money_str(max(ZERO, base_sim["without_pending"]["min_balance"] - cash_floor)),
                "combined_stress_allowable": money_str(max(ZERO, base_sim["combined_stress"]["min_balance"] - cash_floor)),
                "pre_salary_allowable": money_str(max(ZERO, base_sim["without_pending"]["pre_salary_min"] - cash_floor)),
                "pre_salary_same_day_allowable": money_str(max(ZERO, base_sim["without_pending"]["pre_salary_same_day_min"] - cash_floor)),
                "remaining_one_time_budget": money_str(remaining_one_time),
                "remaining_monthly_budget": money_str(remaining_monthly),
            },
        },
        "max_investable_now": {
            "amount": money_str(max_investable_now),
            "status": capacity_status,
            "limiting_factors": one_time_limiting,
        },
        "monthly_additional_capacity": {
            "amount": money_str(monthly_additional),
            "status": capacity_status,
            "limiting_factors": monthly_limiting,
            "remaining_monthly_budget": money_str(remaining_monthly),
        },
        "earliest_action": earliest_action,
        "scenarios": scenarios_serialized,
        "monthly_runway": monthly_runway,
        "assumptions": list(dict.fromkeys(assumptions)),
    }


def resolve_buy_action_timing(
    *,
    first_info: Mapping[str, Any],
    end_day: date,
    open_for_subscription: bool,
    closed_dates: set[str],
    is_qdii: bool,
    cash_ready: bool,
    cash_floor: Decimal | None,
    cash_sim: Mapping[str, Any] | None,
    today_executable: bool,
    channel_remaining: Decimal | None,
    daily_limit: Decimal | None,
    min_purchase: Decimal | None,
    budget_cap: Decimal | None,
    planned_amount: Decimal,
) -> dict[str, Any]:
    """Resolve concrete 4-date timing & future earliest_review_date for a buy intent."""
    if not open_for_subscription:
        return {
            "timing_status": "suspended_recovery_unknown",
            "payment_deduction_date": None,
            "effective_trade_date": None,
            "submit_deadline": None,
            "estimated_confirm_date": None,
            "estimated_confirm_note": "当前暂停申购，恢复日未知，待核对支付宝页面",
            "estimated_arrival_date": None,
            "earliest_review_date": None,
            "future_cash_allowable": None,
            "channel_amount_pending_review": True,
            "note": "该基金当前暂停申购，渠道档案未提供恢复日期，恢复日待核对。",
        }

    first_day: date | None = first_info["effective_trade_date"]
    confirm_info = estimate_confirm_date(first_day, is_qdii=is_qdii)

    if today_executable and first_day is not None and first_info["is_today"] and first_day <= end_day:
        return {
            "timing_status": "calendar_unverified" if confirm_info["status"] == "calendar_unverified" else "ready",
            "payment_deduction_date": first_day.isoformat(),
            "effective_trade_date": first_day.isoformat(),
            "submit_deadline": f"{first_day.isoformat()} 15:00（北京时间）",
            "estimated_confirm_date": confirm_info["date"],
            "estimated_confirm_note": confirm_info["note"],
            "estimated_arrival_date": None,
            "earliest_review_date": None,
            "future_cash_allowable": None,
            "channel_amount_pending_review": False,
            "note": first_info["reason"],
        }

    if first_day is None:
        return {
            "timing_status": "calendar_unverified",
            "payment_deduction_date": None,
            "effective_trade_date": None,
            "submit_deadline": None,
            "estimated_confirm_date": None,
            "estimated_confirm_note": "跨入未覆盖日历年份，待核对",
            "estimated_arrival_date": None,
            "earliest_review_date": None,
            "future_cash_allowable": None,
            "channel_amount_pending_review": True,
            "note": first_info["reason"],
        }

    # 今日/首日被阻断（现金不足、或今日渠道剩余低于起购额、或今日闭市）：寻找未来最早复核日
    today_channel_blocked = (
        first_info["is_today"]
        and (
            (channel_remaining is not None and channel_remaining <= ZERO)
            or (
                channel_remaining is not None
                and min_purchase is not None
                and channel_remaining < min_purchase
            )
        )
    )
    scan_start = (first_day + timedelta(days=1)) if today_channel_blocked else first_day

    if cash_ready and cash_sim is not None and cash_floor is not None:
        cur = scan_start
        hit_uncovered = False
        while cur <= end_day:
            t_status = safe_is_trading_day(CALENDAR_CN_STOCK, cur)
            if t_status is None:
                hit_uncovered = True
                break
            if t_status and cur.isoformat() not in closed_dates:
                cand_res = suffix_safe_allowable_on_day(
                    cash_sim, cash_floor=cash_floor, candidate_day=cur
                )
                future_cash = cand_res["safe_allowable"]
                if budget_cap is not None:
                    future_cash = min(future_cash, budget_cap)
                meets_min = min_purchase is None or min(future_cash, planned_amount) >= min_purchase
                limit_allows = (
                    daily_limit is None or min_purchase is None or daily_limit >= min_purchase
                )
                if future_cash > ZERO and meets_min and limit_allows:
                    f_confirm = estimate_confirm_date(cur, is_qdii=is_qdii)
                    prior_warn = ""
                    if cand_res["prior_breach_scenarios"]:
                        p_names = "、".join(SCENARIO_LABELS[k] for k in cand_res["prior_breach_scenarios"])
                        prior_warn = f"（注意：{cur.isoformat()} 之前在「{p_names}」情景存在底线缺口，请先核对前期资金）"
                    return {
                        "timing_status": "future_review_channel_pending",
                        "payment_deduction_date": cur.isoformat(),
                        "effective_trade_date": cur.isoformat(),
                        "submit_deadline": f"{cur.isoformat()} 15:00（北京时间）",
                        "estimated_confirm_date": f_confirm["date"],
                        "estimated_confirm_note": f_confirm["note"],
                        "estimated_arrival_date": None,
                        "earliest_review_date": cur.isoformat(),
                        "future_cash_allowable": money_str(future_cash),
                        "channel_amount_pending_review": True,
                        "note": (
                            f"今日暂不下单；最早复核日为 {cur.isoformat()}（15:00 前），"
                            f"按该日扣款至期末五情景复算有安全现金余量 {format_yuan(future_cash)}，"
                            f"具体买入金额待当日核实支付宝渠道剩余额度后再定。{prior_warn}"
                        ),
                    }
            cur += timedelta(days=1)

        if hit_uncovered:
            return {
                "timing_status": "calendar_unverified",
                "payment_deduction_date": None,
                "effective_trade_date": None,
                "submit_deadline": None,
                "estimated_confirm_date": None,
                "estimated_confirm_note": "跨入未覆盖日历年份，待核对",
                "estimated_arrival_date": None,
                "earliest_review_date": None,
                "future_cash_allowable": None,
                "channel_amount_pending_review": True,
                "note": "已覆盖日历年份内无可执行窗口，后续年份休市日历未取得，待核对。",
            }

    return {
        "timing_status": "blocked_no_window",
        "payment_deduction_date": None,
        "effective_trade_date": None,
        "submit_deadline": None,
        "estimated_confirm_date": None,
        "estimated_confirm_note": None,
        "estimated_arrival_date": None,
        "earliest_review_date": None,
        "future_cash_allowable": "0.00" if cash_ready else None,
        "channel_amount_pending_review": True,
        "note": (
            "下一开放交易日超出测算期，请延长测算区间后复核。"
            if first_day > end_day
            else "测算区间内暂未找到同时满足保留线与最小起购额的开放交易日。"
        ),
    }
