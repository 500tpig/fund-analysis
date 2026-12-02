"""Deterministic cash-flow, sizing-cap, sell-check, and scenario comparison engine.

All monetary math uses Decimal rounded to 0.01 (ROUND_HALF_UP). Private account
facts (holdings, cash, events, recurring plans, Alipay channel checks) are
evaluated strictly inside this private backend module.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping, Sequence

from ..simulation.rules import SHANGHAI
from ..trading_calendar import CALENDAR_CN_STOCK, SUPPORTED_CALENDAR_YEARS, is_trading_day

ZERO = Decimal("0")
CENT = Decimal("0.01")


def _d(value: Any) -> Decimal | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        val = value if isinstance(value, Decimal) else Decimal(str(value))
    except Exception:
        return None
    return val if val.is_finite() else None


def _money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(CENT, rounding=ROUND_HALF_UP), ".2f")


def _pct(part: Decimal, total: Decimal) -> str | None:
    if total <= ZERO:
        return None
    return format((part * Decimal("100") / total).quantize(CENT, rounding=ROUND_HALF_UP), ".2f")


def _month_end(day: date) -> date:
    last = calendar.monthrange(day.year, day.month)[1]
    return date(day.year, day.month, last)


def _format_yuan(value: Decimal | None) -> str:
    if value is None:
        return "未知"
    return f"{value.quantize(CENT, rounding=ROUND_HALF_UP):,.2f} 元"


@dataclass(frozen=True)
class FlowEntry:
    day: date
    direction: str  # inflow | outflow
    amount: Decimal
    category: str
    label: str
    is_pending_arrival: bool = False
    fund_code: str | None = None


def _expand_recurring_flows(
    plan: Mapping[str, Any],
    *,
    start_day: date,
    end_day: date,
    closed_dates: set[str],
    amount_override: Decimal | None,
    gaps: list[dict[str, Any]],
) -> tuple[list[FlowEntry], Decimal]:
    """Expand one recurring plan into dated outflow entries.

    Returns (flows, today_deducted_from_starting_adjustment_total).
    """
    status = str(plan.get("status") or "active")
    if status == "paused":
        return [], ZERO
    base_amount = amount_override if amount_override is not None else (_d(plan.get("amount")) or ZERO)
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
    occupied_today = _d(plan.get("today_occupied_amount")) or ZERO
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
            )
        ], ZERO

    days: list[date] = []
    cur = window_start
    calendar_unknown_hit = False
    target_weekday = int(plan.get("weekday") or plan_start.isoweekday())
    target_dom = int(plan.get("day_of_month") or plan_start.day)

    while cur <= window_end:
        cur_iso = cur.isoformat()
        if cur_iso in closed_dates:
            cur += timedelta(days=1)
            continue
        if freq == "daily_calendar":
            days.append(cur)
        elif freq == "daily_trading":
            if cur.year not in SUPPORTED_CALENDAR_YEARS:
                calendar_unknown_hit = True
            elif is_trading_day(cal_name, cur):
                days.append(cur)
        elif freq in {"weekly", "biweekly"}:
            weeks_diff = (cur - plan_start).days // 7
            step_ok = True if freq == "weekly" else (weeks_diff % 2 == 0)
            if cur.isoweekday() == target_weekday and step_ok:
                if cur.year not in SUPPORTED_CALENDAR_YEARS:
                    calendar_unknown_hit = True
                elif is_trading_day(cal_name, cur):
                    days.append(cur)
        elif freq == "monthly":
            last_day = calendar.monthrange(cur.year, cur.month)[1]
            if cur.day == min(target_dom, last_day):
                if cur.year not in SUPPORTED_CALENDAR_YEARS:
                    calendar_unknown_hit = True
                elif is_trading_day(cal_name, cur):
                    days.append(cur)
        cur += timedelta(days=1)

    if calendar_unknown_hit:
        gaps.append(
            {
                "code": "calendar_unknown",
                "fund_code": fund_code,
                "severity": "warning",
                "label": f"{fund_code} 定投排期跨入未覆盖日历年份，该部分日期未计入扣款。",
            }
        )

    flows: list[FlowEntry] = []
    skipped_today = ZERO
    for d in days:
        amt = base_amount
        if d == start_day and occupied_today > ZERO and today_included:
            # 今日已占且已反映在起点余额的金额不重复扣除
            skipped = min(amt, occupied_today)
            amt = max(ZERO, amt - skipped)
            skipped_today += skipped
            if amt <= ZERO:
                continue
        flows.append(
            FlowEntry(
                day=d,
                direction="outflow",
                amount=amt,
                category="recurring",
                label=f"{fund_code} {fund_name} 定投",
                fund_code=fund_code,
            )
        )
    return flows, skipped_today


def _simulate_cash(
    *,
    starting_cash: Decimal,
    cash_floor: Decimal,
    flows: Sequence[FlowEntry],
    start_day: date,
    salary_delay_days: int = 2,
) -> dict[str, Any]:
    """Run conservative same-day outflow-first cash-flow simulation."""

    def _run(entries: Sequence[FlowEntry], *, include_pending_arrivals: bool) -> dict[str, Any]:
        by_day: dict[date, list[FlowEntry]] = {}
        for entry in entries:
            if not include_pending_arrivals and entry.is_pending_arrival:
                continue
            by_day.setdefault(entry.day, []).append(entry)

        balance = starting_cash
        min_balance = starting_cash
        min_date = start_day
        salary_dates = sorted(
            entry.day for entry in entries
            if entry.direction == "inflow" and entry.category == "salary"
            and (include_pending_arrivals or not entry.is_pending_arrival)
        )
        first_salary_day = salary_dates[0] if salary_dates else None
        pre_salary_min = starting_cash
        pre_salary_same_day_min = starting_cash
        total_outflow = ZERO
        total_inflow = ZERO

        for day in sorted(by_day):
            day_items = by_day[day]
            outflows = sum((it.amount for it in day_items if it.direction == "outflow"), ZERO)
            inflows = sum((it.amount for it in day_items if it.direction == "inflow"), ZERO)
            total_outflow += outflows
            total_inflow += inflows

            # 同日先扣支出检查保留线
            balance -= outflows
            if balance < min_balance:
                min_balance = balance
                min_date = day
            if first_salary_day is not None:
                if day < first_salary_day and balance < pre_salary_min:
                    pre_salary_min = balance
                if day <= first_salary_day and balance < pre_salary_same_day_min:
                    pre_salary_same_day_min = balance

            balance += inflows
            if first_salary_day is not None and day < first_salary_day and balance < pre_salary_min:
                pre_salary_min = balance

        if first_salary_day is None:
            pre_salary_min = min_balance
            pre_salary_same_day_min = min_balance

        return {
            "min_balance": min_balance,
            "min_date": min_date.isoformat(),
            "pre_salary_min": pre_salary_min,
            "pre_salary_same_day_min": pre_salary_same_day_min,
            "end_balance": balance,
            "floor_buffer": min_balance - cash_floor,
            "breaches_floor": min_balance < cash_floor,
            "total_outflow": total_outflow,
            "total_inflow": total_inflow,
            "has_salary": first_salary_day is not None,
        }

    with_pending = _run(flows, include_pending_arrivals=True)
    without_pending = _run(flows, include_pending_arrivals=False)

    # 工资延迟情景（将 salary 流入顺延 salary_delay_days 天，且同样检查不含待到账赎回）
    delayed_flows = [
        FlowEntry(
            day=entry.day + timedelta(days=salary_delay_days) if entry.category == "salary" else entry.day,
            direction=entry.direction,
            amount=entry.amount,
            category=entry.category,
            label=entry.label,
            is_pending_arrival=entry.is_pending_arrival,
            fund_code=entry.fund_code,
        )
        for entry in flows
    ]
    delayed_without_pending = _run(delayed_flows, include_pending_arrivals=False)

    return {
        "with_pending": with_pending,
        "without_pending": without_pending,
        "delayed_salary": delayed_without_pending,
        "salary_delay_days": salary_delay_days,
    }


def _extract_share_class(name: str, fallback: str | None = None) -> str:
    if fallback:
        return fallback
    upper = name.upper()
    for suffix in ("人民币C", "人民币A", "美元现汇", "C", "A", "E", "I"):
        if upper.endswith(suffix):
            return suffix
    return "份额待核"


def _top_concentration_pct(amounts_by_code: Mapping[str, Decimal], top_n: int = 3) -> str | None:
    total = sum(amounts_by_code.values(), ZERO)
    if total <= ZERO:
        return None
    top_sum = sum(sorted(amounts_by_code.values(), reverse=True)[:top_n], ZERO)
    return _pct(top_sum, total)


def evaluate_portfolio_plan(
    *,
    profile: Mapping[str, Any],
    main_snapshot: Mapping[str, Any],
    public_bundle: Mapping[str, Any],
    model_views: Mapping[str, Any] | None,
    model_status: str,
    model_error: str | None,
    as_of: datetime,
) -> dict[str, Any]:
    """Deterministically compute cash scenarios, action sizing, holding advice, and gaps."""
    local_now = as_of.astimezone(SHANGHAI)
    start_day = local_now.date()
    end_day = (
        date.fromisoformat(profile["horizon_end_date"])
        if profile.get("horizon_end_date")
        else _month_end(start_day)
    )
    if end_day < start_day:
        end_day = _month_end(start_day)

    starting_cash = _d(profile.get("starting_cash"))
    cash_floor = _d(profile.get("cash_floor"))
    one_time_budget = _d(profile.get("one_time_budget"))
    used_one_time = _d(profile.get("used_one_time_budget")) or ZERO
    monthly_extra_budget = _d(profile.get("monthly_extra_budget"))
    used_monthly = _d(profile.get("used_monthly_budget")) or ZERO
    salary_delay_days = int(profile.get("salary_delay_days") or 2)

    holdings_payload = main_snapshot["holdings_payload"]
    rows: list[Mapping[str, Any]] = list(holdings_payload.get("rows") or [])
    fund_rows = [r for r in rows if r.get("is_fund_asset", True)]
    operations = list(main_snapshot.get("personal_operations") or [])

    # 私有证据表（仅存在于应用和私有报告中，绝不发给模型）
    private_evidence: dict[str, dict[str, Any]] = {}
    for eid, item in public_bundle["evidence"].items():
        private_evidence[eid] = dict(item)

    def add_private_evidence(
        *,
        kind: str,
        source: str,
        record: str,
        obtained_at: str | None,
        status: str,
        details: Mapping[str, Any] | None = None,
    ) -> str:
        eid = f"ae{len(private_evidence) + 1}"
        private_evidence[eid] = {
            "id": eid,
            "kind": kind,
            "source": source,
            "record": record,
            "obtained_at": obtained_at,
            "status": status,
            "url": None,
            "details": {k: v for k, v in (details or {}).items() if v is not None and v != ""},
        }
        return eid

    gaps: list[dict[str, Any]] = []
    if starting_cash is None:
        gaps.append(
            {
                "code": "starting_cash_missing",
                "fund_code": None,
                "severity": "blocking",
                "label": "尚未填写当前可用现金起点，无法推算现金最低点与首笔可买额度。",
            }
        )
    if cash_floor is None:
        gaps.append(
            {
                "code": "cash_floor_missing",
                "fund_code": None,
                "severity": "blocking",
                "label": "尚未填写现金保留底线，无法校验新增申购是否触及安全线。",
            }
        )

    profile_eid = add_private_evidence(
        kind="funding_profile",
        source="个人资金档案（私有后端）",
        record=f"起点现金 {_format_yuan(starting_cash)}，保留底线 {_format_yuan(cash_floor)}",
        obtained_at=profile.get("cash_verified_at") or profile.get("updated_at"),
        status="recorded" if starting_cash is not None and cash_floor is not None else "incomplete",
        details={
            "核对时间": profile.get("cash_verified_at"),
            "一次性预算上限": _format_yuan(one_time_budget) if one_time_budget is not None else "未设置",
            "月度追加上限": _format_yuan(monthly_extra_budget) if monthly_extra_budget is not None else "未设置",
            "测算区间": f"{start_day.isoformat()} 至 {end_day.isoformat()}",
        },
    )

    total_holdings_amount = sum((_d(r.get("amount")) or ZERO for r in fund_rows), ZERO)
    holdings_eid = add_private_evidence(
        kind="holdings_snapshot",
        source="真实持仓只读快照",
        record=f"共 {len(fund_rows)} 只基金，账面合计 {_format_yuan(total_holdings_amount)}",
        obtained_at=local_now.isoformat(),
        status="recorded" if fund_rows else "empty",
        details={
            "基金只数": len(fund_rows),
            "总账面金额": _money(total_holdings_amount),
            "最近净值刷新": (holdings_payload.get("summary") or {}).get("latest_refresh"),
            "操作日记条数": len(operations),
        },
    )

    # 索引公开目录、模型视图、渠道条件、定投、现金事件
    public_by_code = {item["code"]: item for item in public_bundle["candidates"]}
    model_cand_by_code = {
        item["code"]: item
        for item in ((model_views or {}).get("candidate_views") or [])
    }
    model_market_by_key = {
        item["market_key"]: item
        for item in ((model_views or {}).get("market_views") or [])
    }
    channels_by_code: dict[str, Mapping[str, Any]] = {
        str(ch["fund_code"]): ch for ch in (profile.get("channel_conditions") or [])
    }
    recurring_plans: list[Mapping[str, Any]] = list(profile.get("recurring_plans") or [])
    cash_events: list[Mapping[str, Any]] = list(profile.get("cash_events") or [])
    action_intents: list[Mapping[str, Any]] = list(profile.get("action_intents") or [])

    # 记录行情陈旧/失败缺口（仅记录确实变旧或采集失败的行情，避免未配置无关占位行情产生噪音）
    for mkt in public_bundle["markets"]:
        if mkt["status"] in {"stale", "failed"}:
            gaps.append(
                {
                    "code": "market_quote_stale",
                    "fund_code": None,
                    "severity": "warning",
                    "label": f"行情「{mkt['name']}」状态为 {mkt['status']}（交易日 {mkt.get('trade_date') or '未知'}），仅作参考。",
                    "evidence_ids": [mkt["evidence_id"]],
                }
            )

    # 1. 解析现金事件：区分已含起点 vs 待发生 vs 待到账赎回
    base_non_recurring_flows: list[FlowEntry] = []
    reconciliation_items: list[dict[str, Any]] = []
    pending_redemption_total = ZERO

    for event in cash_events:
        amt = _d(event.get("amount")) or ZERO
        direction = str(event.get("direction") or "outflow")
        category = str(event.get("category") or "other")
        status = str(event.get("status") or "planned")
        included = bool(event.get("included_in_starting_cash", False))
        day_text = event.get("event_date")
        ev_day = date.fromisoformat(day_text) if day_text else None
        is_pending_arrival = category == "pending_redemption" or status == "pending_arrival"

        ev_id = add_private_evidence(
            kind="cash_event",
            source="个人现金事件",
            record=f"{event['label']}（{'入账' if direction == 'inflow' else '支出'} {_format_yuan(amt)}）",
            obtained_at=profile.get("updated_at"),
            status=status,
            details={
                "类别": category,
                "预计日期": day_text or "待定",
                "已计入起点现金": "是（不重复计算）" if included else "否",
                "凭证": event.get("voucher_ref"),
            },
        )

        if included:
            reconciliation_items.append(
                {
                    "id": event["id"],
                    "label": event["label"],
                    "amount": _money(amt),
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
            if ev_day is not None:
                base_non_recurring_flows.append(
                    FlowEntry(
                        day=ev_day,
                        direction="inflow",
                        amount=amt,
                        category="pending_redemption",
                        label=event["label"],
                        is_pending_arrival=True,
                        fund_code=event.get("fund_code"),
                    )
                )
                treatment = f"到账前不增加可用现金；按 {day_text} 到账计入到账后期末参考。"
            else:
                treatment = "到账日期未知，本次测算按 0 元增加可用现金，实到后再入账。"
            reconciliation_items.append(
                {
                    "id": event["id"],
                    "label": event["label"],
                    "amount": _money(amt),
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
            gaps.append(
                {
                    "code": "inflow_date_missing",
                    "fund_code": event.get("fund_code"),
                    "severity": "warning",
                    "label": f"入账项目「{event['label']}」缺少预计到账日，保守未计入可用现金。",
                    "evidence_ids": [ev_id],
                }
            )
            reconciliation_items.append(
                {
                    "id": event["id"],
                    "label": event["label"],
                    "amount": _money(amt),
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

        effective_day = ev_day or start_day
        base_non_recurring_flows.append(
            FlowEntry(
                day=effective_day,
                direction=direction,
                amount=amt,
                category=category,
                label=event["label"],
                is_pending_arrival=False,
                fund_code=event.get("fund_code"),
            )
        )
        if status in {"pending_confirmation", "pending_arrival"} or category in {"pending_purchase", "pending_redemption"}:
            reconciliation_items.append(
                {
                    "id": event["id"],
                    "label": event["label"],
                    "amount": _money(amt),
                    "direction": direction,
                    "category": category,
                    "status": status,
                    "event_date": effective_day.isoformat(),
                    "included_in_starting_cash": False,
                    "treatment": f"按 {effective_day.isoformat()} {'入账' if direction == 'inflow' else '扣款'}计入推算。",
                    "evidence_id": ev_id,
                }
            )

    # 2. 展开现有定投（维持现状 vs 调整定投后）
    hold_recurring_flows: list[FlowEntry] = []
    adjusted_recurring_flows: list[FlowEntry] = []
    pending_confirmation_recurring_codes: set[str] = set()
    paused_recurring_codes: list[str] = []

    for plan in recurring_plans:
        fcode = str(plan["fund_code"])
        ch = channels_by_code.get(fcode) or {}
        closed_set = set(ch.get("closed_dates") or [])
        plan_status = str(plan.get("status") or "active")
        if plan_status == "pending_confirmation":
            pending_confirmation_recurring_codes.add(fcode)
            gaps.append(
                {
                    "code": "recurring_unconfirmed",
                    "fund_code": fcode,
                    "severity": "warning",
                    "label": f"{fcode} {plan['fund_name']} 存在未确认定投扣款，需在支付宝核对受理与份额确认状态，避免重复扣款或超限。",
                }
            )
        occ = _d(plan.get("today_occupied_amount")) or ZERO
        if occ > ZERO and bool(plan.get("today_included_in_starting_cash", True)):
            reconciliation_items.append(
                {
                    "id": f"rec-occ-{plan['id']}",
                    "label": f"{fcode} 当日已占定投额度",
                    "amount": _money(occ),
                    "direction": "outflow",
                    "category": "recurring_occupied",
                    "status": plan_status,
                    "event_date": start_day.isoformat(),
                    "included_in_starting_cash": True,
                    "treatment": "已反映在起点现金中，仅占用今日渠道限额，不从起点余额重复扣除。",
                    "evidence_id": profile_eid,
                }
            )

        h_flows, _ = _expand_recurring_flows(
            plan,
            start_day=start_day,
            end_day=end_day,
            closed_dates=closed_set,
            amount_override=None,
            gaps=gaps,
        )
        hold_recurring_flows.extend(h_flows)

        suggested_action = str(plan.get("suggested_action") or "keep")
        if suggested_action == "pause":
            paused_recurring_codes.append(fcode)
        else:
            override_amt = _d(plan.get("suggested_amount"))
            a_flows, _ = _expand_recurring_flows(
                plan,
                start_day=start_day,
                end_day=end_day,
                closed_dates=closed_set,
                amount_override=override_amt,
                gaps=[],
            )
            adjusted_recurring_flows.extend(a_flows)

    # 3. 测算基线现金（不含新增手动买入，但已含支出和调整后的其余定投）
    cash_ready = starting_cash is not None and cash_floor is not None
    # 若渠道核对中记录了今日已占用额度且尚未反映在起点现金，计入今日流出（避免漏扣）
    unincluded_channel_flows: list[FlowEntry] = []
    recurring_codes_with_today_occ = {
        str(p["fund_code"]) for p in recurring_plans if (_d(p.get("today_occupied_amount")) or ZERO) > ZERO
    }
    for fcode, ch in channels_by_code.items():
        ch_occ = _d(ch.get("today_used_amount")) or ZERO
        if ch_occ > ZERO and not bool(ch.get("today_used_included_in_starting_cash", True)):
            if fcode not in recurring_codes_with_today_occ:
                unincluded_channel_flows.append(
                    FlowEntry(
                        day=start_day,
                        direction="outflow",
                        amount=ch_occ,
                        category="channel_occupied",
                        label=f"{fcode} 当日渠道已占（未含起点）",
                        fund_code=fcode,
                    )
                )

    # 若存在 recurring_switch 买入意图，其首笔将取代 start_day 当天同基金的定投扣款，避免同日双算
    switch_buy_codes = {
        str(intent["fund_code"])
        for intent in action_intents
        if intent.get("side") == "buy" and intent.get("budget_source") == "recurring_switch"
    }
    adjusted_recurring_for_phased = [
        f for f in adjusted_recurring_flows
        if not (f.day == start_day and f.fund_code in switch_buy_codes)
    ]

    base_adjusted_flows = [*base_non_recurring_flows, *unincluded_channel_flows, *adjusted_recurring_for_phased]
    base_hold_flows = [*base_non_recurring_flows, *unincluded_channel_flows, *hold_recurring_flows]

    if cash_ready:
        assert starting_cash is not None and cash_floor is not None
        hold_cash_sim = _simulate_cash(
            starting_cash=starting_cash,
            cash_floor=cash_floor,
            flows=base_hold_flows,
            start_day=start_day,
            salary_delay_days=salary_delay_days,
        )
        pre_buy_sim = _simulate_cash(
            starting_cash=starting_cash,
            cash_floor=cash_floor,
            flows=base_adjusted_flows,
            start_day=start_day,
            salary_delay_days=salary_delay_days,
        )
        pre_buy_min_without_pending = pre_buy_sim["without_pending"]["min_balance"]
        cash_floor_allowable = max(ZERO, pre_buy_min_without_pending - cash_floor)
        hold_pre_salary_allowable = max(
            ZERO, hold_cash_sim["without_pending"]["pre_salary_min"] - cash_floor
        )
    else:
        hold_cash_sim = None
        pre_buy_sim = None
        pre_buy_min_without_pending = None
        cash_floor_allowable = None
        hold_pre_salary_allowable = None

    # 4. 逐条确定性评估买入与卖出意图
    holdings_by_code = {str(r.get("code") or ""): r for r in fund_rows}
    remaining_one_time = (
        max(ZERO, one_time_budget - used_one_time) if one_time_budget is not None else None
    )
    remaining_monthly = (
        max(ZERO, monthly_extra_budget - used_monthly) if monthly_extra_budget is not None else None
    )
    remaining_cash_allowable = cash_floor_allowable

    evaluated_buy_actions: list[dict[str, Any]] = []
    evaluated_sell_actions: list[dict[str, Any]] = []
    phased_buy_extra_flows: list[FlowEntry] = []
    large_batch_extra_flows: list[FlowEntry] = []

    for intent in action_intents:
        fcode = str(intent["fund_code"])
        holding_row = holdings_by_code.get(fcode)
        pub_spec = public_by_code.get(fcode)
        fname = (
            intent.get("fund_name")
            or (holding_row.get("name") if holding_row else None)
            or (pub_spec["name"] if pub_spec else fcode)
        )
        ch = channels_by_code.get(fcode)
        ch_eid = None
        if ch is not None:
            ch_eid = add_private_evidence(
                kind="channel_condition",
                source=f"{ch.get('channel_name') or '支付宝'}个人核对条件",
                record=f"{fcode} 渠道限额/费率/可卖份额核对",
                obtained_at=ch.get("verified_at") or profile.get("updated_at"),
                status="verified" if ch.get("verified_at") else "recorded",
                details={
                    "当日限额(元)": ch.get("daily_limit") or "未填",
                    "当日已占(元)": ch.get("today_used_amount") or "0.00",
                    "起购额(元)": ch.get("min_purchase_amount") or "未填",
                    "申购费率": ch.get("purchase_fee_rate") if ch.get("purchase_fee_rate") is not None else "缺失",
                    "赎回费率": ch.get("redemption_fee_rate") if ch.get("redemption_fee_rate") is not None else "缺失",
                    "已确认可卖份额": ch.get("sellable_shares") if ch.get("sellable_shares") is not None else "缺失",
                    "到账说明": ch.get("redemption_settlement_note") or "缺失",
                },
            )
            ch_occ = _d(ch.get("today_used_amount")) or ZERO
            if ch_occ > ZERO and bool(ch.get("today_used_included_in_starting_cash", True)):
                reconciliation_items.append(
                    {
                        "id": f"ch-occ-{fcode}",
                        "label": f"{fcode} 当日渠道已占用额度",
                        "amount": _money(ch_occ),
                        "direction": "outflow",
                        "category": "channel_occupied",
                        "status": "confirmed",
                        "event_date": start_day.isoformat(),
                        "included_in_starting_cash": True,
                        "treatment": "已反映在起点现金中，仅扣减当日剩余渠道限额，不重复扣减起点现金。",
                        "evidence_id": ch_eid,
                    }
                )

        if intent["side"] == "buy":
            planned_first = _d(intent.get("planned_amount")) or ZERO
            budget_source = str(intent.get("budget_source") or "one_time")
            budget_cap: Decimal | None = None
            if budget_source == "one_time":
                budget_cap = remaining_one_time
            elif budget_source == "monthly":
                budget_cap = remaining_monthly

            # 合并统计当日已占用额度（渠道手动+定投）
            ch_used = _d(ch.get("today_used_amount")) if ch else ZERO
            ch_used = ch_used or ZERO
            rec_used = sum(
                (_d(p.get("today_occupied_amount")) or ZERO for p in recurring_plans if p["fund_code"] == fcode),
                ZERO,
            )
            occupied_today = ch_used if ch_used > ZERO else rec_used

            daily_limit = _d(ch.get("daily_limit")) if ch else None
            limit_source = "支付宝核对"
            if daily_limit is None and pub_spec and pub_spec.get("public_daily_limit_amount"):
                daily_limit = _d(pub_spec["public_daily_limit_amount"])
                limit_source = "公开公告参考（需核对支付宝页）"
            channel_remaining = max(ZERO, daily_limit - occupied_today) if daily_limit is not None else None

            min_purchase = _d(ch.get("min_purchase_amount")) if ch else None
            if min_purchase is None and pub_spec and pub_spec.get("public_min_purchase_amount"):
                min_purchase = _d(pub_spec["public_min_purchase_amount"])

            purchase_fee_rate = _d(ch.get("purchase_fee_rate")) if ch else None
            open_for_sub = bool(ch.get("open_for_subscription", True)) if ch else True
            is_closed_today = start_day.isoformat() in set((ch or {}).get("closed_dates") or [])

            constraints: list[tuple[str, Decimal]] = [("计划金额", planned_first)]
            if remaining_cash_allowable is not None:
                constraints.append(("现金底线允许额", remaining_cash_allowable))
            if channel_remaining is not None:
                constraints.append(("渠道剩余额度", channel_remaining))
            if budget_cap is not None:
                constraints.append(("本期未用预算", budget_cap))

            raw_cap = min(val for _, val in constraints)
            limiting_factors = [name for name, val in constraints if val == raw_cap]

            reasons: list[str] = []
            review_conditions: list[str] = []
            status = "executable"
            executable_amount: Decimal | None = raw_cap

            if not cash_ready:
                status = "needs_review"
                executable_amount = None
                reasons.append("缺少可用现金起点或保留线，无法核验安全余额")
                review_conditions.append("先在「编辑资金条件」填入起点现金与保留底线")
            elif not open_for_sub or is_closed_today:
                status = "blocked"
                executable_amount = ZERO
                reasons.append("基金今日暂停申购或为非开放日")
                review_conditions.append("等待下一个开放日再核对渠道申购状态")
            elif raw_cap <= ZERO:
                status = "blocked"
                executable_amount = ZERO
                reasons.append(f"受限于{'、'.join(limiting_factors)}，今日可买额度为 0 元")
                review_conditions.append("等待下一个开放日或预算/现金条件满足后再执行")
            elif min_purchase is not None and raw_cap < min_purchase:
                status = "blocked"
                executable_amount = None
                reasons.append(
                    f"计算上限 {_format_yuan(raw_cap)} 低于最小申购额 {_format_yuan(min_purchase)}，今日不下单"
                )
                review_conditions.append(
                    f"最小起购额为 {_format_yuan(min_purchase)}，需待剩余额度不低于起购额再执行"
                )
                gaps.append(
                    {
                        "code": "below_min_purchase",
                        "fund_code": fcode,
                        "severity": "warning",
                        "label": f"{fcode} 剩余可买上限 {_format_yuan(raw_cap)} 小于最小申购额 {_format_yuan(min_purchase)}，本笔已阻断。",
                    }
                )

            if purchase_fee_rate is None:
                if status == "executable":
                    status = "needs_review"
                reasons.append("缺少支付宝当次申购费率核对")
                review_conditions.append("下单前核对支付宝页面实际申购费率")
                gaps.append(
                    {
                        "code": "purchase_fee_missing",
                        "fund_code": fcode,
                        "severity": "warning",
                        "label": f"{fcode} 缺少渠道申购费率核对，未给出精确净申购费。",
                    }
                )
            if min_purchase is None:
                if status == "executable":
                    status = "needs_review"
                reasons.append("缺少渠道最小申购额核对")
                review_conditions.append("下单前在支付宝买入页确认最小起购额")
            if daily_limit is None:
                review_conditions.append("未录渠道日限额，下单前需确认当日是否限购")
            elif limit_source != "支付宝核对":
                review_conditions.append("当前限额引自公开公告，下单前以支付宝页面剩余额度为准")
            if fcode in pending_confirmation_recurring_codes:
                if status == "executable":
                    status = "needs_review"
                reasons.append("该基金存在未确认的定投扣款，需先核对受理状态避免重复占额")
                review_conditions.append("先核对支付宝在途定投是否扣款成功及是否占用当日额度")
            if intent.get("trigger_condition"):
                review_conditions.append(str(intent["trigger_condition"]))

            est_fee = (
                (executable_amount * purchase_fee_rate).quantize(CENT, rounding=ROUND_HALF_UP)
                if executable_amount is not None and executable_amount > ZERO and purchase_fee_rate is not None
                else None
            )

            # 扣减已分配现金与预算（供后续买入意图和情景推算）
            effective_for_sim = executable_amount if (executable_amount is not None and executable_amount > ZERO) else ZERO
            if effective_for_sim > ZERO:
                phased_buy_extra_flows.append(
                    FlowEntry(
                        day=start_day,
                        direction="outflow",
                        amount=effective_for_sim,
                        category="new_buy",
                        label=f"{fcode} {fname} 首笔买入",
                        fund_code=fcode,
                    )
                )
                if remaining_cash_allowable is not None:
                    remaining_cash_allowable = max(ZERO, remaining_cash_allowable - effective_for_sim)
                if budget_source == "one_time" and remaining_one_time is not None:
                    remaining_one_time = max(ZERO, remaining_one_time - effective_for_sim)
                elif budget_source == "monthly" and remaining_monthly is not None:
                    remaining_monthly = max(ZERO, remaining_monthly - effective_for_sim)

            # 后续批次（用于分批大额对照情景）
            sub_dates = list(intent.get("subsequent_batch_dates") or [])
            sub_amt = _d(intent.get("subsequent_batch_amount"))
            if sub_dates and sub_amt is not None and sub_amt > ZERO:
                for bday in sub_dates:
                    large_batch_extra_flows.append(
                        FlowEntry(
                            day=date.fromisoformat(bday),
                            direction="outflow",
                            amount=sub_amt,
                            category="subsequent_batch",
                            label=f"{fcode} {fname} 后续批次",
                            fund_code=fcode,
                        )
                    )

            ev_ids = [profile_eid, holdings_eid]
            if ch_eid:
                ev_ids.append(ch_eid)
            if pub_spec:
                ev_ids.extend(pub_spec["evidence_ids"][:2])

            evaluated_buy_actions.append(
                {
                    "id": intent["id"],
                    "side": "buy",
                    "fund_code": fcode,
                    "fund_name": fname,
                    "status": status,
                    "planned_amount": _money(planned_first),
                    "first_amount_cap": _money(raw_cap),
                    "executable_amount": _money(executable_amount),
                    "cash_floor_allowable": _money(cash_floor_allowable),
                    "channel_daily_limit": _money(daily_limit),
                    "channel_occupied_today": _money(occupied_today),
                    "channel_remaining": _money(channel_remaining),
                    "min_purchase_amount": _money(min_purchase),
                    "remaining_budget": _money(budget_cap),
                    "limiting_factors": limiting_factors,
                    "purchase_fee_rate": format(purchase_fee_rate, "f") if purchase_fee_rate is not None else None,
                    "estimated_fee": _money(est_fee),
                    "subsequent_batch_dates": sub_dates,
                    "subsequent_batch_amount": _money(sub_amt),
                    "reasons": reasons or [f"受限于{'、'.join(limiting_factors)}，首笔可按 {_format_yuan(executable_amount)} 执行。"],
                    "review_conditions": list(dict.fromkeys(review_conditions)) or ["下单前在支付宝核对当日剩余额度与确认日。"],
                    "review_date": intent.get("review_date"),
                    "evidence_ids": list(dict.fromkeys(ev_ids)),
                }
            )
        else:
            # 卖出 / 减仓评估：预估市值、已确认可卖份额、实际预计净到账分开保留
            current_amt = _d(holding_row.get("amount")) if holding_row else None
            target_frac = _d(intent.get("target_fraction"))
            planned_amt = _d(intent.get("planned_amount"))
            if planned_amt is not None:
                est_gross = planned_amt
            elif current_amt is not None and target_frac is not None:
                est_gross = (current_amt * target_frac).quantize(CENT, rounding=ROUND_HALF_UP)
            else:
                est_gross = None

            sellable_shares = _d(ch.get("sellable_shares")) if ch else None
            red_fee_rate = _d(ch.get("redemption_fee_rate")) if ch else None
            unit_nav = (
                _d(ch.get("estimated_unit_nav"))
                if ch and ch.get("estimated_unit_nav") is not None
                else (_d(holding_row.get("latest_nav")) if holding_row else None)
            )
            settlement_note = ch.get("redemption_settlement_note") if ch else None

            reasons = []
            review_conditions = []
            status = "executable"

            if sellable_shares is None:
                status = "needs_review"
                reasons.append("缺少已确认可卖份额核对")
                review_conditions.append("先在支付宝赎回页核对已确认可卖份额与各批次费龄")
                gaps.append(
                    {
                        "code": "sellable_shares_missing",
                        "fund_code": fcode,
                        "severity": "warning",
                        "label": f"{fcode} 缺少已确认可卖份额，暂不给出确定卖出份额。",
                    }
                )
            elif sellable_shares <= ZERO:
                status = "blocked"
                reasons.append("当前已确认可卖份额为 0，暂不可卖出")
                review_conditions.append("等待在途份额确认并满适用费龄后再核对可卖份额")
                gaps.append(
                    {
                        "code": "no_sellable_shares",
                        "fund_code": fcode,
                        "severity": "warning",
                        "label": f"{fcode} 已确认可卖份额为 0，卖出动作已阻断。",
                    }
                )

            if red_fee_rate is None:
                if status == "executable":
                    status = "needs_review"
                reasons.append("缺少对应批次赎回费率核对")
                review_conditions.append("以支付宝赎回预览显示的实际费率为准")
                gaps.append(
                    {
                        "code": "redemption_fee_missing",
                        "fund_code": fcode,
                        "severity": "warning",
                        "label": f"{fcode} 缺少适用批次赎回费率，预计净到账保留未知。",
                    }
                )
            elif bool(intent.get("require_zero_redemption_fee", True)) and red_fee_rate > ZERO:
                if status == "executable":
                    status = "needs_review"
                reasons.append(f"当前批次赎回费率为 {red_fee_rate * 100:.2f}%，未满足零费减仓条件")
                review_conditions.append("建议等待对应份额满零费期后，按赎回预览 0% 费率执行")

            if not settlement_note:
                if status == "executable":
                    status = "needs_review"
                reasons.append("缺少赎回预计到账日依据")
                review_conditions.append("下单前核对支付宝赎回预览中的预计到账日")

            if intent.get("trigger_condition"):
                review_conditions.append(str(intent["trigger_condition"]))

            # 区分预估减仓市值、可卖份额推算市值与实际净到账
            sellable_cap_value = (
                (sellable_shares * unit_nav).quantize(CENT, rounding=ROUND_HALF_UP)
                if sellable_shares is not None and sellable_shares > ZERO and unit_nav is not None and unit_nav > ZERO
                else None
            )
            effective_gross = est_gross
            if effective_gross is not None and sellable_cap_value is not None:
                effective_gross = min(effective_gross, sellable_cap_value)

            est_fee = (
                (effective_gross * red_fee_rate).quantize(CENT, rounding=ROUND_HALF_UP)
                if effective_gross is not None and red_fee_rate is not None and sellable_shares is not None and sellable_shares > ZERO
                else None
            )
            est_net = (
                (effective_gross - est_fee).quantize(CENT, rounding=ROUND_HALF_UP)
                if effective_gross is not None and est_fee is not None
                else None
            )
            zero_fee_ref = effective_gross if effective_gross is not None else est_gross

            ev_ids = [holdings_eid]
            if ch_eid:
                ev_ids.append(ch_eid)
            if pub_spec:
                ev_ids.extend(pub_spec["evidence_ids"][:2])

            evaluated_sell_actions.append(
                {
                    "id": intent["id"],
                    "side": "sell",
                    "fund_code": fcode,
                    "fund_name": fname,
                    "status": status,
                    "target_fraction": format(target_frac, "f") if target_frac is not None else None,
                    "estimated_gross_amount": _money(est_gross),
                    "confirmed_sellable_shares": format(sellable_shares, ".4f") if sellable_shares is not None else None,
                    "sellable_cap_amount": _money(sellable_cap_value),
                    "redemption_fee_rate": format(red_fee_rate, "f") if red_fee_rate is not None else None,
                    "estimated_fee": _money(est_fee),
                    "estimated_net_proceeds": _money(est_net),
                    "zero_fee_reference_proceeds": _money(zero_fee_ref),
                    "settlement_note": settlement_note,
                    "reasons": reasons or ["满足可卖份额、费率与到账条件，可按确认份额执行。"],
                    "review_conditions": list(dict.fromkeys(review_conditions)) or ["按实际已确认老份额向下取整执行。"],
                    "review_date": intent.get("review_date"),
                    "evidence_ids": list(dict.fromkeys(ev_ids)),
                }
            )

    # 5. 构建同快照方案对照（维持现状 / 分批买入 / 条件大额分批[可选] / 调整旧仓）
    base_amounts_by_code = {
        str(r.get("code") or ""): (_d(r.get("amount")) or ZERO)
        for r in fund_rows
    }

    def _build_scenario_row(
        *,
        key: str,
        title: str,
        subtitle: str,
        flows: Sequence[FlowEntry],
        fund_deltas: Mapping[str, Decimal],
        estimated_fees: Decimal | None,
        extra_pending_redemption_proceeds: Decimal = ZERO,
    ) -> dict[str, Any]:
        after_amounts = dict(base_amounts_by_code)
        for code, delta in fund_deltas.items():
            after_amounts[code] = max(ZERO, after_amounts.get(code, ZERO) + delta)
        after_total = sum(after_amounts.values(), ZERO)
        top3_after = _top_concentration_pct(after_amounts, 3)

        buy_outflows = sum(
            (f.amount for f in flows if f.direction == "outflow" and f.category in {"recurring", "new_buy", "subsequent_batch"}),
            ZERO,
        )

        if cash_ready:
            assert starting_cash is not None and cash_floor is not None
            sim_flows = list(flows)
            if extra_pending_redemption_proceeds > ZERO:
                sim_flows.append(
                    FlowEntry(
                        day=end_day,
                        direction="inflow",
                        amount=extra_pending_redemption_proceeds,
                        category="pending_redemption",
                        label="旧仓减仓预计到账（静态对照）",
                        is_pending_arrival=True,
                    )
                )
            sim = _simulate_cash(
                starting_cash=starting_cash,
                cash_floor=cash_floor,
                flows=sim_flows,
                start_day=start_day,
                salary_delay_days=salary_delay_days,
            )
            wo = sim["without_pending"]
            wp = sim["with_pending"]
            dl = sim["delayed_salary"]
            cash_summary = {
                "min_balance_before_pending": _money(wo["min_balance"]),
                "min_balance_date": wo["min_date"],
                "pre_salary_min": _money(wo["pre_salary_min"]),
                "pre_salary_same_day_min": _money(wo["pre_salary_same_day_min"]),
                "end_balance_before_pending": _money(wo["end_balance"]),
                "end_balance_after_pending": _money(wp["end_balance"]),
                "floor_buffer": _money(wo["floor_buffer"]),
                "breaches_floor": wo["breaches_floor"],
                "delayed_salary_min": _money(dl["min_balance"]),
                "delayed_salary_min_date": dl["min_date"],
                "delayed_salary_breaches_floor": dl["breaches_floor"],
                "delayed_salary_floor_gap": _money(max(ZERO, cash_floor - dl["min_balance"])),
                "has_salary": wo["has_salary"],
            }
        else:
            cash_summary = None

        return {
            "key": key,
            "title": title,
            "subtitle": subtitle,
            "total_purchase_outflow": _money(buy_outflows),
            "estimated_fees": _money(estimated_fees),
            "fund_total_after": _money(after_total),
            "top3_weight_pct_after": top3_after,
            "cash": cash_summary,
        }

    # 方案 1：维持现状（原定投照常，不新增买卖）
    hold_deltas: dict[str, Decimal] = {}
    for f in hold_recurring_flows:
        if f.fund_code:
            hold_deltas[f.fund_code] = hold_deltas.get(f.fund_code, ZERO) + f.amount
    scenario_hold = _build_scenario_row(
        key="hold_current",
        title="维持现状",
        subtitle="沿用当前定投与现有持仓，不做新增申购或旧仓减仓。",
        flows=base_hold_flows,
        fund_deltas=hold_deltas,
        estimated_fees=ZERO,
    )

    # 方案 2：分批买入（按建议调整定投 + 首笔可执行买入）
    phased_flows = [*base_adjusted_flows, *phased_buy_extra_flows]
    phased_deltas: dict[str, Decimal] = {}
    for f in [*adjusted_recurring_for_phased, *phased_buy_extra_flows]:
        if f.fund_code:
            phased_deltas[f.fund_code] = phased_deltas.get(f.fund_code, ZERO) + f.amount
    phased_fee_list = [_d(a["estimated_fee"]) for a in evaluated_buy_actions if a["executable_amount"] not in (None, "0.00")]
    phased_fees = (
        sum((x for x in phased_fee_list if x is not None), ZERO)
        if all(x is not None for x in phased_fee_list)
        else None
    )
    scenario_phased = _build_scenario_row(
        key="phased_buy",
        title="分批买入",
        subtitle="按现金底线与渠道剩余限额执行首笔，并应用定投调整。",
        flows=phased_flows,
        fund_deltas=phased_deltas,
        estimated_fees=phased_fees,
    )

    scenarios = [scenario_hold, scenario_phased]

    # 可选扩展情景：若配置了后续大额批次（同日大单取代同基金小额定投）
    if large_batch_extra_flows:
        replaced_keys = {(f.fund_code, f.day) for f in large_batch_extra_flows if f.fund_code}
        large_base_flows = [
            f for f in phased_flows
            if not (f.category == "recurring" and (f.fund_code, f.day) in replaced_keys)
        ]
        large_flows = [*large_base_flows, *large_batch_extra_flows]
        large_deltas: dict[str, Decimal] = {}
        for f in large_flows:
            if f.fund_code and f.category in {"recurring", "new_buy", "subsequent_batch"}:
                large_deltas[f.fund_code] = large_deltas.get(f.fund_code, ZERO) + f.amount
        scenarios.append(
            _build_scenario_row(
                key="phased_large_batches",
                title="条件分批（含后续批次）",
                subtitle="在额度放宽及前笔确认条件下，纳入后续计划批次（同日大单取代同基金小额定投）。",
                flows=large_flows,
                fund_deltas=large_deltas,
                estimated_fees=phased_fees,
            )
        )

    # 方案 3：调整旧仓（在分批买入基础上叠加减仓候选；未到账时不提前增现金）
    rebalance_deltas = dict(phased_deltas)
    rebalance_proceeds = ZERO
    sell_fee_known = True
    sell_fee_sum = ZERO
    for sell in evaluated_sell_actions:
        gross = _d(sell["estimated_gross_amount"]) or ZERO
        if gross > ZERO:
            rebalance_deltas[sell["fund_code"]] = rebalance_deltas.get(sell["fund_code"], ZERO) - gross
        net = _d(sell["estimated_net_proceeds"])
        ref_zero = _d(sell["zero_fee_reference_proceeds"]) or ZERO
        if net is not None:
            rebalance_proceeds += net
            sell_fee_sum += _d(sell["estimated_fee"]) or ZERO
        else:
            rebalance_proceeds += ref_zero
            sell_fee_known = False

    rebalance_fees = (
        (phased_fees + sell_fee_sum)
        if (phased_fees is not None and sell_fee_known)
        else None
    )
    scenarios.append(
        _build_scenario_row(
            key="rebalance_old",
            title="调整旧仓",
            subtitle="叠加旧仓减仓候选；赎回款到账前不计入最低余额，到账后计入期末参考。",
            flows=phased_flows,
            fund_deltas=rebalance_deltas,
            estimated_fees=rebalance_fees,
            extra_pending_redemption_proceeds=rebalance_proceeds,
        )
    )

    # 6. 市场与当前组合的关系
    market_sections: list[dict[str, Any]] = []
    quotes_by_group: dict[str, list[dict[str, Any]]] = {}
    for mkt in public_bundle["markets"]:
        quotes_by_group.setdefault(mkt["market_key"], []).append(mkt)

    group_holding_map: dict[str, list[str]] = {
        "us_equity": [],
        "gold": [],
        "cn_bond": [],
        "cn_equity": [],
        "hk_equity": [],
        "fx": [],
    }
    for row in fund_rows:
        code = str(row.get("code") or "")
        pub = public_by_code.get(code)
        market = str(row.get("valuation_market") or "").upper()
        ftype = str(row.get("fund_type") or "").lower()
        if pub:
            mg = pub["market_group"]
            if mg == "global_qdii":
                group_holding_map["us_equity"].append(code)
                group_holding_map["fx"].append(code)
            elif mg in group_holding_map:
                group_holding_map[mg].append(code)
                if pub["benchmark_currency"] in {"USD", "HKD", "MULTI"}:
                    group_holding_map["fx"].append(code)
        else:
            if market in {"US", "GLOBAL"}:
                group_holding_map["us_equity"].append(code)
                group_holding_map["fx"].append(code)
            elif market == "HK":
                group_holding_map["hk_equity"].append(code)
                group_holding_map["fx"].append(code)
            elif "bond" in ftype:
                group_holding_map["cn_bond"].append(code)
            elif "gold" in ftype:
                group_holding_map["gold"].append(code)
            elif market == "CN":
                group_holding_map["cn_equity"].append(code)

    for mkey, items in quotes_by_group.items():
        mv = model_market_by_key.get(mkey)
        related_codes = list(dict.fromkeys(group_holding_map.get(mkey, [])))
        market_sections.append(
            {
                "market_key": mkey,
                "market_label": items[0]["market_label"],
                "indicators": items,
                "related_holding_codes": related_codes,
                "interpretation": mv["interpretation"] if mv else "公开行情快照已冻结，模型解读当前不可用，请以原始读数与交易日口径为准。",
                "basis_distinction": mv["basis_distinction"] if mv else "指数、汇率与基金人民币净值存在交易日、币种与费率口径差别。",
                "counterargument": mv["counterargument"] if mv else "单一时点行情不能直接外推未来净值走势。",
                "evidence_ids": mv["supporting_evidence_ids"] if mv else [it["evidence_id"] for it in items],
                "gaps": mv["gaps"] if mv else [],
            }
        )

    # 7. 逐只持仓建议
    buy_by_code = {a["fund_code"]: a for a in evaluated_buy_actions}
    sell_by_code = {a["fund_code"]: a for a in evaluated_sell_actions}
    rec_by_code: dict[str, list[Mapping[str, Any]]] = {}
    for p in recurring_plans:
        rec_by_code.setdefault(str(p["fund_code"]), []).append(p)
    pending_event_by_code: dict[str, list[Mapping[str, Any]]] = {}
    for e in cash_events:
        if e.get("fund_code"):
            pending_event_by_code.setdefault(str(e["fund_code"]), []).append(e)

    holding_advice: list[dict[str, Any]] = []
    for row in sorted(fund_rows, key=lambda r: -(_d(r.get("amount")) or ZERO)):
        code = str(row.get("code") or "")
        name = str(row.get("name") or code)
        amt = _d(row.get("amount")) or ZERO
        profit = _d(row.get("holding_profit"))
        nav_date = row.get("nav_date")
        daily_ret = _d(row.get("daily_return_pct"))
        nav_tracking = row.get("nav_tracking") or {}
        tracking_status = nav_tracking.get("status")
        tracking_reason = nav_tracking.get("reason")
        pub = public_by_code.get(code)
        m_view = model_cand_by_code.get(code)
        buy_act = buy_by_code.get(code)
        sell_act = sell_by_code.get(code)
        recs = rec_by_code.get(code) or []
        p_events = pending_event_by_code.get(code) or []

        ev_ids = [holdings_eid]
        if pub:
            ev_ids.extend(pub["evidence_ids"])

        if buy_act:
            action = "分批买入 / 加仓" if buy_act["status"] == "executable" else "买入候选（待核对）"
            action_status = buy_act["status"]
            reason = " ".join(buy_act["reasons"])
            review_conds = list(buy_act["review_conditions"])
            ev_ids.extend(buy_act["evidence_ids"])
        elif sell_act:
            action = "减仓候选" if sell_act["status"] != "blocked" else "减仓受阻（待确认份额）"
            action_status = sell_act["status"]
            reason = " ".join(sell_act["reasons"])
            review_conds = list(sell_act["review_conditions"])
            ev_ids.extend(sell_act["evidence_ids"])
        elif any(p.get("suggested_action") == "pause" for p in recs):
            action = "暂停定投，持有存量"
            action_status = "executable" if code not in pending_confirmation_recurring_codes else "needs_review"
            reason = "先停新增定投以控制重叠仓位和现金消耗，既有老份额按渠道条件后续再评估。"
            review_conds = ["在支付宝核对暂停生效日及近期扣款是否已受理或待确认。"]
        elif tracking_status == "blocked" or p_events:
            action = "先核对在途 / 基准，暂维持"
            action_status = "needs_review"
            reason = "存在待确认基准或在途收付记录，份额与盈亏口径核实前不追加操作。"
            review_conds = ["核对支付宝确认份额、在途款项与账面净值基准后再决定加减仓。"]
        else:
            action = "持有观察"
            action_status = "hold"
            reason = (
                m_view["summary"]
                if m_view
                else (pub["strength_note"] if pub else "当前无新增买卖触发条件，保持现有仓位观察。")
            )
            review_conds = [
                m_view["next_review_condition"]
                if m_view
                else "在下次定期报告披露、业绩基准显著波动或目标仓位变化时复核。"
            ]

        counter = (
            m_view["counterargument"]
            if m_view
            else (pub["risk_note"] if pub else "缺少公开季报底层穿透数据，仍存在行业重叠、汇率或回撤风险。")
        )

        holding_advice.append(
            {
                "code": code,
                "name": name,
                "share_class": _extract_share_class(name, pub["share_class"] if pub else None),
                "amount": _money(amt),
                "weight_pct": _pct(amt, total_holdings_amount),
                "holding_profit": _money(profit),
                "nav_date": nav_date,
                "daily_return_pct": _money(daily_ret),
                "tracking_status": tracking_status,
                "tracking_reason": tracking_reason,
                "action": action,
                "action_status": action_status,
                "reason": reason,
                "counterargument": counter,
                "review_conditions": list(dict.fromkeys(review_conds)),
                "evidence_date": nav_date or start_day.isoformat(),
                "evidence_ids": list(dict.fromkeys(ev_ids)),
                "in_public_catalog": pub is not None,
            }
        )

    # 8. 生成首屏大白话结论（<= 5 句）与首屏 4 问核心卡
    primary_buy = evaluated_buy_actions[0] if evaluated_buy_actions else None
    primary_sell = evaluated_sell_actions[0] if evaluated_sell_actions else None
    phased_cash = scenario_phased["cash"]

    # 首笔执行后立即可用余额（仅减今日新增可执行买入，不含未到账赎回）
    first_buy_val = _d(primary_buy["executable_amount"]) if primary_buy else None
    cash_after_first = (
        (starting_cash - first_buy_val)
        if (starting_cash is not None and first_buy_val is not None)
        else starting_cash
    )

    plain_summary: list[str] = []
    if cash_ready:
        plain_summary.append(
            f"当前核对可用现金 {_format_yuan(starting_cash)}，保留底线 {_format_yuan(cash_floor)}；"
            f"真实持仓共 {len(fund_rows)} 只，账面合计 {_format_yuan(total_holdings_amount)}。"
        )
    else:
        plain_summary.append(
            f"真实持仓共 {len(fund_rows)} 只，账面合计 {_format_yuan(total_holdings_amount)}；"
            "请先补齐起点现金与保留底线后再执行资金测算。"
        )

    if paused_recurring_codes:
        plain_summary.append(
            f"先核对并暂停 {'、'.join(paused_recurring_codes)} 的后续定投，减少重复扣款占用现金。"
        )

    if primary_buy:
        if primary_buy["status"] == "executable":
            plain_summary.append(
                f"新钱首笔指向 {primary_buy['fund_name']}（{primary_buy['fund_code']}），"
                f"首笔最多 {_format_yuan(first_buy_val)}（受限于{'、'.join(primary_buy['limiting_factors'])}），"
                f"首笔后立即可用约 {_format_yuan(cash_after_first)}。"
            )
        else:
            plain_summary.append(
                f"买入候选 {primary_buy['fund_name']}（{primary_buy['fund_code']}）暂需核对或受阻：{primary_buy['reasons'][0]}。"
            )
    elif primary_sell:
        plain_summary.append(
            f"旧仓减仓候选为 {primary_sell['fund_name']}（{primary_sell['fund_code']}），"
            f"{primary_sell['reasons'][0]}。"
        )
    else:
        plain_summary.append("当前未配置新增买卖候选，建议先维持现状并核对在途与定投状态。")

    if phased_cash:
        min_text = _format_yuan(_d(phased_cash["min_balance_before_pending"]))
        end_text = _format_yuan(_d(phased_cash["end_balance_after_pending"]))
        floor_word = "低于保留底线，需缩减投入" if phased_cash["breaches_floor"] else "守住保留底线"
        plain_summary.append(
            f"按分批买入方案推算，待到账赎回未到前最低现金为 {min_text}（{floor_word}），"
            f"期末预计余额 {end_text}（实际申赎均以支付宝页面为准）。"
        )

    if model_status != "ok":
        plain_summary.append(
            "本次公开资料解读未成功返回或未通过证据校验，以上金额、最低余额与方案对照均由后端确定性复算保留，可继续查阅。"
        )
    elif gaps:
        plain_summary.append(
            f"当前共有 {len(gaps)} 项待核对缺口（见下方清单），条件齐备前不强行下单。"
        )

    plain_summary = plain_summary[:5]

    executable_count = sum(
        1 for item in [*evaluated_buy_actions, *evaluated_sell_actions] if item["status"] == "executable"
    )
    review_count = sum(
        1 for item in [*evaluated_buy_actions, *evaluated_sell_actions] if item["status"] in {"needs_review", "blocked"}
    )

    if primary_buy and primary_buy["status"] == "executable":
        next_step_headline = f"买入 {primary_buy['fund_code']} 首笔 {primary_buy['executable_amount']} 元"
    elif paused_recurring_codes:
        next_step_headline = f"先停 {len(paused_recurring_codes)} 笔定投并核对条件"
    elif primary_buy:
        next_step_headline = f"核对 {primary_buy['fund_code']} 买入条件"
    elif primary_sell:
        next_step_headline = f"核对 {primary_sell['fund_code']} 可卖份额与费率"
    else:
        next_step_headline = "维持现状并核对资金条件"

    hero = {
        "starting_cash": _money(starting_cash),
        "cash_verified_at": profile.get("cash_verified_at"),
        "cash_floor": _money(cash_floor),
        "holdings_total": _money(total_holdings_amount),
        "holdings_count": len(fund_rows),
        "next_step_headline": next_step_headline,
        "executable_action_count": executable_count,
        "review_action_count": review_count,
        "first_amount": primary_buy["executable_amount"] if primary_buy else None,
        "first_amount_cap": primary_buy["first_amount_cap"] if primary_buy else None,
        "first_amount_status": primary_buy["status"] if primary_buy else "none",
        "first_amount_fund_code": primary_buy["fund_code"] if primary_buy else None,
        "cash_after_first": _money(cash_after_first),
        "min_balance_before_pending": phased_cash["min_balance_before_pending"] if phased_cash else None,
        "min_balance_date": phased_cash["min_balance_date"] if phased_cash else None,
        "end_balance_after_pending": phased_cash["end_balance_after_pending"] if phased_cash else None,
        "end_balance_before_pending": phased_cash["end_balance_before_pending"] if phased_cash else None,
        "breaches_floor": phased_cash["breaches_floor"] if phased_cash else False,
        "pending_redemption_total": _money(pending_redemption_total),
        "hold_pre_salary_allowable": _money(hold_pre_salary_allowable),
    }

    return {
        "horizon": {
            "start_date": start_day.isoformat(),
            "end_date": end_day.isoformat(),
            "salary_delay_days": salary_delay_days,
        },
        "plain_summary": plain_summary,
        "hero": hero,
        "actions": {
            "buy": evaluated_buy_actions,
            "sell": evaluated_sell_actions,
            "paused_recurring_codes": paused_recurring_codes,
        },
        "scenarios": scenarios,
        "reconciliation_items": reconciliation_items,
        "markets": market_sections,
        "holdings": holding_advice,
        "comparisons": list((model_views or {}).get("comparisons") or []),
        "gaps": gaps,
        "evidence": private_evidence,
        "model": {
            "status": model_status,
            "error": model_error,
        },
        "portfolio_overview": holdings_payload.get("portfolio_analysis"),
        "data_freshness": holdings_payload.get("data_freshness"),
    }
