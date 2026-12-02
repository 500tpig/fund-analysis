"""Offline stage 10 flow using the existing stage 8 fixture and a scripted model."""

from __future__ import annotations

import argparse
import json
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import uvicorn

from ai_analysis_fixture import fingerprints, seed
from ai_news_fixture import catalogue, with_news_source
from fund_analysis.ai_analysis.candidates import NewsFact
from fund_analysis.ai_analysis.comparison import FUND, Comparison
from fund_analysis.ai_analysis.comparison_metrics import comparison_view
from fund_analysis.ai_analysis.service import AnalysisService, ModelReply, encode, local_model
from fund_analysis.simulation.acceptance import at
from fund_analysis.simulation.nav_sources import NavObservation
from fund_analysis.simulation.rules import SHANGHAI
from fund_analysis.simulation.service import SimulationService
from fund_analysis.simulation.store import SimulationStore
from fund_analysis.simulation.strategy import default_fixture_strategy
from fund_analysis.web.app import create_app

OPENED = at(2026, 10, 21, 9)
AVAILABLE = (
    (19, "2.2469", 20, 21),
    (20, "2.2000", 21, 20),
    (21, "2.2722", 22, 19),
    (22, "2.1069", 23, 20),
    (23, "2.1336", 26, 20),
    (26, "2.1166", 27, 20),
    (27, "2.1479", 28, 20),
    (28, "2.2509", 29, 19),
    (29, "2.3000", 30, 20),
)
NAV = tuple(NavObservation(FUND, date(2026, 10, day), Decimal(nav), "官方净值隔离样例",
                           at(2026, 10, obtained, hour)) for day, nav, obtained, hour in AVAILABLE)


def proposal(action: str, **fields) -> ModelReply:
    body = encode({
        "action": action, "fund_code": FUND,
        "reason": "依据冻结净值和渠道规则提出模拟申请",
        "counter_reason": "海外市场和汇率波动仍可能改变结果",
        "evidence_ids": ["nav", "rule"], "counter_evidence_ids": [],
        "invalid_if": ["nav_invalid", "rule_changed"], **fields,
    })
    return ModelReply(body, len(body.encode()), 12)


async def scripted_model(payload):
    if payload["kind"] != "simulation_proposal":
        return await local_model(payload)
    day = datetime.fromisoformat(payload["as_of"]).astimezone(SHANGHAI).day
    if day in (21, 22):
        return proposal("buy", amount_cny="500.00")
    if day == 27:
        counter = [key for key, fact in payload["evidence"].items() if fact.get("status") == "news_related"]
        return proposal("sell", shares="250.00", counter_evidence_ids=counter)
    if day == 28:
        return ModelReply('{"extra_instruction":"fixture"}', 31, 12)
    return proposal("observe")


def create_fixture(root, clock, *, port=8770, model=scripted_model, rules=None):
    original, quotes, _ = seed(root)
    original_analysis = AnalysisService(
        original, quotes, root / "ai.db", clock=clock, news=catalogue(f"http://127.0.0.1:{port}"),
    )
    pair = [SimulationService(SimulationStore(root / f"{label}.db", environment="fixture"))
            for label in ("fixed", "proposal")]
    rule_path = Path(__file__).resolve().parents[1] / "deploy/rules/016665-alipay-verified.json"
    rule = json.loads(rule_path.read_text())
    rule.update(id="fixture-stage10-016665", environment="fixture")
    rule["body"].update(rules or {})
    rule["evidence"]["assumptions"].append("阶段 10 隔离验收使用人造净值与时钟")
    for sim in pair:
        with patch("fund_analysis.simulation.service.utc_now", return_value=OPENED):
            sim.import_rule(rule)
        sim.create_account("stage10-open", now=OPENED)
    fixed, ai = pair
    fixed.import_strategy_version(
        default_fixture_strategy(fixed.active_account_id(), date(2026, 10, 21), [FUND]), now=OPENED,
    )
    shared = AnalysisService(ai, quotes, original_analysis.records_db, clock=clock,
                             news=(*original_analysis.news, NewsFact(
                                 "隔离盘前背景", "海外波动指标", "100", "隔离反对证据",
                                 f"http://127.0.0.1:{port}/stage9-source", at(2026, 10, 27, 10),
                                 at(2026, 10, 27, 11), fund_code=FUND,
                             )), model=model)
    return original, original_analysis, Comparison(fixed, shared)


def forward(experiment, set_clock):
    for day in range(21, 31):
        for hour, minute in ((8, 30), (14, 0), (18, 30), (21, 30), (23, 30)):
            now = at(2026, 10, day, hour, minute)
            if now < OPENED:
                continue
            set_clock(now)
            if (day, hour) == (27, 8):
                for sim, account_id in ((experiment.fixed, experiment.fixed_id), (experiment.ai, experiment.ai_id)):
                    sim.register_dividend(
                        account_id, announcement_key="fixture-dividend", code=FUND, per_share="0.0123",
                        tax="0.00", record_date="2026-10-26", ex_date="2026-10-27", pay_date="2026-10-30",
                        evidence="隔离现金分红公告", now=now,
                    )
            experiment.tick(NAV)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--evidence-dir", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="fundpilot-stage10-") as directory:
        root = Path(directory)
        active_time = OPENED

        def set_clock(now):
            nonlocal active_time
            active_time = now

        def clock():
            return active_time

        original, analysis, experiment = create_fixture(root, clock, port=args.port)
        isolate = (original.store.path, analysis.quotes_db)
        before = fingerprints(*isolate)
        forward(experiment, set_clock)
        result = comparison_view(experiment)
        assert result["ai"]["confirmed"] == 3 and result["fixed"]["confirmed"] == 2
        assert experiment.fixed.verify() == experiment.ai.verify() == []
        assert fingerprints(*isolate) == before
        if args.evidence_dir:
            ledgers = {}
            for label, sim, account_id in (
                ("fixed", experiment.fixed, experiment.fixed_id), ("ai", experiment.ai, experiment.ai_id),
            ):
                with sim.store.read(readonly=True) as conn:
                    ledger = [dict(row) for row in conn.execute(
                        "SELECT * FROM ledger_events WHERE account_id = ? ORDER BY id", (account_id,),
                    )]
                orders = sim.list_orders(account_id)["items"]
                ledgers[label] = {"ledger": ledger, "orders": orders}
            (args.evidence_dir / "paired-ledgers.json").write_text(json.dumps({
                **result, "accounts": ledgers,
                "protected_fingerprints": {"files": ["simulation.db", "quotes.db"],
                                           "before": before, "after": fingerprints(*isolate)},
                "verify": {"fixed": [], "ai": []},
            }, ensure_ascii=False, indent=2) + "\n")
        if args.verify_only:
            print("对照账本重放通过，固定策略确认 2 笔，AI 策略确认 3 笔。")
            return
        set_clock(active_time + timedelta(minutes=5))
        app = create_app(analysis.quotes_db, simulation_service=original,
                         analysis_service=analysis, comparison=experiment)
        uvicorn.run(with_news_source(app), host="127.0.0.1", port=args.port)
        assert fingerprints(*isolate) == before


if __name__ == "__main__":
    main()
