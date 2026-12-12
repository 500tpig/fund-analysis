"""Generate and preflight real-account candidates under the active rule version."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

from ..trading_calendar import CALENDAR_CN_STOCK
from .cash_ledger import (
    CENT, ZERO, d_val, estimate_confirm_date, expand_recurring_flows, month_end,
    money_str, parse_verified_date, resolve_first_valid_trade_day, safe_next_trading_day,
)
from .decision_rules import RuleSettings
from .engine import evaluate_portfolio_plan

BUCKETS = {
    "us_broad_equity": "美股宽基", "overseas_tech_active_qdii": "主动／主题科技 QDII",
    "other_qdii": "其他 QDII", "qdii_total": "QDII 整体", "cn_bond": "境内债券",
    "gold": "黄金现货", "cn_equity": "A 股权益", "hk_equity": "港股主题",
    "unclassified": "待归类",
}
VERIFIED_DIRECTIONS = {
    "us_broad_equity": {"008401", "096001", "019305", "017641"},
    "overseas_tech_active_qdii": {
        "016702", "021842", "018036", "008254", "021277", "012922",
        "014002", "017731", "018147", "016665",
    },
    "cn_bond": {"004103", "021011", "007195", "007194"},
    "gold": {"008702", "008701"},
    "cn_equity": {"009860", "027138", "025422"},
    "hk_equity": {"014674"},
}
DIRECTION_BY_CODE = {
    code: direction for direction, codes in VERIFIED_DIRECTIONS.items() for code in codes
}
PARENT_CODES = {"096001": "008401", "008701": "008702", "007194": "007195", "017641": "019305"}
QDII_DIRECTIONS = {"us_broad_equity", "overseas_tech_active_qdii", "other_qdii"}


def holding_rows(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [row for row in snapshot["holdings_payload"]["rows"] if row.get("is_fund_asset", True)]


def weights_for_nav(snapshot: Mapping[str, Any]) -> dict[str, Decimal]:
    weights: dict[str, Decimal] = defaultdict(Decimal)
    for row in holding_rows(snapshot):
        amount = d_val(row.get("amount")) or ZERO
        if amount > 0:
            weights[row["code"]] += amount
    return dict(weights)


def classify(code: str, metadata: Mapping[str, Any], dossier: Mapping[str, Any]) -> tuple[str, bool]:
    if fixed := DIRECTION_BY_CODE.get(code):
        return fixed, fixed in QDII_DIRECTIONS
    basic = dossier.get("basic") or {}
    kind = str(metadata.get("fund_type") or "").lower()
    qdii = kind.startswith("qdii") or basic.get("is_qdii") is True
    direction = str(basic.get("direction_key") or "")
    if qdii:
        if direction == "us_sp500":
            return "us_broad_equity", True
        description = " ".join(str(basic.get(k) or "") for k in ("name", "benchmark_name"))
        sectors = (dossier.get("holdings_disclosure") or {}).get("top_industries") or []
        technology = sum(
            (d_val(row.get("weight_pct")) or ZERO for row in sectors
             if "信息技术" in str(row.get("name")) or str(row.get("name")).lower() == "information technology"),
            ZERO,
        )
        if direction == "us_nasdaq_tech" or any(t in description for t in ("科技", "成长", "纳斯达克")) or technology >= 40:
            return "overseas_tech_active_qdii", True
        return ("other_qdii" if sectors else "unclassified"), True
    if direction == "gold_spot" or kind == "gold":
        return "gold", False
    if direction in {"cn_short_bond", "cn_rate_bond"} or kind == "domestic_bond":
        return "cn_bond", False
    if direction == "hk_internet" or kind == "hk_connect":
        return "hk_equity", False
    if direction.startswith("cn_") or kind in {"domestic_equity", "domestic_hybrid", "domestic_index"}:
        return "cn_equity", False
    return "unclassified", bool(metadata.get("market") in {"US", "HK", "GLOBAL"})


def position_room(total: Decimal, investment: Decimal, limit: Decimal) -> Decimal:
    return max(ZERO, ((limit * total - investment) / (1 - limit)).quantize(CENT, rounding=ROUND_DOWN))


def review_month(day: date) -> date:
    end = month_end(day)
    return end if day < end else month_end(end + timedelta(days=1))


def verified_on(channel: Mapping[str, Any], day: date) -> bool:
    return parse_verified_date(channel.get("verified_at")) == day


def salary_received(events: Sequence[Mapping[str, Any]], day: date) -> bool:
    for event in events:
        if event.get("category") != "salary" or event.get("direction") != "inflow":
            continue
        if event.get("recurrence") == "monthly":
            settled = parse_verified_date(event.get("included_occurrence_date")) if event.get("included_in_starting_cash") else None
        else:
            settled = parse_verified_date(event.get("event_date")) if (
                event.get("status") == "confirmed" or event.get("included_in_starting_cash")
            ) else None
        if settled and settled.replace(day=1) == day.replace(day=1) and settled <= day:
            return True
    return False


def summarize_allocation(
    *,
    profile: Mapping[str, Any],
    snapshot: Mapping[str, Any],
    dossiers: Mapping[str, Any],
) -> dict[str, Any]:
    """Summarize current direction allocation using the same classification rules as evaluate_decision."""
    metadata = snapshot["metadata_by_code"]
    rows = holding_rows(snapshot)
    row_by_code = {row["code"]: row for row in rows}
    nav_weights = weights_for_nav(snapshot)
    channels = {row["fund_code"]: row for row in profile.get("channel_conditions") or []}
    buckets: dict[str, Decimal] = defaultdict(Decimal)
    pending = ZERO
    total = sum(nav_weights.values(), ZERO)
    exposure = dict(nav_weights)
    for code, channel in channels.items():
        in_transit = d_val(channel.get("in_transit_buy_amount")) or ZERO
        pending += in_transit
        if in_transit:
            exposure[code] = exposure.get(code, ZERO) + in_transit
    total += pending
    for code, amount in exposure.items():
        position = row_by_code.get(code) or {}
        bucket, qdii = classify(code, {
            "fund_type": position.get("fund_type"),
            "market": position.get("valuation_market"),
            **(metadata.get(code) or {}),
        }, dossiers.get(code) or {})
        buckets[bucket] += amount
        if qdii:
            buckets["qdii_total"] += amount
    return {
        "total": money_str(total),
        "pending": money_str(pending),
        "directions": {BUCKETS[key]: money_str(amount) for key, amount in buckets.items()},
    }


def evaluate_decision(
    *,
    rules: RuleSettings | None,
    profile: Mapping[str, Any],
    snapshot: Mapping[str, Any],
    public_bundle: Mapping[str, Any],
    dossiers: Mapping[str, Any],
    now: datetime,
) -> dict[str, Any]:
    from ..fund_dossier import build_peer_comparison, compute_portfolio_overlap

    day = now.date()
    active = rules
    rules = active or RuleSettings()
    discipline, strategy = rules.discipline, rules.strategy
    metadata = snapshot["metadata_by_code"]
    rows = holding_rows(snapshot)
    row_by_code = {row["code"]: row for row in rows}
    nav_weights = weights_for_nav(snapshot)
    channels = {row["fund_code"]: row for row in profile.get("channel_conditions") or []}
    products = {row["code"]: row for row in public_bundle["candidates"]}
    sibling_keys = dict(PARENT_CODES)
    for code, dossier in dossiers.items():
        sibling = ((dossier.get("share_class_comparison") or {}).get("sibling") or {}).get("code")
        if sibling and code not in PARENT_CODES and sibling not in PARENT_CODES:
            sibling_keys.update({code: min(code, sibling), sibling: min(code, sibling)})

    def identity(code: str) -> tuple[str, str, bool]:
        dossier = dossiers.get(code) or {}
        position = row_by_code.get(code) or {}
        bucket, qdii = classify(code, {
            "fund_type": position.get("fund_type"), "market": position.get("valuation_market"),
            **(metadata.get(code) or {}),
        }, dossier)
        return bucket, sibling_keys.get(code, code), qdii

    caps = {
        "overseas_tech_active_qdii": discipline.tech_qdii_pct / 100,
        "qdii_total": discipline.qdii_pct / 100,
        "cn_equity": discipline.cn_equity_pct / 100,
        "hk_equity": discipline.hk_theme_pct / 100,
    }
    funds = defaultdict(Decimal)
    buckets = defaultdict(Decimal)
    pending = ZERO
    total = sum(nav_weights.values(), ZERO)
    exposure = dict(nav_weights)
    for code, channel in channels.items():
        in_transit = d_val(channel.get("in_transit_buy_amount")) or ZERO
        pending += in_transit
        if in_transit:
            exposure[code] = exposure.get(code, ZERO) + in_transit
    total += pending
    for code, amount in exposure.items():
        bucket, parent, qdii = identity(code)
        funds[parent] += amount
        buckets[bucket] += amount
        if qdii:
            buckets["qdii_total"] += amount

    def constrained(code: str) -> list[tuple[str, Decimal, Decimal]]:
        bucket, parent, qdii = identity(code)
        entries = [("同基金份额合并上限", funds[parent], discipline.single_pct / 100)]
        if bucket in caps:
            entries.append((BUCKETS[bucket], buckets[bucket], caps[bucket]))
        if qdii:
            entries.append((BUCKETS["qdii_total"], buckets["qdii_total"], caps["qdii_total"]))
        return entries

    def excess(code: str) -> list[str]:
        return [label for label, value, limit in constrained(code) if value > total * limit]

    raw_plans = profile.get("recurring_plans") or []
    plans = [{**row, "suggested_action": "keep", "suggested_amount": None} for row in raw_plans]
    live_plans = [row for row in plans if row["status"] == "active"]
    pause_codes = sorted({row["fund_code"] for row in live_plans if excess(row["fund_code"])})
    cash_events = profile.get("cash_events") or []
    used = d_val(profile.get("used_one_time_budget")) or ZERO
    profile_budget = d_val(profile.get("one_time_budget"))
    one_time_limit = min(discipline.one_time_budget, profile_budget) if profile_budget is not None else discipline.one_time_budget
    trial_limit = min(one_time_limit, strategy.trial_budget)
    profile_monthly = d_val(profile.get("monthly_extra_budget"))
    monthly_limit = min(discipline.monthly_budget, strategy.monthly_extra)
    if profile_monthly is not None:
        monthly_limit = min(monthly_limit, profile_monthly)
    base_profile = {
        **profile,
        "cash_floor": str(discipline.cash_floor) if active else profile.get("cash_floor"),
        "one_time_budget": str(trial_limit),
        "used_one_time_budget": str(used + pending),
        "monthly_extra_budget": str(monthly_limit),
        "recurring_plans": plans,
        "action_intents": [],
    }

    def preview(intents: Sequence[dict[str, Any]] = (), **overrides: Any) -> dict[str, Any]:
        return evaluate_portfolio_plan(
            profile={**base_profile, "action_intents": list(intents), **overrides},
            main_snapshot=snapshot, public_bundle=public_bundle,
            model_views=None, model_status="rule", model_error=None, as_of=now,
        )

    base = preview()
    ledger = base["cash_ledger"]
    safe_cash = d_val((ledger.get("shared_cash_pool") or {}).get("stress_safe_cash_allowable"))
    earliest_cash_date = (ledger.get("earliest_action") or {}).get("effective_trade_date")
    choices: list[dict[str, Any]] = []
    unregistered_missing: set[int] = set()

    def result(status: str, kind: str, reason: str, code: str | None = None,
               review: date | str | None = None, *,
               unregistered_channel_gap: bool = False, **details: Any) -> dict[str, Any]:
        fund = products.get(code) or row_by_code.get(code) or {}
        channel = channels.get(code) or {}
        share_class = channel.get("share_class") or fund.get("share_class")
        if not share_class and fund.get("name") and fund["name"][-1:] in {"A", "C", "E", "I"}:
            share_class = fund["name"][-1]
        record = {
            "status": status, "kind": kind, "reason": reason, "fund_code": code,
            "fund_name": fund.get("name"), "share_class": share_class,
            "review_date": str(review or day), **details,
        }
        choices.append(record)
        if unregistered_channel_gap:
            unregistered_missing.add(id(record))
        return record

    cash_ready = active is not None and ledger["capacity_status"] == "ready" and not profile.get("reconciliation_gaps")
    ready_for_candidates = cash_ready and total > ZERO
    if not active:
        result("missing_data", "rule", "先在组合分析确认首版规则。")
    elif profile.get("reconciliation_gaps"):
        result("missing_data", "reconciliation", "；".join(profile["reconciliation_gaps"]))
    elif not cash_ready:
        reasons = [gap["label"] for gap in base["gaps"]
                   if gap["code"] in {"cash_verified_at_missing", "cash_verified_stale"}]
        overdue = next((gap for gap in base["gaps"]
                        if gap["code"] in {"overdue_outflow_unreconciled", "overdue_inflow_pending"}), None)
        if overdue:
            reasons.append(f"请到「持仓 → 组合分析 → 资金底账」核对旧流水。{overdue['label']}")
        result("missing_data", "cash", "".join(reasons) or "先核对可用现金和未清流水。")
    elif total <= ZERO:
        result("missing_data", "holdings", "先录入当前持仓，再按仓位比例计算决策。")
    paused = None
    if pause_codes and ready_for_candidates:
        paused = result("action", "pause", "先在支付宝暂停已超限基金的后续定投。现金测算仍保留原扣款。",
                        codes=pause_codes)
    holds = result("wait", "hold", "维持现有持仓，到下次月末复查时再看。", review=review_month(day))
    candidate_previews: dict[str, Any] = {}

    def timing_for(code: str) -> tuple[str, str, date | None, dict[str, Any]]:
        channel = channels.get(code) or {}
        timing = resolve_first_valid_trade_day(now, closed_dates=set(channel.get("closed_dates") or []))
        trade = timing["effective_trade_date"]
        confirmation = estimate_confirm_date(trade, is_qdii=identity(code)[2])
        if timing["calendar_status"] == "calendar_unverified" or confirmation["status"] == "calendar_unverified":
            return "missing_data", "有效交易日或预计确认日超出已核实的日历。", trade, confirmation
        if not timing["is_today"]:
            return "wait", timing["reason"], trade, confirmation
        return "action", "", trade, confirmation

    wait_for_market = resolve_first_valid_trade_day(now)

    pending_redemptions = [
        e for e in cash_events
        if (e.get("category") == "pending_redemption" or e.get("status") == "pending_arrival")
        and e.get("direction") == "inflow"
        and e.get("status") != "confirmed"
        and not e.get("included_in_starting_cash")
    ]
    sell_codes = sorted(
        (code for code in nav_weights if excess(code)),
        key=lambda code: (-nav_weights[code], code),
    )
    sell_choice = None
    for code in sell_codes if ready_for_candidates else []:
        channel = channels.get(code) or {}
        shares = d_val(channel.get("zero_fee_sellable_shares"))
        age = channel.get("shares_fee_age_status")
        if pending_redemptions:
            later = max((e.get("event_date") or day.isoformat() for e in pending_redemptions))
            result("wait", "sell", "等前一笔赎回实际到账并核对。", code, max(later, day.isoformat()))
            break
        status, reason, trade, _ = timing_for(code)
        if status != "action":
            result(status, "sell", reason, code, trade)
            continue
        if verified_on(channel, day) and age in {"holding_under_7d", "fee_tier_nonzero"}:
            result("wait", "sell", "等渠道份额满零费期后复核。", code,
                   channel.get("earliest_zero_fee_date") or review_month(day))
            continue
        nav = d_val(channel.get("estimated_unit_nav") or row_by_code[code].get("latest_nav"))
        if (not verified_on(channel, day) or age != "verified_zero_fee" or not shares or not nav
                or d_val(channel.get("redemption_fee_rate")) != ZERO or not channel.get("redemption_settlement_note")):
            result("missing_data", "sell", "核对支付宝零费老份额、赎回费率和到账说明。", code,
                   unregistered_channel_gap=code not in channels)
            continue
        shares_to_sell = (shares / 3).quantize(Decimal(".0001"), rounding=ROUND_DOWN)
        gross = (shares_to_sell * nav).quantize(CENT, rounding=ROUND_DOWN)
        if gross <= ZERO or gross > nav_weights[code]:
            result("missing_data", "sell", "可卖份额与持仓市值无法核对。", code)
            continue
        sell_channels = [
            {**item, "sellable_shares": str(shares), "estimated_unit_nav": str(nav)}
            if item["fund_code"] == code else item for item in channels.values()
        ]
        review = preview([{"id": "rule-sell", "side": "sell", "fund_code": code,
                           "planned_amount": str(gross), "is_qdii": identity(code)[2]}],
                         channel_conditions=sell_channels)
        order = review["actions"]["sell"][0]
        candidate_previews["sell"] = review["scenarios"][-1]
        bucket, parent, qdii = identity(code)
        remaining_total = total - gross
        other_over = [
            BUCKETS[key] for key, limit in caps.items()
            if (buckets[key] - (gross if key == bucket or key == "qdii_total" and qdii else ZERO)) > remaining_total * limit
            and buckets[key] <= total * limit
        ]
        other_over.extend(
            f"{key} 同基金份额合计" for key, value in funds.items() if key != parent
            and value > remaining_total * discipline.single_pct / 100
            and value <= total * discipline.single_pct / 100
        )
        sell_reason = f"{'、'.join(excess(code))}已超限，减持约三分之一已核对的零费老份额。到账后再复核下一笔。"
        sell_choice = result("action", "sell", sell_reason,
                             code, amount=order["estimated_gross_amount"], shares=str(shares_to_sell),
                             fee=order["estimated_fee"], net=order["estimated_net_proceeds"], timing=order["timing"],
                             after_over_limit=other_over)
        break

    confirmed = [
        (code, ch) for code, ch in channels.items()
        if ch.get("confirmed_batch_count") and ch.get("last_batch_confirmed_date")
    ] + [
        (item["fund_code"], item) for item in (profile.get("reconciled_batches") or [])
        if item.get("confirmed_batch_count") and item.get("last_batch_confirmed_date")
    ]
    count = sum(ch["confirmed_batch_count"] for _, ch in confirmed)
    latest = max(confirmed, key=lambda kv: kv[1]["last_batch_confirmed_date"], default=None)
    batch_day = day
    if latest:
        batch_day = date.fromisoformat(latest[1]["last_batch_confirmed_date"])
        for _ in range(strategy.batch_gap):
            if batch_day is None:
                break
            batch_day, _ = safe_next_trading_day(
                CALENDAR_CN_STOCK, batch_day, closed_dates=set(latest[1].get("closed_dates") or []),
            )
    remaining_one_time = max(ZERO, trial_limit - (used + pending))
    used_monthly = d_val(profile.get("used_monthly_budget")) or ZERO
    remaining_monthly = max(ZERO, monthly_limit - used_monthly)

    def buy_candidate(code: str, kind: str) -> dict[str, Any]:
        channel = channels.get(code) or {}
        bucket = identity(code)[0]
        current_plans = [plan for plan in live_plans if plan["fund_code"] == code]
        if bucket == "unclassified" or buckets["unclassified"] > ZERO:
            return result("missing_data", kind, "先核对持仓和候选基金的方向归类。", code)
        if bucket == "cn_equity" and not strategy.allow_cn_buy:
            return result("wait", kind, "当前策略暂缓新增 A 股权益。", code, review_month(day))
        status, reason, trade, confirmation = timing_for(code)
        if status != "action":
            return result(status, kind, reason, code, trade)
        tomorrow = safe_next_trading_day(CALENDAR_CN_STOCK, day, closed_dates=set(channel.get("closed_dates") or []))[0]
        if any(ch.get("last_batch_status") == "in_transit" for ch in channels.values()) or pending:
            return result("wait", kind, "核对申购在途金额与前笔确认后再提交。", code, tomorrow)
        if kind == "batch":
            if used > ZERO and not count:
                return result("missing_data", kind, "先核对已用预算对应的已确认大额批数和确认日。", code)
            if batch_day is None:
                return result("missing_data", kind, "批次间隔跨入未核实的交易日历。", code)
            if batch_day > day:
                return result("wait", kind, "等待前笔确认后满约定的基金开放日。", code, batch_day)
            if count >= 2 and not salary_received(cash_events, day):
                return result("wait", kind, "等当月工资实际到账后再复核。", code,
                              max(day, day.replace(day=min(25, month_end(day).day))))
        if kind == "buy" and current_plans:
            return result("wait", kind, "保留已安排的定投，复核扣款后再提交额外申购。", code, tomorrow)
        if dossier := dossiers.get(code):
            overlap = compute_portfolio_overlap(target_dossier=dossier, holding_rows=rows,
                                                holding_dossiers=dossiers, metadata_by_code=metadata)
            other_overlap = [item for item in overlap["matches"]
                             if item["level"] == "high" and identity(item["code"])[1] != identity(code)[1]]
            if other_overlap:
                return result("wait", kind, "与其他持仓重叠较高，待复核方向配置。", code, review_month(day),
                              comparison=overlap["overall_label"])
        limits = {
            label: position_room(total, amount, limit) for label, amount, limit in constrained(code)
        }
        goal = strategy.batch_target if kind == "batch" else monthly_limit if kind == "monthly" else strategy.recurring_daily
        scheduled = ZERO
        if kind == "buy":
            through = month_end(day)
            scheduled = sum((flow.amount for plan in live_plans for flow in expand_recurring_flows(
                plan, start_day=day.replace(day=1), end_day=through,
                closed_dates=set((channels.get(plan["fund_code"]) or {}).get("closed_dates") or []),
                amount_override=None, gaps=[],
            )[0]), ZERO)
            limits["月度定投额度"] = max(ZERO, strategy.monthly_recurring - scheduled)
        capped = min(goal, *limits.values())
        min_floor = strategy.batch_min if kind == "batch" else ZERO
        if capped <= ZERO or (min_floor > ZERO and capped < min_floor):
            return result("wait", kind, "仓位或定投额度不足以执行本笔，等下次配置或额度复查。", code, review_month(day),
                          limits={key: str(value) for key, value in limits.items()})
        replace_today = bool(current_plans) and all(
            not (d_val(plan.get("today_occupied_amount")) or ZERO) for plan in current_plans
        ) and not (d_val(channel.get("today_used_amount")) or ZERO)
        budget_left = remaining_one_time if kind == "batch" else remaining_monthly if kind == "monthly" else None
        if budget_left is not None and (budget_left <= ZERO or (min_floor > ZERO and budget_left < min_floor)):
            return result("wait", kind, "本期可用预算不足以执行本笔，等下期预算复查。", code, review_month(day),
                          limits={key: str(value) for key, value in limits.items()})
        if (not (replace_today and kind == "batch")
                and safe_cash is not None
                and (safe_cash <= ZERO or (min_floor > ZERO and safe_cash < min_floor))):
            return result("wait", kind,
                          "五情景安全现金余量为 0，当前仅保留在现金保留线以上。" if safe_cash <= ZERO
                          else "五情景安全现金余量低于大额起投线，暂保留在现金保留线以上。",
                          code, earliest_cash_date or tomorrow or review_month(day),
                          limits={key: str(value) for key, value in limits.items()})
        if (not channel or not verified_on(channel, day) or d_val(channel.get("purchase_fee_rate")) is None
                or not d_val(channel.get("min_purchase_amount"))
                or channel.get("daily_limit") is None and not channel.get("limit_verified_unlimited")):
            return result("missing_data", kind, "先核对支付宝今日申购费、起购额和剩余额度。", code,
                          unregistered_channel_gap=code not in channels)
        if not channel.get("open_for_subscription", True):
            return result("wait", kind, "等基金恢复申购，在下个交易日复核渠道状态。", code,
                          safe_next_trading_day(CALENDAR_CN_STOCK, day)[0] or day + timedelta(days=1))
        required = max(d_val(channel["min_purchase_amount"]) or ZERO, min_floor)
        if capped < required:
            return result("wait", kind, "仓位或定投额度不足以执行本笔，等下次配置或额度复查。", code, review_month(day),
                          limits={key: str(value) for key, value in limits.items()})
        check = preview([{
            "id": "rule-buy", "side": "buy", "fund_code": code, "planned_amount": str(capped),
            "budget_source": {"batch": "one_time", "monthly": "monthly", "buy": "recurring_switch"}[kind],
            "replace_recurring_today": replace_today and kind == "batch",
            "is_qdii": identity(code)[2],
        }])
        order = check["actions"]["buy"][0]
        amount = d_val(order["executable_amount"]) or ZERO
        if order["status"] != "executable" or amount < required:
            later = (order.get("timing") or {}).get("earliest_review_date")
            if (d_val(order["cash_floor_allowable"]) or ZERO) < required:
                later = earliest_cash_date or later
            return result("wait", kind, "；".join(order["reasons"]) if amount <= ZERO else "本笔剩余额度低于大额起投线。",
                          code, later or tomorrow or review_month(day), limits={key: str(value) for key, value in limits.items()})
        fee_rate = d_val(channel["purchase_fee_rate"]) or ZERO
        fee = amount - amount / (1 + fee_rate)
        candidate_previews[kind] = {**check["scenarios"][1], "estimated_fees": money_str(fee)}
        binding = [label for label, room in limits.items() if room == amount and amount < goal]
        binding.extend(label for label in order["limiting_factors"] if label != "计划金额")
        explanation = f"{BUCKETS[bucket]}低于目标区间下沿，优先补这一方向。"
        if binding:
            explanation += f"首笔受{'、'.join(dict.fromkeys(binding))}限制。"
        comparison = None
        if dossier:
            comparison = build_peer_comparison(target_dossier=dossier, holding_codes=set(row_by_code),
                                               available_dossiers=dossiers)
        recurring_note = None
        if kind == "buy" and tomorrow and tomorrow <= month_end(day):
            prospective = {
                "id": "rule-recurring-preview", "fund_code": code, "fund_name": products[code]["name"],
                "amount": str(amount), "frequency": "daily_trading", "calendar": CALENDAR_CN_STOCK,
                "start_date": tomorrow.isoformat(), "end_date": month_end(day).isoformat(), "status": "active",
            }
            proposed_flows, _ = expand_recurring_flows(
                prospective, start_day=tomorrow, end_day=month_end(day), amount_override=None,
                closed_dates=set(channel.get("closed_dates") or []), gaps=[],
            )
            recurring_amount = amount + sum((flow.amount for flow in proposed_flows), ZERO)
            if (scheduled + recurring_amount <= strategy.monthly_recurring
                    and recurring_amount <= min(limits[label] for label, _, _ in constrained(code))):
                recurring_preview = preview([{
                    "id": "rule-recurring-first", "side": "buy", "fund_code": code,
                    "planned_amount": str(amount), "budget_source": "recurring_switch",
                    "is_qdii": identity(code)[2],
                }], recurring_plans=[*plans, prospective])
                recurring_first = recurring_preview["actions"]["buy"][0]
                runway = recurring_preview["cash_ledger"].get("monthly_runway") or {}
                baseline = runway.get("baseline_zero_extra") or {}
                if (recurring_first["status"] == "executable" and d_val(recurring_first["executable_amount"]) == amount
                        and baseline.get("breaches_floor") is False):
                    candidate_previews["recurring"] = {
                        **recurring_preview["scenarios"][1], "title": "小额定投至月末", "key": "recurring",
                        "estimated_fees": money_str(fee),
                    }
                    recurring_note = (
                        f"本次核对后可试行每个基金开放日 {amount} 元，至 {month_end(day)} 复查。"
                        "如渠道额度、待确认扣款或仓位有变化，先重新计算。"
                    )
        return result("action", kind, explanation, code, amount=str(amount), fee=money_str(fee),
                      purchase_min=str(required),
                      limits={**{key: str(value) for key, value in limits.items()},
                              "五情景现金余量": order["cash_floor_allowable"], "渠道尚余": order["channel_remaining"],
                              "本期剩余预算": order["remaining_budget"]},
                      timing={**order["timing"], "estimated_confirm_date": confirmation["date"],
                              "estimated_confirm_note": confirmation["note"]},
                      comparison=comparison, recurring_note=recurring_note,
                      evidence_ids=products[code].get("evidence_ids") or [])

    # The fixed public catalog supplies candidates, never a model or a private manual intent.
    batches: list[dict[str, Any]] = []
    monthlies: list[dict[str, Any]] = []
    small = None
    if ready_for_candidates:
        underweight_codes = [
            code for code in ("008401", "096001", "008702", "007195", "027138")
            if code in products
            and (bucket := identity(code)[0]) in strategy.targets
            and not (bucket == "cn_equity" and not strategy.allow_cn_buy)
            and buckets[bucket] / total * 100 < strategy.targets[bucket][0]
        ]
        for code in underweight_codes:
            candidate = buy_candidate(code, "batch")
            batches.append(candidate)
            if candidate["status"] == "action":
                break
        if "008401" in underweight_codes:
            small = buy_candidate("008401", "buy")
        if remaining_monthly > ZERO:
            for code in underweight_codes:
                candidate = buy_candidate(code, "monthly")
                monthlies.append(candidate)
                if candidate["status"] == "action":
                    break
    batch = next((item for item in batches if item["status"] == "action"), None)
    small_action = small if small and small["status"] == "action" else None
    monthly_action = next((item for item in monthlies if item["status"] == "action"), None)
    if not ready_for_candidates:
        primary = choices[0]
    elif not paused and wait_for_market["calendar_status"] == "calendar_unverified":
        primary = result("missing_data", "calendar", wait_for_market["reason"])
    elif not paused and not wait_for_market["is_today"]:
        primary = result("wait", "calendar", wait_for_market["reason"], review=wait_for_market["effective_trade_date"])
    else:
        primary = (
            paused or sell_choice or batch or small_action or monthly_action
            or next(
                (item for item in choices
                 if item["status"] == "missing_data" and id(item) not in unregistered_missing),
                None,
            )
            or next((item for item in choices if item is not holds and item["status"] == "wait"), None)
            or next((item for item in choices if item["status"] == "missing_data"), holds)
        )
    if paused:
        adjustment = preview(recurring_plans=[
            {**plan, "status": "paused"} if plan["fund_code"] in pause_codes else plan for plan in plans
        ])
        candidate_previews["pause"] = adjustment["scenarios"][0]
    baseline_cash = base["scenarios"][0]["cash"] or {}
    selected_cash = (candidate_previews.get(primary["kind"]) or {}).get("cash") or baseline_cash
    stress_cash = baseline_cash if primary is paused else selected_cash
    other = next((item for item in batches if item.get("fund_code") != primary.get("fund_code")), None)
    partial_answer = "先完成首项，再按渠道占额、实际现金和在途状态复算余下动作。"
    if primary.get("purchase_min"):
        partial = ((d_val(primary.get("amount")) or ZERO) / 2).quantize(CENT, rounding=ROUND_DOWN)
        partial_answer = (
            f"只动首笔一半时，{primary['fund_code']} 可试算 {partial} 元，其余留在现金。"
            if partial >= Decimal(primary["purchase_min"])
            else f"首笔减半为 {partial} 元，低于本项下限。可复核小额方案及当日可用额度。"
        )
    evidence_ids = {
        eid for item in base["markets"] for eid in item.get("evidence_ids", [])
    } | set(primary.get("evidence_ids", []))
    market_links = []
    for row in rows:
        linkage = row.get("market_linkage") or {}
        for item in linkage.get("components") or []:
            if item.get("quoted_at") and item.get("trade_date"):
                market_links.append({
                    "code": row["code"], "symbol": item["symbol"], "name": item["name"],
                    "trade_date": item["trade_date"], "quoted_at": item["quoted_at"], "reason": item["note"],
                })
    return {
        "status": primary["status"], "primary": primary,
        "companion": small_action if primary is paused else None,
        "candidates": [item if item is primary else {
            "status": item["status"], "kind": item["kind"], "fund_code": item["fund_code"],
            "fund_name": item["fund_name"], "reason": item["reason"], "review_date": item["review_date"],
        } for item in choices],
        "cash": ledger, "comparisons": {"hold": base["scenarios"][0], **candidate_previews},
        "holdings": [{"code": row["code"], "name": row["name"], "nav_date": row.get("nav_date"),
                      "amount": row.get("amount"), "direction": BUCKETS[identity(row["code"])[0]]} for row in rows],
        "allocation": {"total": money_str(total), "pending": money_str(pending),
                       "directions": {BUCKETS[key]: money_str(amount) for key, amount in buckets.items()}},
        "markets": base["markets"],
        "market_links": market_links,
        "evidence": {key: value for key, value in public_bundle["evidence"].items() if key in evidence_ids},
        "answers": {
            "salary": f"工资晚到、赎回未到时，最低现金约 {stress_cash['combined_stress_min']} 元。"
                      if stress_cash.get("combined_stress_min") is not None else "现金核对后才能复算最低余额。",
            "alternative": f"{other['fund_code']} · {other['reason']}" if other else
                           (f"首项优先处理现有超限方向。{small['fund_code']} 已另核对为小额候选。" if primary is paused and small
                            else "按方向缺口、重叠及渠道条件比较。当前快照只找到一项满足这些条件的首项。"
                            if primary["status"] == "action"
                            else "如需今日继续操作，可另核对其他未登记候选的支付宝渠道条件。"
                            if primary["status"] == "wait" and unregistered_missing
                            else "先补齐当前缺口，再比较投资方向及渠道条件。"),
            "partial": partial_answer,
        },
    }
