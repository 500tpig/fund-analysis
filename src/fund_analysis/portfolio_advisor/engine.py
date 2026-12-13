"""Deterministic cash-flow, sizing-cap, sell-check, and scenario comparison engine.

All monetary math uses Decimal rounded to 0.01 (ROUND_HALF_UP). Private account
facts (holdings, cash, events, recurring plans, Alipay channel checks) are
evaluated strictly inside this private backend module.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping, Sequence

from ..simulation.rules import SHANGHAI
from .cash_ledger import (
    CENT,
    ZERO,
    FlowEntry,
    build_cash_ledger,
    d_val as _d,
    estimate_confirm_date,
    expand_cash_events,
    expand_recurring_flows,
    format_yuan as _format_yuan,
    money_str as _money,
    month_end as _month_end,
    resolve_buy_action_timing,
    resolve_first_valid_trade_day,
    simulate_five_scenarios,
)


def _pct(part: Decimal, total: Decimal) -> str | None:
    if total <= ZERO:
        return None
    return format((part * Decimal("100") / total).quantize(CENT, rounding=ROUND_HALF_UP), ".2f")


def _expand_recurring_flows(
    plan: Mapping[str, Any],
    *,
    start_day: date,
    end_day: date,
    closed_dates: set[str],
    amount_override: Decimal | None,
    gaps: list[dict[str, Any]],
) -> tuple[list[FlowEntry], Decimal]:
    return expand_recurring_flows(
        plan,
        start_day=start_day,
        end_day=end_day,
        closed_dates=closed_dates,
        amount_override=amount_override,
        gaps=gaps,
    )


def _simulate_cash(
    *,
    starting_cash: Decimal,
    cash_floor: Decimal,
    flows: Sequence[FlowEntry],
    start_day: date,
    end_day: date | None = None,
    salary_delay_days: int = 2,
    redemption_delay_days: int = 2,
    include_daily_rows: bool = False,
) -> dict[str, Any]:
    resolved_end = end_day or _month_end(start_day)
    return simulate_five_scenarios(
        starting_cash=starting_cash,
        cash_floor=cash_floor,
        flows=flows,
        start_day=start_day,
        end_day=resolved_end,
        salary_delay_days=salary_delay_days,
        redemption_delay_days=redemption_delay_days,
        include_daily_rows=include_daily_rows,
    )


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
    redemption_delay_days = int(profile.get("redemption_delay_days") or 2)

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

    # 1. 解析现金事件：支持按月固定发生日与精确去重、逾期旧流水保守处理、待到账赎回
    cash_assumptions: list[str] = []
    expanded_events = expand_cash_events(
        cash_events,
        start_day=start_day,
        end_day=end_day,
        profile_updated_at=profile.get("updated_at"),
        add_private_evidence=add_private_evidence,
        gaps=gaps,
        record_evidence=True,
    )
    base_non_recurring_flows: list[FlowEntry] = expanded_events["flows"]
    reconciliation_items: list[dict[str, Any]] = expanded_events["reconciliation_items"]
    pending_redemption_total: Decimal = expanded_events["pending_redemption_total"]
    has_overdue_unreconciled: bool = expanded_events["has_overdue_unreconciled"]

    # 2. 展开现有定投（维持现状 vs 调整定投后；跨未覆盖年份按频率保守估扣并标明假设）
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

        h_flows, _ = expand_recurring_flows(
            plan,
            start_day=start_day,
            end_day=end_day,
            closed_dates=closed_set,
            amount_override=None,
            gaps=gaps,
            assumptions=cash_assumptions,
        )
        hold_recurring_flows.extend(h_flows)

        suggested_action = str(plan.get("suggested_action") or "keep")
        if suggested_action == "pause":
            paused_recurring_codes.append(fcode)
        else:
            override_amt = _d(plan.get("suggested_amount"))
            a_flows, _ = expand_recurring_flows(
                plan,
                start_day=start_day,
                end_day=end_day,
                closed_dates=closed_set,
                amount_override=override_amt,
                gaps=[],
            )
            adjusted_recurring_flows.extend(a_flows)

    # 3. 测算基线现金（五情景统一压力测试 + 独立资金底账）
    reconciliation_gaps = profile.get("reconciliation_gaps") or []
    for label in reconciliation_gaps:
        gaps.append({"code": "journal_reconciliation", "fund_code": None, "severity": "blocking", "label": label})
    cash_ready = starting_cash is not None and cash_floor is not None and not reconciliation_gaps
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

    common_cash_flows = [*base_non_recurring_flows, *unincluded_channel_flows]
    base_hold_flows = [*common_cash_flows, *hold_recurring_flows]

    remaining_one_time = (
        max(ZERO, one_time_budget - used_one_time) if one_time_budget is not None else None
    )
    remaining_monthly = (
        max(ZERO, monthly_extra_budget - used_monthly) if monthly_extra_budget is not None else None
    )

    def simulate_buy_cash(flows: Sequence[FlowEntry]) -> dict[str, Any]:
        assert starting_cash is not None and cash_floor is not None
        return simulate_five_scenarios(
            starting_cash=starting_cash,
            cash_floor=cash_floor,
            flows=flows,
            start_day=start_day,
            end_day=end_day,
            salary_delay_days=salary_delay_days,
            redemption_delay_days=redemption_delay_days,
            include_daily_rows=True,
        )

    if cash_ready:
        hold_cash_sim = simulate_buy_cash(base_hold_flows)
        if adjusted_recurring_flows == hold_recurring_flows:
            remaining_cash_allowable = hold_cash_sim["stress_safe_cash_allowable"]
        else:
            adjusted_sim = simulate_buy_cash([*common_cash_flows, *adjusted_recurring_flows])
            remaining_cash_allowable = adjusted_sim["stress_safe_cash_allowable"]
        hold_pre_salary_allowable = max(
            ZERO, hold_cash_sim["without_pending"]["pre_salary_min"] - cash_floor
        )
    else:
        hold_cash_sim = None
        remaining_cash_allowable = None
        hold_pre_salary_allowable = None

    cash_ledger = build_cash_ledger(
        profile=profile,
        base_sim=hold_cash_sim,
        cash_ready=cash_ready,
        starting_cash=starting_cash,
        cash_floor=cash_floor,
        remaining_one_time=remaining_one_time,
        remaining_monthly=remaining_monthly,
        used_monthly=used_monthly,
        monthly_extra_budget=monthly_extra_budget,
        start_day=start_day,
        end_day=end_day,
        local_now=local_now,
        salary_delay_days=salary_delay_days,
        redemption_delay_days=redemption_delay_days,
        has_overdue_unreconciled=has_overdue_unreconciled,
        cash_events=cash_events,
        recurring_plans=recurring_plans,
        channels_by_code=channels_by_code,
        unincluded_channel_flows=unincluded_channel_flows,
        assumptions=cash_assumptions,
        gaps=gaps,
    )

    # 4. 逐条确定性评估买入与卖出意图
    holdings_by_code = {str(r.get("code") or ""): r for r in fund_rows}
    evaluated_buy_actions: list[dict[str, Any]] = []
    buy_timing_inputs: list[tuple[str, dict[str, Any]]] = []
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
            if (daily_limit is None and not (ch or {}).get("limit_verified_unlimited")
                    and pub_spec and pub_spec.get("public_daily_limit_amount")):
                daily_limit = _d(pub_spec["public_daily_limit_amount"])
                limit_source = "公开公告参考（需核对支付宝页）"
            channel_remaining = max(ZERO, daily_limit - occupied_today) if daily_limit is not None else None

            min_purchase = _d(ch.get("min_purchase_amount")) if ch else None
            if min_purchase is None and pub_spec and pub_spec.get("public_min_purchase_amount"):
                min_purchase = _d(pub_spec["public_min_purchase_amount"])

            purchase_fee_rate = _d(ch.get("purchase_fee_rate")) if ch else None
            open_for_sub = bool(ch.get("open_for_subscription", True)) if ch else True
            closed_set = set((ch or {}).get("closed_dates") or [])
            is_closed_today = start_day.isoformat() in closed_set
            first_trade_info = resolve_first_valid_trade_day(local_now, closed_dates=closed_set)
            first_trade_day = first_trade_info["effective_trade_date"]

            is_qdii = bool(
                (holding_row and str(holding_row.get("valuation_market") or "").upper() in {"US", "HK", "GLOBAL"})
                or (pub_spec and pub_spec.get("market_group") in {"us_equity", "hk_equity", "global_qdii"})
            )
            if "is_qdii" in intent:
                is_qdii = intent["is_qdii"]

            buy_cash_allowable = remaining_cash_allowable
            replacement_recurring = None
            if (cash_ready and (budget_source == "recurring_switch" or intent.get("replace_recurring_today"))
                    and open_for_sub and first_trade_info["is_today"]):
                retained = [
                    f for f in adjusted_recurring_flows
                    if not (f.day == first_trade_day and f.fund_code == fcode)
                ]
                if len(retained) < len(adjusted_recurring_flows):
                    replacement_recurring = retained
                    replacement_sim = simulate_buy_cash([*common_cash_flows, *retained, *phased_buy_extra_flows])
                    buy_cash_allowable = replacement_sim["stress_safe_cash_allowable"]

            constraints: list[tuple[str, Decimal]] = [("计划金额", planned_first)]
            if buy_cash_allowable is not None:
                constraints.append(("五情景压力现金底线允许额", buy_cash_allowable))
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

            channel_below_min = (
                min_purchase is not None
                and channel_remaining is not None
                and channel_remaining < min_purchase
            )

            if not cash_ready:
                status = "needs_review"
                executable_amount = None
                reasons.append("缺少可用现金起点或保留线，无法核验安全余额")
                review_conditions.append("先在「编辑资金条件」填入起点现金与保留底线")
            elif not open_for_sub or is_closed_today:
                status = "blocked"
                executable_amount = ZERO
                reasons.append("基金今日暂停申购或为非开放日")
                review_conditions.append(
                    "基金当前暂停申购且恢复日未知，需在支付宝页面核对恢复状态"
                    if not open_for_sub
                    else "等待下一个开放日再核对渠道申购状态"
                )
            elif not first_trade_info["is_today"]:
                outside_horizon = first_trade_day is not None and first_trade_day > end_day
                status = "blocked" if outside_horizon else "needs_review"
                executable_amount = None
                reasons.append(
                    "下一开放交易日超出测算期"
                    if outside_horizon
                    else first_trade_info["reason"]
                )
            elif raw_cap <= ZERO:
                status = "blocked"
                executable_amount = None if channel_below_min else ZERO
                reasons.append(f"受限于{'、'.join(limiting_factors)}，今日可买额度为 0 元")
                review_conditions.append("等待下一个开放日或预算/现金条件满足后再执行")
                if channel_below_min:
                    reasons.append(
                        f"渠道当日剩余额度 {_format_yuan(channel_remaining)} 低于最小申购额 {_format_yuan(min_purchase)}"
                    )
                    gaps.append(
                        {
                            "code": "below_min_purchase",
                            "fund_code": fcode,
                            "severity": "warning",
                            "label": f"{fcode} 渠道剩余额度 {_format_yuan(channel_remaining)} 小于最小申购额 {_format_yuan(min_purchase)}，本笔已阻断。",
                        }
                    )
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

            if cash_ledger["capacity_status"] == "needs_verification" and status == "executable":
                status = "needs_review"
                reasons.append("起点现金或旧流水待核对，请先核对最新可用现金")
                review_conditions.append("核对最新可用现金与期间流水后，再按复算额度执行")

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

            if status == "executable" and estimate_confirm_date(start_day, is_qdii=is_qdii)["status"] == "calendar_unverified":
                status = "needs_review"
                review_conditions.append("预计确认日跨入未覆盖的交易日历，请在支付宝下单页核对")

            if replacement_recurring is not None:
                if status == "executable":
                    adjusted_recurring_flows = replacement_recurring
                    remaining_cash_allowable = buy_cash_allowable
                elif status == "needs_review":
                    # 等替换条件核实后再释放原定投占用的现金。
                    executable_amount = None

            est_fee = (
                (executable_amount * purchase_fee_rate).quantize(CENT, rounding=ROUND_HALF_UP)
                if executable_amount is not None and executable_amount > ZERO and purchase_fee_rate is not None
                else None
            )

            # 扣减已分配现金与预算（首笔扣款日严格对齐 payment_deduction_date）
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
                    batch_day = date.fromisoformat(bday)
                    if not start_day <= batch_day <= end_day:
                        continue
                    large_batch_extra_flows.append(
                        FlowEntry(
                            day=batch_day,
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
                    "cash_floor_allowable": _money(buy_cash_allowable),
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
            buy_timing_inputs.append((
                budget_source,
                {
                    "first_info": first_trade_info,
                    "open_for_subscription": open_for_sub,
                    "closed_dates": closed_set,
                    "is_qdii": is_qdii,
                    "channel_remaining": channel_remaining,
                    "daily_limit": daily_limit,
                    "min_purchase": min_purchase,
                    "planned_amount": planned_first,
                },
            ))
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

            sell_is_qdii = bool(
                (holding_row and str(holding_row.get("valuation_market") or "").upper() in {"US", "HK", "GLOBAL"})
                or (pub_spec and pub_spec.get("market_group") in {"us_equity", "hk_equity", "global_qdii"})
            )
            if "is_qdii" in intent:
                sell_is_qdii = intent["is_qdii"]
            sell_trade_info = resolve_first_valid_trade_day(
                local_now, closed_dates=set((ch or {}).get("closed_dates") or [])
            )
            sell_trade_day = sell_trade_info["effective_trade_date"]
            sell_confirm_info = estimate_confirm_date(sell_trade_day, is_qdii=sell_is_qdii)
            sell_timing = {
                "timing_status": sell_trade_info["calendar_status"],
                "payment_deduction_date": None,
                "effective_trade_date": sell_trade_day.isoformat() if sell_trade_day else None,
                "submit_deadline": f"{sell_trade_day.isoformat()} 15:00（北京时间）" if sell_trade_day else None,
                "estimated_confirm_date": sell_confirm_info["date"],
                "estimated_confirm_note": sell_confirm_info["note"],
                "estimated_arrival_date": None,
                "estimated_arrival_note": settlement_note or "渠道档案未提供精确到账日，以支付宝赎回预览为准",
            }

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
                    "timing": sell_timing,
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
            sim = simulate_five_scenarios(
                starting_cash=starting_cash,
                cash_floor=cash_floor,
                flows=sim_flows,
                start_day=start_day,
                end_day=end_day,
                salary_delay_days=salary_delay_days,
                redemption_delay_days=redemption_delay_days,
                include_daily_rows=False,
            )
            nm = sim["normal"]
            sd = sim["salary_delayed"]
            rd = sim["redemption_delayed"]
            wo = sim["without_pending"]
            cs = sim["combined_stress"]
            cash_summary = {
                "min_balance_before_pending": _money(wo["min_balance"]),
                "min_balance_date": wo["min_date"],
                "pre_salary_min": _money(wo["pre_salary_min"]),
                "pre_salary_same_day_min": _money(wo["pre_salary_same_day_min"]),
                "end_balance_before_pending": _money(wo["end_balance"]),
                "end_balance_after_pending": _money(nm["end_balance"]),
                "floor_buffer": _money(wo["floor_buffer"]),
                "breaches_floor": wo["breaches_floor"],
                # 旧字段保持组合压力口径（工资晚到 + 赎回未到账）
                "delayed_salary_min": _money(cs["min_balance"]),
                "delayed_salary_min_date": cs["min_date"],
                "delayed_salary_breaches_floor": cs["breaches_floor"],
                "delayed_salary_floor_gap": _money(cs["floor_gap"]),
                "has_salary": wo["has_salary"],
                # 阶段 13 五情景独立对照字段
                "normal_min": _money(nm["min_balance"]),
                "normal_min_date": nm["min_date"],
                "normal_end": _money(nm["end_balance"]),
                "normal_breaches_floor": nm["breaches_floor"],
                "salary_delayed_only_min": _money(sd["min_balance"]),
                "salary_delayed_only_min_date": sd["min_date"],
                "salary_delayed_only_breaches_floor": sd["breaches_floor"],
                "salary_delayed_only_floor_gap": _money(sd["floor_gap"]),
                "redemption_delayed_min": _money(rd["min_balance"]),
                "redemption_delayed_min_date": rd["min_date"],
                "redemption_delayed_breaches_floor": rd["breaches_floor"],
                "redemption_delayed_floor_gap": _money(rd["floor_gap"]),
                "combined_stress_min": _money(cs["min_balance"]),
                "combined_stress_min_date": cs["min_date"],
                "combined_stress_breaches_floor": cs["breaches_floor"],
                "combined_stress_floor_gap": _money(cs["floor_gap"]),
                "deferred_after_horizon_total": _money(cs["deferred_after_horizon_total"]),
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
    phased_flows = [*common_cash_flows, *adjusted_recurring_flows, *phased_buy_extra_flows]
    # 未来候选共用今日所有已分配的现金和预算，包括排序在它后面的买入。
    has_unallocated_buy = any(a["executable_amount"] in (None, "0.00") for a in evaluated_buy_actions)
    future_buy_sim = simulate_buy_cash(phased_flows) if cash_ready and has_unallocated_buy else None
    buy_budgets = {"one_time": remaining_one_time, "monthly": remaining_monthly}
    for action, (budget_source, timing_inputs) in zip(evaluated_buy_actions, buy_timing_inputs, strict=True):
        timing = resolve_buy_action_timing(
            **timing_inputs,
            end_day=end_day,
            cash_ready=cash_ready,
            cash_floor=cash_floor,
            cash_sim=future_buy_sim,
            today_executable=action["executable_amount"] not in (None, "0.00"),
            budget_cap=buy_budgets.get(budget_source),
        )
        action["timing"] = timing
        action["review_date"] = action["review_date"] or timing["earliest_review_date"]
        if timing["timing_status"] != "ready" and timing["note"] not in action["review_conditions"]:
            action["review_conditions"].append(timing["note"])

    phased_deltas: dict[str, Decimal] = {}
    for f in [*adjusted_recurring_flows, *phased_buy_extra_flows]:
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

    # 若今日 0 元但存在未来候选日窗口，按该未来候选日扣款复算对照方案
    future_buy_candidate = next(
        (
            act
            for act in evaluated_buy_actions
            if act["timing"]["timing_status"] == "future_review_channel_pending"
            and act["timing"].get("earliest_review_date")
            and (_d(act["timing"].get("future_cash_allowable")) or ZERO) > ZERO
        ),
        None,
    )
    if future_buy_candidate is not None and cash_ready:
        f_day = date.fromisoformat(future_buy_candidate["timing"]["earliest_review_date"])
        f_cash_cap = _d(future_buy_candidate["timing"]["future_cash_allowable"]) or ZERO
        f_plan_cap = _d(future_buy_candidate["planned_amount"]) or f_cash_cap
        f_daily_limit = _d(future_buy_candidate["channel_daily_limit"])
        f_amt = min(f_cash_cap, f_plan_cap)
        if f_daily_limit is not None:
            f_amt = min(f_amt, f_daily_limit)
        if f_amt > ZERO:
            future_flow = FlowEntry(
                day=f_day,
                direction="outflow",
                amount=f_amt,
                category="new_buy",
                label=f"{future_buy_candidate['fund_code']} 未来候选日试算扣款",
                fund_code=future_buy_candidate["fund_code"],
            )
            future_deltas = dict(phased_deltas)
            future_deltas[future_buy_candidate["fund_code"]] = (
                future_deltas.get(future_buy_candidate["fund_code"], ZERO) + f_amt
            )
            scenarios.append(
                _build_scenario_row(
                    key="future_candidate_window",
                    title=f"未来候选日试算（{f_day.isoformat()}）",
                    subtitle=(
                        f"今日暂不下单；按最早复核日 {f_day.isoformat()} 扣款参考额 {_format_yuan(f_amt)} 复算五情景余额，"
                        "实际金额待当日核实支付宝渠道额度。"
                    ),
                    flows=[*phased_flows, future_flow],
                    fund_deltas=future_deltas,
                    estimated_fees=None,
                )
            )
    elif (
        not evaluated_buy_actions
        and cash_ready
        and cash_ledger["earliest_action"]["status"] == "future_cash_window"
        and cash_ledger["earliest_action"].get("payment_deduction_date")
    ):
        f_day = date.fromisoformat(cash_ledger["earliest_action"]["payment_deduction_date"])
        f_amt = _d(cash_ledger["earliest_action"].get("reference_safe_amount")) or ZERO
        if f_amt > ZERO:
            future_flow = FlowEntry(
                day=f_day,
                direction="outflow",
                amount=f_amt,
                category="new_buy",
                label="未来候选日安全现金试算扣款",
            )
            scenarios.append(
                _build_scenario_row(
                    key="future_candidate_window",
                    title=f"未来候选日试算（{f_day.isoformat()}）",
                    subtitle=(
                        f"今日安全余量为 0 元；按 {f_day.isoformat()} 扣款安全参考额 {_format_yuan(f_amt)} 复算该日至期末五情景余额，"
                        "具体标的与渠道额度届时再核。"
                    ),
                    flows=[*base_hold_flows, future_flow],
                    fund_deltas=dict(hold_deltas),
                    estimated_fees=None,
                )
            )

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

    # 8. 生成首屏大白话结论（<= 5 句）与首屏核心卡（无买入候选也给出完整资金底账）
    primary_buy = evaluated_buy_actions[0] if evaluated_buy_actions else None
    primary_sell = evaluated_sell_actions[0] if evaluated_sell_actions else None
    phased_cash = scenario_phased["cash"]
    ledger_max = cash_ledger.get("max_investable_now")
    ledger_monthly = cash_ledger.get("monthly_additional_capacity")
    ledger_earliest = cash_ledger.get("earliest_action") or {}
    ledger_scenarios = cash_ledger.get("scenarios") or {}
    ledger_runway = cash_ledger.get("monthly_runway")

    first_buy_val = _d(primary_buy["executable_amount"]) if primary_buy else None
    cash_after_first = (
        (starting_cash - first_buy_val)
        if (starting_cash is not None and first_buy_val is not None)
        else starting_cash
    )

    plain_summary: list[str] = []
    needs_verification = cash_ledger["capacity_status"] == "needs_verification"
    if cash_ready:
        cash_label = "现金与流水待核对，账面起点" if needs_verification else "已核对起点现金"
        plain_summary.append(
            f"{cash_label} {_format_yuan(starting_cash)}，保留底线 {_format_yuan(cash_floor)}。"
            f"真实持仓共 {len(fund_rows)} 只，账面合计 {_format_yuan(total_holdings_amount)}。"
        )
    elif reconciliation_gaps:
        plain_summary.append(f"请先核对操作日记与资金底账。{reconciliation_gaps[0]}")
    else:
        plain_summary.append(
            f"真实持仓共 {len(fund_rows)} 只，账面合计 {_format_yuan(total_holdings_amount)}；"
            "请先补齐起点现金与保留底线后再执行资金测算。"
        )

    if paused_recurring_codes and cash_ledger["capacity_status"] == "ready":
        plain_summary.append(
            f"先核对并暂停 {'、'.join(paused_recurring_codes)} 的后续定投，减少重复扣款占用现金。"
        )

    if needs_verification:
        plain_summary.append("额度仅供参考，先在资金底账核对当天余额和未清流水，再重新计算。")
    elif reconciliation_gaps:
        plain_summary.append("成交对账未完成，暂不能确认可用额度。")
    elif primary_buy:
        b_timing = primary_buy["timing"]
        if primary_buy["status"] == "executable":
            deadline_txt = f"，请在 {b_timing['submit_deadline']} 前提交" if b_timing.get("submit_deadline") else ""
            plain_summary.append(
                f"新钱首笔指向 {primary_buy['fund_name']}（{primary_buy['fund_code']}），"
                f"首笔最多 {_format_yuan(first_buy_val)}（受限于{'、'.join(primary_buy['limiting_factors'])}）"
                f"{deadline_txt}，首笔后立即可用约 {_format_yuan(cash_after_first)}。"
            )
        elif b_timing.get("earliest_review_date"):
            plain_summary.append(
                f"买入候选 {primary_buy['fund_name']}（{primary_buy['fund_code']}）今日暂不下单（{primary_buy['reasons'][0]}）；"
                f"最早复核日为 {b_timing['earliest_review_date']} 15:00 前，届时核实支付宝剩余额度后再定金额。"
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
    elif cash_ready and ledger_max and ledger_monthly:
        ea_text = (
            f"最早有安全余量交易日参考 {ledger_earliest['effective_trade_date']}（15:00 前）"
            if ledger_earliest.get("effective_trade_date")
            else str(ledger_earliest.get("reason", "测算期内暂无可动日")).rstrip("。")
        )
        plain_summary.append(
            f"底账一次性上限 {_format_yuan(_d(ledger_max['amount']))}，"
            f"本月追加上限 {_format_yuan(_d(ledger_monthly['amount']))}，"
            f"两者共用现金，合计上限 {_format_yuan(_d(cash_ledger['shared_cash_pool']['combined_total_cap']))}。{ea_text}。"
        )
    else:
        plain_summary.append("当前未配置新增买卖候选，请先补齐资金底线后查看可投额度与最早可动日。")

    if phased_cash:
        if evaluated_buy_actions:
            min_text = _format_yuan(_d(phased_cash["min_balance_before_pending"]))
            end_text = _format_yuan(_d(phased_cash["end_balance_after_pending"]))
            floor_word = "低于保留底线，需缩减投入" if phased_cash["breaches_floor"] else "守住保留底线"
            plain_summary.append(
                f"按分批买入方案推算，待到账赎回未到前最低现金为 {min_text}（{floor_word}），"
                f"期末预计余额 {end_text}（实际申赎均以支付宝页面为准）。"
            )
        elif ledger_scenarios:
            nm_s = ledger_scenarios["normal"]
            sd_s = ledger_scenarios["salary_delayed"]
            rd_s = ledger_scenarios["redemption_delayed"]
            cs_s = ledger_scenarios["combined_stress"]
            plain_summary.append(
                f"五情景压力测算：正常最低 {_format_yuan(_d(nm_s['min_balance']))}（{nm_s['min_date']}）、"
                f"仅工资晚到 {_format_yuan(_d(sd_s['min_balance']))}、仅赎回晚到 {_format_yuan(_d(rd_s['min_balance']))}、"
                f"组合压力最低 {_format_yuan(_d(cs_s['min_balance']))}"
                f"（{'跌破底线 ' + _format_yuan(_d(cs_s['floor_gap'])) if cs_s['breaches_floor'] else '守住保留线'}）。"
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

    if needs_verification:
        next_step_headline = "先核对当天余额和未清流水"
    elif reconciliation_gaps:
        next_step_headline = "先核对操作日记与资金底账"
    elif primary_buy and primary_buy["status"] == "executable":
        next_step_headline = f"买入 {primary_buy['fund_code']} 首笔 {primary_buy['executable_amount']} 元"
    elif paused_recurring_codes:
        next_step_headline = f"先停 {len(paused_recurring_codes)} 笔定投并核对条件"
    elif primary_buy:
        if primary_buy["timing"].get("earliest_review_date"):
            next_step_headline = f"待 {primary_buy['timing']['earliest_review_date']} 复核 {primary_buy['fund_code']}"
        else:
            next_step_headline = f"核对 {primary_buy['fund_code']} 买入条件"
    elif primary_sell:
        next_step_headline = f"核对 {primary_sell['fund_code']} 可卖份额与费率"
    elif cash_ready and ledger_max:
        max_amt_dec = _d(ledger_max["amount"]) or ZERO
        if max_amt_dec > ZERO and ledger_earliest.get("effective_trade_date"):
            next_step_headline = "按今日决策核对规则与渠道限制"
        elif ledger_earliest.get("status") == "future_cash_window" and ledger_earliest.get("effective_trade_date"):
            next_step_headline = f"今日 0 元，最早 {ledger_earliest['effective_trade_date']} 见现金余量"
        else:
            next_step_headline = "当前无安全可投余量，暂不动"
    else:
        next_step_headline = "维持现状并核对资金条件"

    # 首屏最早可动日口径
    if primary_buy:
        pt = primary_buy["timing"]
        if pt.get("earliest_review_date"):
            hero_earliest_date = pt["earliest_review_date"]
            hero_earliest_label = "最早复核日（渠道额度待核）"
            hero_earliest_deadline = pt.get("submit_deadline")
        elif pt.get("effective_trade_date"):
            hero_earliest_date = pt["effective_trade_date"]
            hero_earliest_label = "最早可动交易日"
            hero_earliest_deadline = pt.get("submit_deadline")
        else:
            hero_earliest_date = None
            hero_earliest_label = "待核对"
            hero_earliest_deadline = None
    else:
        hero_earliest_date = ledger_earliest.get("effective_trade_date")
        hero_earliest_label = ledger_earliest.get("label") or "最早有安全余量的交易日参考"
        hero_earliest_deadline = ledger_earliest.get("submit_deadline")

    hero = {
        "starting_cash": _money(starting_cash),
        "cash_verified_at": profile.get("cash_verified_at"),
        "cash_floor": _money(cash_floor),
        "capacity_status": cash_ledger["capacity_status"],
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
        "max_investable_now": ledger_max["amount"] if ledger_max else None,
        "max_investable_limiting": ledger_max["limiting_factors"] if ledger_max else [],
        "monthly_additional_capacity": ledger_monthly["amount"] if ledger_monthly else None,
        "earliest_action_date": hero_earliest_date,
        "earliest_action_label": hero_earliest_label,
        "earliest_action_deadline": hero_earliest_deadline,
        "min_balance_before_pending": phased_cash["min_balance_before_pending"] if phased_cash else None,
        "min_balance_date": phased_cash["min_balance_date"] if phased_cash else None,
        "end_balance_after_pending": phased_cash["end_balance_after_pending"] if phased_cash else None,
        "end_balance_before_pending": phased_cash["end_balance_before_pending"] if phased_cash else None,
        "breaches_floor": phased_cash["breaches_floor"] if phased_cash else False,
        "combined_stress_min": phased_cash["combined_stress_min"] if phased_cash else None,
        "combined_stress_breaches_floor": phased_cash["combined_stress_breaches_floor"] if phased_cash else False,
        "redemption_delayed_min": phased_cash["redemption_delayed_min"] if phased_cash else None,
        "salary_delayed_only_min": phased_cash["salary_delayed_only_min"] if phased_cash else None,
        "pending_redemption_total": _money(pending_redemption_total),
        "hold_pre_salary_allowable": _money(hold_pre_salary_allowable),
        "runway_status_text": (
            (ledger_runway["with_configured_extra"] or ledger_runway["baseline_zero_extra"])["status_text"]
            if ledger_runway
            else None
        ),
    }

    return {
        "horizon": {
            "start_date": start_day.isoformat(),
            "end_date": end_day.isoformat(),
            "salary_delay_days": salary_delay_days,
            "redemption_delay_days": redemption_delay_days,
        },
        "plain_summary": plain_summary,
        "hero": hero,
        "cash_ledger": cash_ledger,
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
