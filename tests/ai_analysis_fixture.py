"""Offline fixtures shared by the stage 8 API checks and the local browser run."""

from __future__ import annotations

import argparse
import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import uvicorn

import ai_news_fixture
from fund_analysis.ai_analysis.service import AnalysisService, ModelReply, local_model
from fund_analysis.fund_data import FundIntradayEstimate, FundMarketData
from fund_analysis.fund_metadata import RULE_CN_SAME_DAY_NIGHT, RULE_QDII_NEXT_DAY_NIGHT
from fund_analysis.market_quotes import MARKET_QUOTE_SPECS, MarketQuote
from fund_analysis.simulation.acceptance import FIXTURE_CODE, FRESH, at
from fund_analysis.simulation.rules import FIXTURE_QDII_C_V1, fixture_variant
from fund_analysis.simulation.service import SimulationService
from fund_analysis.simulation.store import SimulationStore
from fund_analysis.trading_calendar import CALENDAR_CN_STOCK, CALENDAR_US_STOCK
from fund_analysis.web.app import create_app
from fund_analysis.web.storage import LocalStorage

DOMESTIC = "009860"
AS_OF = at(2026, 10, 21, 21, 35)
BAIT = "PRIVATE_STAGE8_BAIT"


def seed(root: Path):
    sim = SimulationService(SimulationStore(root / "simulation.db", environment="fixture"))
    domestic = fixture_variant(
        "fixture-stage8-domestic", DOMESTIC, "境内银行指数样例",
        open_calendars=[CALENDAR_CN_STOCK], closed_dates=["2026-10-21"],
    )
    with patch("fund_analysis.simulation.service.utc_now", return_value=at(2026, 10, 13, 9)):
        sim.import_rule(FIXTURE_QDII_C_V1)
        sim.import_rule(domestic)
    account_id = sim.create_account("stage8-fixture", now=at(2026, 10, 14, 9))[0]["id"]
    for code in (FIXTURE_CODE, DOMESTIC):
        sim.record_nav(code, FRESH[0], FRESH[1], now=FRESH[2])
        order = sim.submit_order(
            account_id, f"buy-{code}", code=code, side="buy", amount="1000.00",
            now=at(2026, 10, 14, 14),
        )[0]
        assert order["status"] == "awaiting_nav"
        sim.record_nav(code, date(2026, 10, 14), "1.2500", now=at(2026, 10, 15, 20))
    sim.settle(account_id, now=at(2026, 10, 16, 18))
    sim.submit_order(account_id, "sell-qdii", code=FIXTURE_CODE, side="sell", shares="100.00",
                     now=at(2026, 10, 19, 14))
    sim.record_nav(FIXTURE_CODE, date(2026, 10, 19), "1.3000", now=at(2026, 10, 20, 20))
    sim.record_nav(DOMESTIC, date(2026, 10, 19), "1.2500", now=at(2026, 10, 20, 20))
    pending = sim.submit_order(
        account_id, "pending-buy", code=FIXTURE_CODE, side="buy", amount="500.00",
        now=at(2026, 10, 21, 14),
    )[0]
    assert pending["status"] == "awaiting_nav", pending
    sim.settle(account_id, now=at(2026, 10, 21, 18))
    sim.record_nav(DOMESTIC, date(2026, 10, 20), "1.2600", now=at(2026, 10, 21, 19, 1),
                   source="境内净值样例 A")
    sim.record_nav(DOMESTIC, date(2026, 10, 20), "1.2700", now=at(2026, 10, 21, 19, 2),
                   source="境内净值样例 B")

    main = root / "quotes.db"
    with patch.object(LocalStorage, "seed_initial_metadata_if_needed"):
        storage = LocalStorage(main)
    qdii_quote = "2026-10-21T09:34:00-04:00"
    fetched = "2026-10-21T21:34:30+08:00"
    for symbol, quoted_at, trade_date, price, previous in (
        ("NDX", qdii_quote, "2026-10-21", 20200.0, 20000.0),
        ("CSI_BANKS", "2026-10-21T15:00:00+08:00", "2026-10-21", 4520.0, 4500.0),
        ("USDCNY_PARITY", "2026-10-21T09:15:00+08:00", "2026-10-21", 7.1, 7.11),
        ("USDCNH", "2026-10-21T21:34:00+08:00", "2026-10-21", 7.12, 7.10),
        ("HSI", "2026-10-19T16:00:00+08:00", "2026-10-19", 21000.0, 20900.0),
    ):
        spec = MARKET_QUOTE_SPECS[symbol]
        storage.save_market_quote_snapshot(MarketQuote(
            symbol, spec.name, spec.instrument_type, spec.market, spec.currency,
            price, previous, price - previous, round((price / previous - 1) * 100, 4), trade_date,
            quoted_at, "本地行情样例", f"https://example.invalid/{symbol}?secret={BAIT}",
            fetched, {"ignored": BAIT}, [],
        ))
    storage.save_fund_market_snapshot(FundMarketData(
        FIXTURE_CODE, None, "2026-10-19", 1.30, 0.0, "官方净值样例",
        ["https://example.invalid/nav"], fetched, [],
    ))
    storage.save_fund_intraday_estimate(FundIntradayEstimate(
        FIXTURE_CODE, None, 1.30, "2026-10-19", 1.313, 1.0, qdii_quote, "sina fixture",
        f"https://example.invalid/estimate?secret={BAIT}", fetched, "available", [], {"ignored": BAIT},
    ))
    with closing(sqlite3.connect(main)) as conn, conn:
        for table in ("market_quote_snapshots", "fund_market_snapshots", "fund_intraday_estimates"):
            conn.execute(f"UPDATE {table} SET updated_at = ?", (fetched,))
        profiles = [
            (FIXTURE_CODE, "QDII 样例", "qdii", "US", CALENDAR_US_STOCK, RULE_QDII_NEXT_DAY_NIGHT),
            (DOMESTIC, "境内样例", "index", "CN", CALENDAR_CN_STOCK, RULE_CN_SAME_DAY_NIGHT),
        ]
        conn.executemany(
            """INSERT INTO fund_valuation_profiles (
                code, name, fund_type, fund_type_label, market, calendar, nav_disclosure_rule,
                created_at, updated_at) VALUES (?, ?, ?, 'fixture', ?, ?, ?, ?, ?)""",
            [(*row, fetched, fetched) for row in profiles],
        )
        conn.execute(
            """INSERT INTO holdings(code, name, amount, shares, asset_type, created_at, updated_at)
            VALUES (?, ?, 70120659.21, '1234567.89', 'fund', ?, ?)""",
            (FIXTURE_CODE, BAIT, fetched, fetched),
        )
    return sim, main, account_id


def fingerprints(*paths: Path) -> list[str]:
    import hashlib
    result = []
    for path in paths:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as conn:
            result.append(hashlib.sha256("\n".join(conn.iterdump()).encode()).hexdigest())
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8768)
    parser.add_argument("--evidence-dir", type=Path)
    parser.add_argument("--stage9", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="fundpilot-stage8-") as directory:
        root = Path(directory)
        sim, quotes, account_id = seed(root)
        before = fingerprints(sim.store.path, quotes)
        started = datetime.now().astimezone()
        capture = []

        def clock():
            offset = root / "advance-minutes"
            elapsed = timedelta(minutes=int(offset.read_text()) if offset.exists() else 0)
            if args.stage9:
                return ai_news_fixture.AS_OF + elapsed
            return AS_OF + (datetime.now().astimezone() - started) + elapsed

        async def browser_model(payload):
            capture.append(payload)
            if payload["topic"] == "drawdown":
                return ModelReply("invalid local output", 20, 12)
            return await local_model(payload)

        records = root / "ai.db"
        news = ai_news_fixture.catalogue(f"http://127.0.0.1:{args.port}") if args.stage9 else None
        service = AnalysisService(sim, quotes, records, model=browser_model, clock=clock, news=news)
        app = create_app(quotes, simulation_service=sim, analysis_service=service)
        if args.stage9:
            app = ai_news_fixture.with_news_source(app)
        print(f"隔离数据目录 {root}", flush=True)
        uvicorn.run(app, host="127.0.0.1", port=args.port)
        after = fingerprints(sim.store.path, quotes)
        assert before == after
        if args.evidence_dir:
            with closing(service.connect()) as conn:
                attempts = [dict(row) for row in conn.execute("SELECT * FROM attempts ORDER BY rowid")]
            reports = []
            selected_metrics = {"assets", "priced_subtotal", "pending_confirmation", "pending_payment",
                                "market_value", "simulation_nav"}
            for summary in service.reports(account_id):
                report = service.report(account_id, summary["id"])
                facts = {key: value for key, value in report["facts"].items()
                         if value["metric"] in selected_metrics}
                refs = {ref for fact in facts.values() for ref in fact["evidence_ids"]}
                candidates = {}
                if plan := report.get("candidate_plan"):
                    refs.update(ref for event in plan["events"] for ref in event["evidence_ids"])
                    refs.update(ref for fund in plan["funds"] for item in fund["candidates"] for ref in item["evidence_ids"])
                    candidates["candidate_plan"] = plan
                reports.append({
                    **{key: report[key] for key in ("id", "scope", "as_of", "valid_until", "expired",
                                                    "coverage", "analysis", "follow_up", "previous_answer")},
                    "facts": facts,
                    "evidence": {ref: item for ref, item in report["evidence"].items() if ref in refs},
                    **candidates,
                })
            (args.evidence_dir / "browser-checks.json").write_text(json.dumps({
                "fingerprints": {"files": ["simulation.db", "quotes.db"], "before": before, "after": after},
                "captured_model_requests": capture, "attempts": attempts, "reports": reports,
            }, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
