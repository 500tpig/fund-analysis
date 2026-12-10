"""Reconcile confirmed transactions against immutable decision snapshots."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable
from decimal import Decimal

from ..fund_data import FundDataFetchError
from ..holding_nav import calculate_nav_updates, validate_nav_rows
from .cash_ledger import ZERO, d_val, money_str
from .reconciliation import redemption_net


def _trade(row, first_day):
    day = row.get("nav_date")
    fee = d_val(row.get("fee"))
    shares = d_val(row.get("shares"))
    confirmed_nav = d_val(row.get("confirmed_nav"))
    buy = row["side"] == "buy"
    amount = d_val(row.get("paid_amount")) if buy else redemption_net(row)
    if not day or day < first_day or fee is None or not shares or not confirmed_nav or amount is None:
        return None
    return (day, row["code"], shares if buy else -shares, -amount if buy else amount, confirmed_nav)


def _actual_cash_min(daily, operations, snapshot_ids):
    if not daily or not operations:
        return None
    paid, received = defaultdict(Decimal), defaultdict(Decimal)
    recurring = defaultdict(Decimal)
    replaced_events = {row["cash_event_id"] for row in operations if row.get("cash_event_id")}
    for row in operations:
        if row["id"] in snapshot_ids:
            return None
        if row["side"] == "buy":
            day = row.get("applied_on")
            amount = d_val(row.get("paid_amount"))
            if not day or not daily[0]["date"] <= day <= daily[-1]["date"] or amount is None:
                return None
            paid[day] += amount
            if row.get("recurring_plan_id"):
                recurring[(day, row["recurring_plan_id"])] += amount
        elif row.get("received_on"):
            amount = redemption_net(row)
            if row["received_on"] < daily[0]["date"] or amount is None:
                return None
            received[row["received_on"]] += amount

    offset = ZERO
    minimum = None
    for row in daily:
        day = row["date"]
        replacement = sum((min(d_val(event["amount"]) or ZERO, recurring[(day, event["event_id"])])
                           for event in row["events"] if event["category"] == "recurring" and event.get("event_id")), ZERO)
        replaced_outflow = sum(
            (d_val(event["amount"]) or ZERO for event in row["events"]
             if event.get("event_id") in replaced_events and event.get("direction") == "outflow"),
            ZERO,
        )
        replaced_inflow = sum(
            (d_val(event["amount"]) or ZERO for event in row["events"]
             if event.get("event_id") in replaced_events and event.get("direction") == "inflow"),
            ZERO,
        )
        offset += replacement + replaced_outflow - paid[day]
        low = Decimal(row["intraday_min_balance"]) + offset
        minimum = low if minimum is None else min(minimum, low)
        offset += received[day] - replaced_inflow
    return money_str(minimum)


def build_tracking(*, report, action, operations, today: str, load_history: Callable):
    selected = (report or {}).get(action) if report else None
    timing = (selected or {}).get("timing") or {}
    cash = (report or {}).get("cash") or {}
    normal = (cash.get("scenarios") or {}).get("normal") or {}
    basis = (report or {}).get("tracking_basis")
    comparison_kind = "hold" if (selected or {}).get("status") == "wait" else (selected or {}).get("kind")
    forecast = (((report or {}).get("comparisons") or {}).get(comparison_kind) or {}).get("cash") or {}
    fees = [d_val(row.get("fee")) for row in operations]
    total_fees = sum(fees, ZERO) if all(fee is not None for fee in fees) else None
    suggested_fee = d_val((selected or {}).get("fee"))
    suggested_amount = d_val((selected or {}).get("amount"))
    sell = (selected or {}).get("kind") == "sell"
    actual_amounts = [d_val(row.get("redemption_gross") if sell else row.get("paid_amount"))
                      for row in operations if (row["side"] == "sell") == sell]
    first_day = report["as_of"][:10] if report else (operations[0].get("nav_date") or today)
    receipt_fields = (
        "id", "name", "code", "side", "voucher_ref", "requested_amount", "redemption_gross",
        "paid_amount", "received_amount", "fee", "confirmed_nav", "shares", "applied_on", "nav_date",
        "confirmed_on", "received_on", "execution", "reason",
    )
    result = {
        "report_id": report["id"] if report else None,
        "as_of": report["as_of"] if report else None,
        "scope": "portfolio" if report else "transaction",
        "suggestion": selected,
        "operations": [{field: row.get(field) for field in receipt_fields} for row in operations],
        "operation_count": len(operations),
        "total_fees": money_str(total_fees),
        "fee_difference": money_str(total_fees - suggested_fee)
        if operations and total_fees is not None and suggested_fee is not None else None,
        "amount_difference": money_str(sum(actual_amounts, ZERO) - suggested_amount)
        if operations and len(actual_amounts) == len(operations) and all(amount is not None for amount in actual_amounts)
        and suggested_amount is not None else None,
        "cash_minimum": {
            "hold": normal.get("min_balance"),
            "suggested": forecast.get("min") or forecast.get("normal_min") or forecast.get("min_balance"),
            "actual": _actual_cash_min(normal.get("daily"), operations, set((basis or {}).get("journal_ids", []))),
        },
        "from_date": first_day,
        "through_date": None,
        "valuation_points": 0,
        "results": {},
        "gaps": [],
    }
    gaps = result["gaps"]
    if report and not basis:
        gaps.append("这份历史建议没有保留复算所需的完整期初快照")
        return result

    trade_day = timing.get("effective_trade_date")
    proposed = None
    if selected and selected.get("kind") in {"buy", "batch", "monthly", "sell"} and selected.get("status") == "action":
        amount, fee = d_val(selected.get("amount")), d_val(selected.get("fee"))
        if not trade_day or not amount or fee is None:
            gaps.append("建议的交易净值日、金额或费用待核对")
        elif selected["kind"] == "sell":
            shares = d_val(selected.get("shares"))
            if shares:
                proposed = (trade_day, selected["fund_code"], -shares, fee)
            else:
                gaps.append("建议的赎回份额待核对")
        else:
            proposed = (trade_day, selected["fund_code"], amount, fee)

    actual = [_trade(row, first_day) for row in operations]
    if any(item is None for item in actual):
        gaps.append("部分成交缺净值日期、确认净值、费用、份额或净额，实际收益待核对")
    actual_ready = bool(actual) and all(item is not None for item in actual)
    actual_trades = actual if actual_ready else []
    starting_cash = d_val(basis["starting_cash"]) if basis else ZERO
    positions = basis["positions"] if basis else []
    if report and starting_cash is None:
        gaps.append("建议快照没有已核对的现金起点")
        return result

    if not report:
        if not actual_ready:
            return result
        day, code, shares, net, nav = actual_trades[0]
        if shares > ZERO:
            starting_cash = -net
        else:
            positions = [{"code": code, "amount": str(-shares * nav), "shares": str(-shares), "nav_date": day}]
    codes = {item["code"] for item in positions} | {trade[1] for trade in actual_trades}
    if proposed:
        codes.add(proposed[1])
    if not codes:
        return result
    starts = [first_day, *(item["nav_date"] for item in positions if item.get("nav_date") and not d_val(item.get("shares")))]
    if any(not item.get("nav_date") and not d_val(item.get("shares")) for item in positions):
        gaps.append("部分期初持仓缺官方净值基准和份额")
        return result
    code_needed_start: dict[str, str] = {code: first_day for code in codes}
    for item in positions:
        if item.get("nav_date") and not d_val(item.get("shares")):
            code_needed_start[item["code"]] = min(code_needed_start[item["code"]], item["nav_date"])
    history = load_history(codes, min(starts), today)
    trade_days = defaultdict(set)
    if proposed:
        trade_days[proposed[1]].add(proposed[0])
    for trade in actual_trades:
        trade_days[trade[1]].add(trade[0])
    prices = {}
    for code in sorted(codes):
        try:
            rows = validate_nav_rows(history.get(code) or [])
        except (KeyError, TypeError, ValueError, FundDataFetchError):
            rows = []
        if not rows:
            gaps.append(f"{code} 官方净值尚未可得")
            continue
        needed_from = code_needed_start[code]
        anchor_idx = 0
        for idx, row in enumerate(rows):
            if row["FSRQ"] <= needed_from:
                anchor_idx = idx
            else:
                break
        scoped_rows = rows[anchor_idx:]
        anchor = scoped_rows[0]
        verified, reason = calculate_nav_updates(
            {"nav_date": anchor["FSRQ"], "nav": anchor["DWJZ"], "amount": "1", "holding_profit": None}, scoped_rows
        )
        prices[code] = {anchor["FSRQ"]: Decimal(str(anchor["DWJZ"])),
                        **{item["nav_date"]: Decimal(item["nav"]) for item in verified}}
        if reason:
            gaps.append(f"{code} 官方净值序列在分红、拆分或净值不连续处中止")
        if trade_days[code] - prices[code].keys():
            gaps.append(f"{code} 对应成交日的官方净值待核对")
    if prices.keys() != codes:
        return result

    units = defaultdict(Decimal)
    opening_fallback = starting_cash
    for item in positions:
        amount = Decimal(str(item["amount"]))
        nav = prices[item["code"]].get(item.get("nav_date"))
        shares = amount / nav if nav else d_val(item.get("shares"))
        if not shares:
            gaps.append(f"{item['code']} 期初份额无法复算")
            return result
        units[item["code"]] += shares
        opening_fallback += amount

    suggested_ready = bool(selected and selected.get("status") == "wait")
    suggested = []
    if proposed:
        day, code, number, fee = proposed
        nav = prices[code].get(day)
        if nav:
            suggested_ready = True
            suggested = [(day, code, number, -number * nav - fee, nav)] if selected["kind"] == "sell" else [
                (day, code, (number - fee) / nav, -number, nav)
            ]
    for day, code, _, _, nav in actual_trades:
        if prices[code].get(day) != nav:
            actual_ready = False
            gaps.append(f"{code} {day} 凭证净值尚未与官方净值匹配")

    through = min(max(values) for values in prices.values())
    days = sorted({day for series in prices.values() for day in series if first_day <= day <= through})
    if not days:
        gaps.append("尚无覆盖比较期间的官方净值")
        return result
    result.update(through_date=through, valuation_points=len(days))

    cases = {"hold": []}
    if suggested_ready and (not suggested or suggested[0][0] <= through):
        cases["suggested"] = suggested
    if actual_ready and all(trade[0] <= through for trade in actual_trades):
        cases["actual"] = actual_trades
    prices_at = {}
    for code, values in prices.items():
        dates = list(values)
        indices = (bisect_right(dates, day) - 1 for day in days)
        prices_at[code] = dict(zip(days, (values[dates[index]] if index >= 0 else None for index in indices)))

    # 统一按观察期首日价格重估期初组合市值，避免决策日前延迟净值涨跌串入跟踪收益。
    start_day = days[0]
    if report and all(prices_at[code][start_day] is not None for code, count in units.items() if count):
        opening = starting_cash + sum(
            (count * prices_at[code][start_day] for code, count in units.items() if count),
            ZERO,
        )
    else:
        opening = opening_fallback
    if opening <= ZERO:
        return result

    for name, trades in cases.items():
        case_units = units.copy()
        case_cash = starting_cash
        peak, drawdown = opening, ZERO
        remaining = iter(sorted(trades))
        trade = next(remaining, None)
        valid = True
        cash_shortage = False
        for day in days:
            while trade and trade[0] <= day:
                _, code, change, cash_change, _ = trade
                case_units[code] += change
                case_cash += cash_change
                trade = next(remaining, None)
            if case_cash < ZERO:
                valid = False
                cash_shortage = True
                break
            if any(count < ZERO or (count and prices_at[code][day] is None) for code, count in case_units.items()):
                valid = False
                break
            equity = case_cash + sum((count * prices_at[code][day] for code, count in case_units.items() if count), ZERO)
            peak = max(peak, equity)
            drawdown = max(drawdown, (peak - equity) / peak)
        if not valid:
            gaps.append("实际买入金额超出快照期初现金，无法复算组合收益" if cash_shortage else "成交份额或起始净值超出快照可复算范围")
            continue
        result["results"][name] = {"profit": money_str(equity - opening),
                                    "return_pct": money_str(100 * (equity / opening - 1)),
                                    "drawdown_pct": money_str(100 * drawdown)}

    return result
