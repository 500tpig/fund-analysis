"""Build a point-in-time explanation snapshot from the isolated read-only data sources."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..market_linkage import build_row_market_linkage
from ..market_quotes import build_market_quotes_payload
from ..nav_status import resolve_nav_status
from ..simulation.rules import SHANGHAI, FundRule, load_rule
from ..simulation.service import PENDING_STATUSES, SimulationError, SimulationService
from ..simulation.store import utc_text
from ..today_profit import assess_estimate_basis
from ..web.api_payloads import estimate_failures_from_runs, snapshot_failures_from_runs
from .candidates import NewsFact, build_candidate_plan

TOPICS = {
    "pending": "为什么还有待确认",
    "coverage": "部分覆盖怎么读",
    "drawdown": "回撤怎么理解",
}
LESSONS = {
    "pending": ("净值日与确认日", "净值日决定使用哪天的价格，确认日决定份额何时入账。",
                "教学示例 · 周一申请并以周一净值计价，周三才确认份额。"),
    "coverage": ("部分覆盖", "覆盖只统计已取得可用数值的持仓，缺失部分保留未知。",
                 "教学示例 · 三只基金中两只有可用估值，小计只包括这两只。"),
    "drawdown": ("回撤", "回撤衡量资产从历史高点下降的比例，需要完整资产和可比高点。",
                 "教学示例 · 资产从 100 元的高点降到 90 元，回撤为 10%。"),
}
ISSUES = {
    "calendar_unknown": "交易日历未覆盖，下一净值日或到账日待核实。",
    "nav_missing": "应披露净值尚未取得，保留最近已知净值日。",
    "nav_conflict": "同一净值日的记录互相冲突，模拟估值缺失。",
    "rule_conflict": "模拟规则版本冲突。",
    "rule_incomplete": "缺少可用的模拟规则。",
    "official_nav_conflict": "同一净值日的官方行情与模拟净值样例不同，两条记录均可查阅。",
    "official_nav_pending": "下一净值待披露，保留最近取得的官方净值。",
    "official_nav_unavailable": "最新官方净值或披露规则待核实。",
    "official_nav_failed": "官方净值采集失败，已有净值按此前披露记录显示。",
    "estimate_missing": "缺少可用的盘中估值。",
    "estimate_source_failed": "盘中估值采集失败，已有报价按历史参考显示。",
    "estimate_basis": "盘中估值的收益归属或前值待核实，仅供参考。",
    "market_unknown": "缺少已核验的行情关联。",
    "market_quality": "关联行情缺失、陈旧或交易时段未知。",
    "fx_contribution": "缺少实际币种敞口、对冲与底层权重，精确汇率和指数贡献未知。",
    "attribution": "缺少当期底层持仓和新闻证据，具体涨跌原因未知。",
    "drawdown": "完整资产或可用的历史高点不足，回撤未知。",
}


def time_of(value: str | None) -> datetime | None:
    if not value or len(value) <= 10:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=SHANGHAI)


def available(row: dict, as_of: datetime, *fields: str) -> bool:
    times = [time_of(row.get(field)) for field in fields]
    return all(stamp is not None and stamp <= as_of for stamp in times)


def quote_is_available(row: dict, as_of: datetime) -> bool:
    if not available(row, as_of, "fetched_at", "updated_at"):
        return False
    if row["quoted_at"] == row["trade_date"] and row["trade_date"]:
        # EOD providers mark the date without claiming an intraday time.
        return date.fromisoformat(row["trade_date"]) <= as_of.astimezone(SHANGHAI).date()
    return available(row, as_of, "quoted_at")


def signature(snapshot: dict) -> str:
    content = {k: v for k, v in snapshot.items() if k not in {"as_of", "valid_until"}}
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def build_snapshot(
    simulation: SimulationService, quotes_db: Path, account_id: str, code: str | None,
    as_of: datetime, *, news: tuple[NewsFact, ...] | None = None,
) -> dict[str, Any]:
    cutoff = utc_text(as_of)
    local = as_of.astimezone(SHANGHAI)
    today = local.date()
    expires = [as_of + timedelta(minutes=30),
               datetime.combine(today + timedelta(days=1), time.min, SHANGHAI)]
    facts: dict[str, dict] = {}
    evidence: dict[str, dict] = {}
    gaps: dict[str, dict] = {}
    relations: dict[str, dict] = {}
    rule_refs: dict[str, tuple[FundRule, str]] = {}

    def source(label, ref, obtained_at, status, *, url=None, **details):
        item_id = f"e{len(evidence) + 1}"
        if url:
            parts = urlsplit(url)
            if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username:
                url = None
        evidence[item_id] = {
            "source": label, "record": ref, "obtained_at": obtained_at, "status": status,
            "url": url, "details": {k: v for k, v in details.items() if v is not None},
        }
        return item_id

    def fact(metric, label, value, unit, basis, refs, *, day=None, coverage=None, fund=None):
        fact_id = f"f{len(facts) + 1}"
        facts[fact_id] = {
            "metric": metric, "fund_code": fund, "label": label,
            "value": str(value) if value is not None else None, "unit": unit,
            "basis": basis, "date": day, "coverage": coverage, "evidence_ids": list(refs),
        }
        return fact_id

    def gap(reason, refs=(), *, fund=None, detail=None):
        gap_id = f"g{len(gaps) + 1}"
        gaps[gap_id] = {"reason": reason, "label": ISSUES[reason], "code": fund,
                        "detail": detail, "evidence_ids": list(refs)}
        return gap_id

    def relation(topic, text, refs, gap_ids=()):
        if refs:
            relations[f"r{len(relations) + 1}"] = {
                "topic": topic, "text": text, "evidence_ids": list(dict.fromkeys(refs)),
                "gap_ids": list(gap_ids),
            }

    with simulation.store.read(readonly=True) as sim, closing(
        sqlite3.connect(f"{quotes_db.as_uri()}?mode=ro", uri=True)
    ) as quotes:
        quotes.row_factory = sqlite3.Row
        quotes.execute("BEGIN")
        # The ledger's live projections are not a historical replay.
        if sim.execute(
            """SELECT 1 FROM ledger_events WHERE account_id = ? AND recorded_at > ?
            UNION ALL SELECT 1 FROM orders WHERE account_id = ? AND submitted_at > ?
            UNION ALL SELECT 1 FROM order_events e JOIN orders o ON e.order_id = o.id
                WHERE o.account_id = ? AND e.occurred_at > ?
            UNION ALL SELECT 1 FROM valuations WHERE account_id = ? AND observed_at > ? LIMIT 1""",
            (account_id, cutoff, account_id, cutoff, account_id, cutoff, account_id, cutoff),
        ).fetchone():
            raise SimulationError("snapshot_unavailable", "账本已更新，请重新分析", status=409)
        account = simulation._account_view(sim, account_id, as_of)
        if account["created_at"] > cutoff:
            raise SimulationError("account_not_found", "未找到模拟账户", status=404)
        positions = [p for p in simulation._positions_view(sim, account_id, as_of)
                     if code is None or p["code"] == code]
        if code is not None and not positions:
            raise SimulationError("position_not_found", "未找到该模拟持仓", status=404)
        codes = [item["code"] for item in positions]
        nav_rows = {
            c: sim.execute(
                """SELECT id, nav_date, value, source, source_url, published_at, observed_at
                FROM snapshots WHERE code = ? AND kind = 'nav' AND available_at <= ?
                AND nav_date = (SELECT MAX(nav_date) FROM snapshots
                    WHERE code = ? AND kind = 'nav' AND available_at <= ?)
                ORDER BY available_at, id""", (c, cutoff, c, cutoff),
            ).fetchall() for c in codes
        }
        ledger = sim.execute(
            """SELECT MIN(id) AS first_id, MAX(id) AS last_id, COUNT(*) AS count,
                MAX(recorded_at) AS recorded_at FROM ledger_events WHERE account_id = ?""",
            (account_id,),
        ).fetchone()
        orders = [dict(row) for row in sim.execute(
            """SELECT id, code, status, payment_due_at AS payment_at, submitted_at,
              (SELECT MAX(occurred_at) FROM order_events WHERE order_id = orders.id) AS status_at
            FROM orders WHERE account_id = ? AND submitted_at <= ? ORDER BY submitted_at, id""",
            (account_id, cutoff),
        ) if row["status"] in PENDING_STATUSES and (code is None or row["code"] == code)]
        peak_refs = sim.execute(
            """SELECT id, observed_at, total FROM valuations WHERE account_id = ? AND
                observed_at <= ? AND quality = 'complete' ORDER BY total * 1 DESC, observed_at LIMIT 1""",
            (account_id, cutoff),
        ).fetchone()
        rules = {}
        for item in positions:
            rule_id = item["rule_id"]
            if rule_id:
                rule = sim.execute(
                    "SELECT imported_at, record_json FROM rule_versions WHERE id = ?", (rule_id,)
                ).fetchone()
                if rule["imported_at"] > cutoff:
                    raise SimulationError("snapshot_unavailable", "规则已更新，请重新分析", status=409)
                rules[item["code"]] = rule

        def read_funds(table):
            if not codes:
                return {}
            marks = ", ".join("?" for _ in codes)
            return {r["code"]: dict(r) for r in quotes.execute(
                f"SELECT * FROM {table} WHERE code IN ({marks})", codes
            )}

        official = read_funds("fund_market_snapshots")
        estimates = read_funds("fund_intraday_estimates")
        profiles = read_funds("fund_valuation_profiles")
        runs = []
        seen = set()
        for row in quotes.execute(
            """SELECT id, job_type, completed_at, evidence_json FROM data_source_runs
            WHERE job_type IN ('market_quote', 'fund_market_snapshot', 'fund_intraday_estimate')
            ORDER BY julianday(completed_at) DESC, id DESC"""
        ):
            if row["job_type"] not in seen and available(dict(row), as_of, "completed_at"):
                runs.append(dict(row))
                seen.add(row["job_type"])
        symbols = {
            symbol for c in codes
            for symbol in (build_row_market_linkage({"code": c}, {}) or {}).get("filter_symbols", [])
        }
        # Some verified EOD-only components are omitted from the page's quick filters.
        symbols.update(q["symbol"] for c in codes
                       for q in (build_row_market_linkage({"code": c}, {}) or {}).get("components", []))
        quote_rows = [row for symbol in sorted(symbols) if (entry := quotes.execute(
            """SELECT symbol, last_price, previous_close, change_value, change_pct, trade_date,
                quoted_at, fetched_at, updated_at, source, source_url
                FROM market_quote_snapshots WHERE symbol = ?""", (symbol,),
        ).fetchone()) is not None and quote_is_available((row := dict(entry)), as_of)]

    quotes_by_symbol = {q["symbol"]: q for q in
                        build_market_quotes_payload(quote_rows, runs, now=as_of)["items"]
                        if q["symbol"] in symbols}
    failed_nav = snapshot_failures_from_runs(runs)
    failed_estimate = estimate_failures_from_runs(runs)
    ledger_id = source(
        "模拟账本", "ledger_events", ledger["recorded_at"], "recorded",
        **{"事件起始 ID": ledger["first_id"], "事件末尾 ID": ledger["last_id"], "事件数": ledger["count"]},
    )
    nav_ids: dict[str, list[str]] = {}
    for item in positions:
        c = item["code"]
        state = "conflict" if any(x["reason"] == "nav_conflict" for x in item["issues"]) else (
            "stale" if any(x["reason"] == "nav_missing" for x in item["issues"]) else "ok"
        )
        nav_ids[c] = [source(row["source"], f"snapshots/{row['id']}", row["observed_at"], state,
                             url=row["source_url"],
                             **{"基金": c, "净值日": row["nav_date"], "单位净值": row["value"],
                                "披露时间": row["published_at"]}) for row in nav_rows[c]]
    priced = [item for item in positions if item["value"] is not None]
    count = len(positions)
    coverage = {"priced": len(priced), "total": count, "amount_ratio": "1" if
                len(priced) == count and any(Decimal(p["value"]) > 0 for p in priced) else None}
    all_nav_ids = [ref for refs in nav_ids.values() for ref in refs]
    day_range = account["nav_date_range"]
    nav_range = " 至 ".join(dict.fromkeys(d for d in day_range.values() if d)) or None
    if code is None:
        combined = [ledger_id, *all_nav_ids]
        fact("assets", "模拟总资产", account["balances"]["total"], "元", "现金及应收加持仓模拟估值",
             combined, day=nav_range, coverage=coverage)
        fact("profit", "模拟累计盈亏", account["profit"], "元", "模拟总资产减初始资金",
             combined, day=nav_range, coverage=coverage)
        peak_id = source("模拟账户", "accounts/peak", peak_refs["observed_at"] if peak_refs else
                         account["created_at"], account["quality"], **{"历史高点": account["peak"],
                         "历史估值记录": f"valuations/{peak_refs['id']}" if peak_refs else None,
                         "初始资金": account["initial_cash"]})
        drawdown_id = fact("drawdown", "当前回撤", account["drawdown"], "比例", "完整估值相对可比历史高点的跌幅",
                           [*combined, peak_id], day=nav_range, coverage=coverage)
        if facts[drawdown_id]["value"] is None:
            gap("drawdown", [peak_id, *combined])
        relation("drawdown", "当前回撤使用完整资产与历史高点，覆盖不足时保留未知。", [peak_id])
        fact("available_cash", "可用现金", account["balances"]["available"], "元", "模拟账本可用现金余额", [ledger_id])
        fact("receivable_cash", "赎回应收", account["balances"]["receivable"], "元", "已确认、尚未到账的模拟赎回款",
             [ledger_id])

    if count and len(priced) < count:
        subtotal = sum((Decimal(p["value"]) for p in priced), Decimal(0)) if priced else None
        fact("priced_subtotal", "已估值持仓小计", subtotal, "元", "仅合计取得可用模拟净值的持仓",
             [ledger_id, *all_nav_ids], coverage=coverage)
        relation("coverage", "模拟持仓估值仅覆盖已取得可用净值的基金。缺失金额无法计入覆盖分母。",
                 [ledger_id, *all_nav_ids])
    order_id = source("模拟账本", "orders", max((o["status_at"] or o["submitted_at"] for o in orders), default=None),
                      "recorded", **{"订单记录": "、".join(o["id"] for o in orders) or None})
    pending = [o for o in orders if o["status"] != "awaiting_payment"]
    payments = [o for o in orders if o["status"] == "awaiting_payment"]
    fact("open_orders", "待处理订单", len(orders), "笔", "含待确认和待到账，沿用模拟账户待处理口径", [order_id])
    fact("pending_confirmation", "待确认", len(pending), "笔", "含已受理、待净值及待确认订单", [order_id])
    fact("pending_payment", "赎回待到账", len(payments), "笔", "确认完成且资金尚未入账", [order_id])
    for payment in payments:
        ref = source("模拟账本", f"orders/{payment['id']}", payment["status_at"] or payment["submitted_at"],
                     "awaiting_payment", **{"基金": payment["code"], "预计到账": payment["payment_at"]})
        fact("payment_due", f"{payment['code']} 预计到账", payment["payment_at"], "时间",
             "按订单锁定的模拟规则计算", [ref], fund=payment["code"])
    if orders:
        relation("pending", "受理、净值披露、份额确认和赎回到账是不同账本状态，按订单当前状态统计。", [order_id])

    for item in positions:
        c, label = item["code"], f"{item['code']} {item['name']}"
        refs = nav_ids[c]
        position_id = source(
            "模拟持仓", "lots / ledger_events", ledger["recorded_at"], "recorded",
            **{"基金": c, "持有份额": item["shares"], "成本": item["net_cost"],
               "账本证据": ledger_id},
        )
        fact("market_value", f"{label} · 模拟市值", item["value"], "元", "确认份额 × 模拟净值，按分取整",
             [position_id, *refs], day=item["nav_date"], fund=c, coverage={
                 "priced": int(item["value"] is not None), "total": 1,
                 "amount_ratio": "1" if item["value"] is not None and Decimal(item["value"]) > 0 else None,
             })
        fact("simulation_nav", f"{c} 模拟单位净值", item["nav"], "元/份", "模拟账本估值所用净值",
             refs or [position_id], day=item["nav_date"], fund=c)
        if code is None:
            total = account["balances"]["total"]
            weight = (Decimal(item["value"]) / Decimal(total)).quantize(Decimal("0.000001")) if (
                item["value"] is not None and total is not None and Decimal(total) > 0) else None
            fact("portfolio_weight", f"{c} 模拟仓位", weight, "比例", "以模拟账户总资产为分母",
                 [position_id, ledger_id, *all_nav_ids], day=item["nav_date"], fund=c)
        rule_ref = None
        rule = None
        row = rules.get(c)
        if row:
            record = json.loads(row["record_json"])
            body = record["body"]
            rule_ref = source("模拟规则", f"rule_versions/{record['id']}", row["imported_at"],
                              record["status"], **{"生效日": record["effective_from"],
                              "结束日": record["effective_to"], "当日限额": body["max_daily_buy"]})
            rule = load_rule(record) if item["rule_status"] == "verified" else None
            if rule:
                rule_refs[c] = (rule, rule_ref)
                if today.isoformat() in rule.closed_dates:
                    fact("subscription_status", f"{c} 模拟申购", "规则暂停", "", "按已核验的模拟规则与生效日", [rule_ref],
                         day=today.isoformat(), fund=c)
                limit = rule.max_daily_buy
                fact("daily_buy_limit", f"{c} 模拟日累计申购上限", limit if limit is not None else "无限额",
                     "元" if limit is not None else "", "适用模拟规则的日累计上限", [rule_ref],
                     day=today.isoformat(), fund=c)
        for issue in item["issues"]:
            gap(issue["reason"], [*refs, rule_ref or position_id], fund=c,
                detail=issue.get("expected_nav_date") or issue.get("detail"))

        profile = profiles.get(c, {})
        profile = profile if available(profile, as_of, "updated_at") else {}
        market_nav = official.get(c, {})
        market_nav = market_nav if available(market_nav, as_of, "fetched_at", "updated_at") else {}
        if (market_nav.get("nav_date") or "") > today.isoformat():
            market_nav = {}
        status = resolve_nav_status(
            metadata=profile, nav_date=market_nav.get("nav_date"), as_of=local,
            snapshot_failed=c in failed_nav,
        )
        official_urls = json.loads(market_nav.get("payload_json", "{}")).get("source_urls") or []
        nav_ref = source(market_nav.get("source") or "官方净值采集", f"fund_market_snapshots/{c}",
                         market_nav.get("fetched_at"), status.status,
                         url=official_urls[0] if official_urls else None,
                         **{"净值日": market_nav.get("nav_date"), "采集状态": status.reason,
                            "预计披露日": status.next_disclosure_date,
                            "目标净值日": status.target_nav_date})
        fact("official_nav", f"{c} 官方单位净值", market_nav.get("latest_nav"), "元/份",
             "官方披露行情，与模拟账本分开列示", [nav_ref], day=market_nav.get("nav_date"), fund=c)
        if status.status == "pending":
            gap("official_nav_pending", [nav_ref], fund=c, detail=status.next_disclosure_date)
        elif status.status == "source_failed":
            gap("official_nav_failed", [nav_ref], fund=c)
        elif status.status in {"overdue", "unknown_rule"} or market_nav.get("latest_nav") is None:
            gap("official_nav_unavailable", [nav_ref], fund=c)
        if market_nav.get("daily_return_pct") is not None:
            fact("official_return", f"{c} 官方净值涨跌", market_nav["daily_return_pct"], "%", "官方披露涨跌幅",
                 [nav_ref], day=market_nav.get("nav_date"), fund=c)
        if (item["nav"] is not None and market_nav.get("latest_nav") is not None
                and item["nav_date"] == market_nav.get("nav_date")
                and Decimal(item["nav"]) != Decimal(str(market_nav["latest_nav"]))):
            gap("official_nav_conflict", [nav_ref, *refs], fund=c)

        estimate = estimates.get(c, {})
        estimate = estimate if available(estimate, as_of, "estimated_at", "fetched_at", "updated_at") else {}
        if not estimate:
            gap("estimate_source_failed" if c in failed_estimate else "estimate_missing", fund=c)
        else:
            estimate_meta = profile
            # A fixture rule with an overseas open calendar also identifies a cross-market fund.
            if not estimate_meta and rule and any(cal != rule.working_calendar for cal in rule.open_calendars):
                estimate_meta = {"fund_type": "qdii"}
            basis = assess_estimate_basis(estimate, today=today, metadata=estimate_meta)
            attributable = basis["usable_for_inclusion"] and estimate["status"] == "available" and c not in failed_estimate
            est_ref = source(estimate["source"], f"fund_intraday_estimates/{c}", estimate["fetched_at"],
                             "attributable" if attributable else "reference", url=estimate["source_url"],
                             **{"报价时间": estimate["estimated_at"], "前值": estimate["previous_nav"],
                                "前值净值日": estimate["previous_nav_date"],
                                "估算单位净值": estimate["estimated_nav"],
                                "校验原因": "、".join(basis["reason_codes"]) or None})
            fact("intraday_return", f"{c} 盘中估值参考", estimate["estimated_return_pct"], "%",
                 "行情源估算，独立于模拟账本估值", [est_ref], day=basis["return_date"], fund=c)
            if not attributable:
                gap("estimate_source_failed" if c in failed_estimate else "estimate_basis", [est_ref], fund=c)
        linkage = build_row_market_linkage({"code": c, "nav_date": item["nav_date"]}, quotes_by_symbol)
        if not linkage or linkage["status"] == "unknown":
            gap("market_unknown", [nav_ref], fund=c)
            continue
        fx_items = [q for fx in linkage["fx_references"] for q in (fx["parity"], fx["spot"])]
        fx_refs = []
        market_refs = []
        for q in [*linkage["components"], *fx_items]:
            quote = quotes_by_symbol.get(q["symbol"], {})
            q_status = q["status"] if q["session_status"] != "unknown" else "calendar_or_session_unknown"
            quote_id = source(q["source"] or "行情快照", f"market_quote_snapshots/{q['symbol']}",
                              quote.get("fetched_at"), q_status, url=quote.get("source_url"),
                              **{"市场交易日": q["trade_date"], "报价时间": q["quoted_at"],
                                 "市场时段": q["session_label"], "币种": q["currency"],
                                 "前收": quote.get("previous_close"), "报价": q["last_price"],
                                 "归属": q.get("date_alignment", {}).get("label"),
                                 "关联依据": q.get("note")})
            if q["status"] == "fresh" and q["session_status"] == "trading":
                quoted_at = time_of(q["quoted_at"])
                if quoted_at is not None:
                    expires.append(quoted_at + timedelta(minutes=20))
            if q_status != "fresh":
                gap("market_quality", [quote_id], fund=c)
            fx = q in fx_items
            if fx:
                fx_refs.append(quote_id)
            else:
                market_refs.append(quote_id)
            fixing = q["quote_cadence"] == "daily_fixing"
            fact(q["symbol"], f"{c} · {q['name']}", q["last_price"] if fx else q["change_pct"],
                 "汇率" if fx else "%", ("每单位外币兑人民币中间价参考" if fixing else
                 "每单位外币兑离岸人民币参考") if fx else "已核验基准的原币行情涨跌",
                 [quote_id], day=q["trade_date"], fund=c)
        if fx_refs:
            gid = gap("fx_contribution", fx_refs, fund=c)
            if any(evidence[ref]["status"] == "fresh" for ref in market_refs):
                relation("market", f"{c} 同时关联外币基准和汇率参考，仍需核对折算时点及实际敞口。",
                         [*market_refs, *fx_refs], [gid])

    if count:
        gid = gap("attribution")
        if news is not None:
            gaps[gid]["label"] = "缺少当期底层持仓和因果证据，具体涨跌原因未知。"
    candidate_fields = {} if news is None else {
        "candidate_plan": build_candidate_plan(news, codes, rule_refs, as_of, source, expires),
    }
    return {
        "scope": {"code": code, "label": positions[0]["name"] if code else "模拟账户"},
        "fund_codes": codes,
        "as_of": cutoff, "valid_until": utc_text(min(expires)), "facts": facts,
        "evidence": evidence, "gaps": gaps, "relations": relations, "coverage": coverage,
        **candidate_fields,
    }
