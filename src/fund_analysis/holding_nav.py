"""确认金额基准的净值比例计算；不生成份额、成本或交易。"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Mapping, Sequence

CENT = Decimal("0.01")


def number(value: Any) -> Decimal:
    if isinstance(value, bool) or value in (None, ""):
        raise ValueError("净值或金额缺失")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("净值或金额无效") from exc
    if not result.is_finite():
        raise ValueError("净值或金额必须有限")
    return result


def money(value: Decimal) -> str:
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def nav_return_pct(value: Any) -> Decimal | None:
    return None if value in (None, "", "--") else number(value)


def validate_nav_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """保留官方原始行；拒绝重复日期、非法单位净值和非有限涨幅。"""
    result = []
    seen = set()
    for item in rows:
        row = dict(item)
        day = date.fromisoformat(str(row["FSRQ"])).isoformat()
        if day in seen or number(row.get("DWJZ")) <= 0:
            raise ValueError(f"{day}: 重复日期或无效单位净值")
        nav_return_pct(row.get("JZZZL"))
        if row.get("LJJZ") not in (None, "", "--"):
            number(row["LJJZ"])
        seen.add(day)
        result.append(row)
    return sorted(result, key=lambda row: row["FSRQ"])


def calculate_nav_updates(
    baseline: Mapping[str, Any], rows: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], str | None]:
    rows = validate_nav_rows(rows)
    start = str(baseline["nav_date"])
    rows = [row for row in rows if row["FSRQ"] >= start]
    if not rows or rows[0]["FSRQ"] != start:
        return [], "baseline_nav_missing"
    base_nav = number(baseline["nav"])
    if number(rows[0]["DWJZ"]) != base_nav:
        return [], "baseline_nav_revised"
    amount = number(baseline["amount"])
    profit = number(baseline["holding_profit"]) if baseline["holding_profit"] is not None else None
    updates = []
    for previous, row in zip(rows, rows[1:]):
        nav, prev_nav = number(row["DWJZ"]), number(previous["DWJZ"])
        # 分红/拆分会改变单位净值与金额的关系，必须重新确认基准。
        if row.get("FHSP"):
            return updates, "distribution_or_split"
        accumulated = [item.get("LJJZ") for item in (previous, row)]
        if all(value not in (None, "", "--") for value in accumulated):
            if abs((number(accumulated[1]) - nav) - (number(accumulated[0]) - prev_nav)) > Decimal("0.0002"):
                return updates, "distribution_or_split"
        rate = nav_return_pct(row.get("JZZZL"))
        if rate is not None and abs((nav / prev_nav - 1) * 100 - rate) > Decimal("0.05"):
            return updates, "nav_return_mismatch"
        current = amount * nav / base_nav
        updates.append({
            "nav_date": row["FSRQ"], "nav": str(nav),
            "previous_nav_date": previous["FSRQ"], "previous_nav": str(prev_nav),
            "amount": money(current),
            "daily_profit": money(amount * (nav - prev_nav) / base_nav),
            "holding_profit": money(profit + current - amount) if profit is not None else None,
            "return_pct": str(rate) if rate is not None else None,
        })
    return updates, None
