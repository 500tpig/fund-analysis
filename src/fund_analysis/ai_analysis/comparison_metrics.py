"""Pair daily observations before calculating comparison metrics."""

from __future__ import annotations

import json
from contextlib import closing
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from ..simulation.rules import SHANGHAI, local_datetime
from ..simulation.store import utc_text
from .comparison import END, FUND, Comparison


def comparison_view(experiment: Comparison) -> dict:
    now = experiment.clock()
    accounts = {}
    closes = {}
    for side, service, account_id in (
        ("fixed", experiment.fixed, experiment.fixed_id), ("ai", experiment.ai, experiment.ai_id),
    ):
        with service.store.read(readonly=True) as conn:
            accounts[side] = service._account_view(conn, account_id, now)
            rows = conn.execute(
                """SELECT * FROM valuations WHERE account_id = ? AND kind = 'daily_close' AND observed_at <= ?
                ORDER BY kind_date""", (account_id, utc_text(now)),
            )
            closes[side] = {row["kind_date"]: dict(row) for row in rows}
    paired = []
    close_nav_date = None
    with experiment.fixed.store.read(readonly=True) as fixed, experiment.ai.store.read(readonly=True) as ai:
        for day, left in closes["fixed"].items():
            right = closes["ai"].get(day)
            if not right or left["observed_at"] != right["observed_at"]:
                continue
            if left["quality"] != "complete" or right["quality"] != "complete":
                continue
            stamp = datetime.fromisoformat(left["observed_at"])
            fixed_basis, _ = experiment._basis(experiment.fixed, fixed, stamp)
            ai_basis, _ = experiment._basis(experiment.ai, ai, stamp)
            if fixed_basis and experiment._same_basis(fixed_basis, ai_basis):
                paired.append(day)
                close_nav_date = fixed_basis["nav"]["date"]

    with closing(experiment.analysis.connect()) as conn:
        runs = [dict(row) for row in conn.execute(
            """SELECT c.day, c.order_id, c.snapshot, r.status, c.disposition, r.result,
                r.finished_at, r.signature, r.model, r.config
            FROM comparison_cycles c JOIN requests r ON r.id = c.request_id
            WHERE r.account_id = ? ORDER BY c.day DESC""", (experiment.ai_id,),
        )]
    for row in runs:
        snapshot = json.loads(row.pop("snapshot") or "null")
        row["proposal"] = json.loads(row.pop("result") or "null")
        row["evidence"] = {} if snapshot is None else snapshot["model_input"]["evidence"]
        row["news"] = {} if snapshot is None else snapshot["news"]
        row["as_of"] = None if snapshot is None else snapshot["model_input"]["as_of"]
        row["valid_until"] = None if snapshot is None else snapshot["valid_until"]
        if row["status"] == "pending" and now >= local_datetime(date.fromisoformat(row["day"]), END):
            row["status"] = "interrupted"
        if row["order_id"]:
            order = experiment.ai.order_detail(row["order_id"])
            row["order_status"] = order["status"]
            row["order_reason"] = order["reason_detail"] or order["blocked_reason"]
        else:
            row["order_status"] = row["order_reason"] = None

    metrics = {}
    for side, service, account_id in (
        ("fixed", experiment.fixed, experiment.fixed_id), ("ai", experiment.ai, experiment.ai_id),
    ):
        series = [closes[side][day] for day in paired]
        principal = Decimal(accounts[side]["initial_cash"])
        end_at = series[-1]["observed_at"] if series else experiment.started_at
        with service.store.read(readonly=True) as conn:
            orders = conn.execute(
                "SELECT * FROM orders WHERE account_id = ? AND submitted_at <= ?", (account_id, end_at),
            ).fetchall()
            fees = conn.execute(
                "SELECT fee FROM ledger_events WHERE account_id = ? AND recorded_at <= ?", (account_id, end_at),
            )
            total_fees = sum((Decimal(row["fee"]) for row in fees), Decimal(0))
            fixed_runs = conn.execute(
                """SELECT CASE WHEN i.status = 'accepted' THEN 'accepted' ELSE r.reason_code END AS status
                FROM runs r LEFT JOIN run_items i ON r.id = i.run_id
                WHERE r.account_id = ? AND r.cycle_date <= ?""",
                (account_id, paired[-1] if paired else ""),
            ).fetchall()
        trades = [order for order in orders if order["confirmed_at"] and order["confirmed_at"] <= end_at]
        volumes = sum((Decimal(row["net_amount"] if row["side"] == "buy" else row["gross_amount"])
                       for row in trades), Decimal(0))
        peak, drawdown = principal, Decimal(0)
        values = [Decimal(row["total"]) for row in series]
        for total in values:
            peak = max(peak, total)
            drawdown = max(drawdown, (peak - total) / peak)
        average = sum(values) / len(values) if values else Decimal(0)
        cash = (Decimal(series[-1]["available"]) + Decimal(series[-1]["frozen"])) if series else Decimal(0)
        statuses = ([row["status"] for row in fixed_runs] if side == "fixed" else
                    [row["disposition"] or row["status"] for row in runs if paired and row["day"] <= paired[-1]])
        metrics[side] = {
            "account": accounts[side], "total": str(values[-1]) if values else None,
            "return_rate": f"{values[-1] / principal - 1:.6f}" if values else None,
            "cash_ratio": f"{cash / values[-1]:.6f}" if values and values[-1] > 0 else None,
            "max_drawdown": f"{drawdown:.6f}" if values else None,
            "turnover": f"{volumes / average:.6f}" if average > 0 else None, "fees": str(total_fees),
            "run_count": len(statuses),
            "skip_count": sum(status not in {"completed", "partial", "accepted", "hold", "observe"}
                              for status in statuses),
            "orders": len(orders), "confirmed": len(trades),
        }

    # Days end at the prior close slot while today's close is still pending.
    last = now.astimezone(SHANGHAI).date()
    if now < local_datetime(last, time(23, 30)):
        last -= timedelta(days=1)
    first = datetime.fromisoformat(experiment.started_at).astimezone(SHANGHAI).date()
    return {
        "id": experiment.id, "fund_code": FUND, "started_at": experiment.started_at,
        "through": paired[-1] if paired else None, "close_nav_date": close_nav_date, "paired_days": len(paired),
        "expected_days": max(0, (last - first).days + 1),
        "fixed": metrics["fixed"], "ai": metrics["ai"], "runs": runs[:30],
        "budget": experiment.analysis.budget(),
    }
