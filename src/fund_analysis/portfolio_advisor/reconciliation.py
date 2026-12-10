"""Apply confirmed journal facts to a private funding snapshot without writing either ledger."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from .cash_ledger import ZERO, d_val, money_str, parse_verified_date


def redemption_net(row: dict[str, Any]) -> Decimal | None:
    net = d_val(row.get("received_amount"))
    gross, fee = d_val(row.get("redemption_gross")), d_val(row.get("fee"))
    return gross - fee if net is None and gross is not None and fee is not None else net


def reconcile_funding(profile: dict[str, Any], operations: list[dict[str, Any]], today: date) -> dict[str, Any]:
    start = profile.get("operations_start_on")
    day = today.isoformat()
    if not start or start > day:
        return profile

    events = {event["id"]: event for event in profile["cash_events"]}
    channels = {row["fund_code"]: dict(row) for row in profile["channel_conditions"]}
    plans = {row["id"]: dict(row) for row in profile["recurring_plans"]}
    verified = parse_verified_date(profile.get("cash_verified_at"))
    budget = {
        "one_time": d_val(profile["used_one_time_budget"]) or ZERO,
        "monthly": (d_val(profile["used_monthly_budget"]) or ZERO) if start[:7] == day[:7] else ZERO,
    }
    gaps: list[str] = []
    added_usage: dict[str, Decimal] = defaultdict(Decimal)
    covered_usage: dict[str, Decimal] = defaultdict(Decimal)
    replaced_pending: dict[str, Decimal] = defaultdict(Decimal)
    recurring_paid: dict[str, Decimal] = defaultdict(Decimal)
    confirmed_batches: dict[str, dict[tuple, str]] = defaultdict(dict)

    for row in operations:
        activity = row.get("applied_on") or row.get("confirmed_on") or row.get("nav_date")
        event_id = row.get("cash_event_id")
        prior = events.get(event_id)
        buy = row["side"] == "buy"
        confirmed = row.get("confirmed_on")
        code, oid = row["code"], row["id"]
        label = f"{code} 成交日记 #{oid}"
        if not activity:
            created_day = str(row.get("created_at") or "")[:10]
            if (created_day >= start or row.get("voucher_ref") or event_id
                    or row.get("decision_id") or (row.get("received_on") or "") >= start):
                gaps.append(f"{label} 须核对申请日或确认日")
            continue
        if (activity > day or (confirmed and confirmed > day)
                or (confirmed or activity) < start and (buy or not prior and (row.get("received_on") or "") < start)):
            continue
        if prior and (prior["category"] != ("pending_purchase" if buy else "pending_redemption")
                      or prior["direction"] != ("outflow" if buy else "inflow")
                      or prior.get("fund_code") not in (None, code) or prior.get("recurrence", "once") != "once"):
            gaps.append(f"{label} 的关联现金事件与成交不符")
            continue
        if not row.get("voucher_ref") or not confirmed:
            if activity >= start or prior or (not buy and (row.get("received_on") or "") >= start):
                gaps.append(f"{label} 须核对凭证号" if confirmed and confirmed <= day else f"{label} 须核对确认日和凭证号")
            elif confirmed and confirmed <= day:
                gaps.append(f"{label} 须核对凭证号")
            continue

        if buy:
            amount = d_val(row["paid_amount"])
            source = row.get("budget_source")
            if amount is None or not source or not row.get("applied_on"):
                gaps.append(f"{label} 须核对申购扣款日、实付额和预算归属")
                continue
            if source == "one_time" or source == "monthly" and activity[:7] == day[:7]:
                budget[source] += amount
            if source == "one_time":
                batch = (row["decision_id"], row["decision_action"]) if (
                    row.get("decision_id") and row.get("execution") in {"as_suggested", "partial"}
                ) else (oid,)
                confirmed_batches[code][batch] = max(confirmed, confirmed_batches[code].get(batch, ""))
            if prior and row.get("channel_pending_included"):
                replaced_pending[code] += d_val(prior["amount"]) or ZERO
            if activity == day:
                channel = channels.get(code)
                manual = d_val(channel.get("today_used_amount")) if channel else None
                flag = row.get("channel_usage_included") if channel and parse_verified_date(channel.get("verified_at")) == today else False
                if flag is None and manual:
                    gaps.append(f"{label} 须核对是否已计入今日渠道占额")
                elif flag:
                    covered_usage[code] += amount
                else:
                    added_usage[code] += amount
                if source == "recurring":
                    plan_id = row.get("recurring_plan_id")
                    active = [item for item in plans.values() if item["fund_code"] == code and item["status"] == "active"
                              and item.get("frequency") != "period_remaining"]
                    if plan_id and any(item["id"] == plan_id for item in active):
                        recurring_paid[plan_id] += amount
                    elif active:
                        gaps.append(f"{label} 须关联已扣款的定投计划")
            cash_day = activity
        else:
            amount = redemption_net(row)
            cash_day = row.get("received_on")
            if not cash_day or cash_day > day:
                if prior and prior.get("included_in_starting_cash"):
                    gaps.append(f"{label} 关联的现金事件已含在起点现金中，须核对实际到账日")
                    continue
                if amount is None and not prior:
                    gaps.append(f"{label} 须核对待到账净额")
                # 日期来自已登记的预期收款时，仅用于正常情景，压力情景仍按未到账测算。
                if amount is not None or prior:
                    if prior:
                        del events[event_id]
                    events[f"journal-{oid}"] = {
                        "id": f"journal-{oid}", "label": label, "direction": "inflow",
                        "category": "pending_redemption", "status": "pending_arrival",
                        "amount": money_str(amount if amount is not None else d_val(prior["amount"])),
                        "event_date": prior.get("event_date") if prior else None, "fund_code": code,
                        "included_in_starting_cash": False,
                    }
                continue
            if amount is None:
                gaps.append(f"{label} 须核对实际到账净额")
                continue

        if prior:
            del events[event_id]
        included = verified is not None and cash_day < verified.isoformat()
        if verified is not None and cash_day == verified.isoformat():
            checked = row.get("cash_in_starting_balance")
            if checked is None and prior and prior.get("included_in_starting_cash"):
                checked = True
            if checked is None:
                gaps.append(f"{label} 须核对现金起点是否已包含这笔收付")
            included = bool(checked)
        if amount > ZERO:
            events[f"journal-{oid}"] = {
                "id": f"journal-{oid}", "label": label, "direction": "outflow" if buy else "inflow",
                "category": "pending_purchase" if buy else "other", "status": "confirmed",
                "amount": money_str(amount), "event_date": day if not buy else cash_day,
                "fund_code": code, "included_in_starting_cash": included,
            }

    manual_recurring = defaultdict(Decimal)
    unmatched_recurring = defaultdict(Decimal)
    for plan in plans.values():
        occupied = d_val(plan.get("today_occupied_amount")) or ZERO
        manual_recurring[plan["fund_code"]] += occupied
        unmatched_recurring[plan["fund_code"]] += max(ZERO, occupied - recurring_paid[plan["id"]])
    for code in replaced_pending.keys() | added_usage.keys() | covered_usage.keys():
        channel = channels.get(code)
        if not channel:
            if replaced_pending[code]:
                gaps.append(f"{code} 须核对原渠道在途占额")
            continue
        pending = d_val(channel.get("in_transit_buy_amount")) or ZERO
        if replaced_pending[code] > pending:
            gaps.append(f"{code} 对账占额高于渠道在途汇总，须核对原记录")
        channel["in_transit_buy_amount"] = money_str(max(ZERO, pending - replaced_pending[code]))
        if not (added_usage[code] or covered_usage[code]):
            continue
        manual = (d_val(channel.get("today_used_amount")) or ZERO) if parse_verified_date(channel.get("verified_at")) == today else ZERO
        if covered_usage[code] > manual:
            gaps.append(f"{code} 凭证占额高于当日渠道汇总，须重新核对")
        if manual and not channel.get("today_used_included_in_starting_cash", True):
            residual = max(ZERO, manual - covered_usage[code] - manual_recurring[code])
            if residual:
                key = f"channel-journal-{code}"
                events[key] = {"id": key, "label": f"{code} 其余已占渠道额度", "direction": "outflow",
                               "category": "pending_purchase", "status": "confirmed", "amount": money_str(residual),
                               "event_date": day, "fund_code": code}
        channel["today_used_amount"] = money_str(max(manual, unmatched_recurring[code] + covered_usage[code]) + added_usage[code])
        channel["today_used_included_in_starting_cash"] = True
    for key, amount in recurring_paid.items():
        plan_occupied = d_val(plans[key].get("today_occupied_amount")) or ZERO
        # 仅当原手填占额已含在起点现金时，才继续跳过整笔占额；否则只跳过凭证已单独入账的部分，余量仍按定投计划扣减。
        if plans[key].get("today_included_in_starting_cash"):
            plans[key]["today_occupied_amount"] = money_str(max(amount, plan_occupied))
        else:
            plans[key]["today_occupied_amount"] = money_str(amount)
        plans[key]["today_included_in_starting_cash"] = True
    reconciled_batches: list[dict[str, Any]] = []
    for code, dates in confirmed_batches.items():
        channel = channels.get(code)
        if not channel:
            reconciled_batches.append({
                "fund_code": code,
                "confirmed_batch_count": len(dates),
                "last_batch_confirmed_date": max(dates.values()),
            })
            continue
        manual_date = channel.get("last_batch_confirmed_date") or ""
        if manual_date >= start:
            gaps.append(f"{code} 手填已确认批次仅保留接账日前记录")
        count = channel.get("confirmed_batch_count", 0) if manual_date < start else 0
        channel["confirmed_batch_count"] = count + len(dates)
        channel["last_batch_confirmed_date"] = max(dates.values())
        if channel.get("last_batch_status") != "in_transit" or (
            replaced_pending[code] and not d_val(channel.get("in_transit_buy_amount"))
        ):
            channel["last_batch_status"] = "confirmed"

    return {**profile, "used_one_time_budget": money_str(budget["one_time"]),
            "used_monthly_budget": money_str(budget["monthly"]), "cash_events": list(events.values()),
            "channel_conditions": list(channels.values()), "recurring_plans": list(plans.values()),
            "reconciled_batches": reconciled_batches, "reconciliation_gaps": gaps}
