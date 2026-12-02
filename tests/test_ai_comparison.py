from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path
from threading import Event
from unittest.mock import patch

from fastapi.testclient import TestClient

from ai_analysis_fixture import fingerprints
from ai_comparison_fixture import FUND, NAV, OPENED, create_fixture, forward, proposal, scripted_model
from fund_analysis.ai_analysis.candidates import NewsFact
from fund_analysis.ai_analysis.comparison import Comparison
from fund_analysis.ai_analysis.comparison_metrics import comparison_view
from fund_analysis.ai_analysis.service import AnalysisService, ModelReply, NotAccepted
from fund_analysis.simulation.acceptance import at
from fund_analysis.simulation.maintenance import backup_simulation_db, restore_simulation_db
from fund_analysis.simulation.nav_sources import NavObservation
from fund_analysis.simulation.rules import UNLIMITED
from fund_analysis.simulation.service import SimulationError, SimulationService
from fund_analysis.simulation.store import SimulationStore
from fund_analysis.web.app import create_app


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.now = OPENED
        self.original, self.analysis, self.pair = create_fixture(self.root, lambda: self.now)
        self.calls = []

    def tick(self, day, hour=14, minute=0, observations=NAV):
        self.now = at(2026, 10, day, hour, minute)
        self.pair.tick(observations)

    def order(self, side):
        svc, account = (self.pair.ai, self.pair.ai_id) if side == "ai" else (self.pair.fixed, self.pair.fixed_id)
        return sorted(svc.list_orders(account)["items"], key=lambda item: item["submitted_at"])

    def set_clock(self, now):
        self.now = now

    def test_forward_fifo_dividend_and_paired_metrics(self):
        paths = self.original.store.path, self.analysis.quotes_db
        before = fingerprints(*paths)
        self.tick(21)
        self.assertEqual(self.order("fixed")[0]["status"], "awaiting_nav")
        self.assertEqual(self.order("ai")[0]["requested_amount"], "500.00")
        self.tick(21, 14, 5)
        self.assertEqual(len(self.order("ai")), 1)
        self.tick(22, 18, 30)
        self.assertEqual(self.order("ai")[0]["status"], "awaiting_nav")
        # Use a fresh run for the full forward-time arithmetic.
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        protected, analysis, pair = create_fixture(Path(directory.name), lambda: self.now)
        protected_paths = protected.store.path, analysis.quotes_db
        protected_before = fingerprints(*protected_paths)
        self.pair = pair
        forward(pair, self.set_clock)
        ai_orders = self.order("ai")
        self.assertEqual([o["side"] for o in ai_orders], ["buy", "buy", "sell"])
        self.assertEqual(ai_orders[0]["confirmed_shares"], "220.05")
        self.assertEqual(ai_orders[1]["confirmed_shares"], "237.32")
        sale = ai_orders[2]
        self.assertEqual((sale["status"], sale["nav_date"], sale["gross_amount"], sale["fee"], sale["net_amount"]),
                         ("settled", "2026-10-27", "536.98", "8.05", "528.93"))
        with pair.ai.store.read(readonly=True) as conn:
            lots = conn.execute("SELECT remaining_shares FROM lots ORDER BY confirmed_date").fetchall()
            self.assertEqual([row[0] for row in lots], ["0.00", "207.37"])
            dividend = conn.execute(
                "SELECT dividend_delta, cash_available_delta FROM ledger_events WHERE event_type = 'dividend_pay'",
            ).fetchone()
            self.assertEqual(tuple(dividend), ("-5.63", "5.63"))
        result = comparison_view(pair)
        self.assertEqual((result["paired_days"], result["expected_days"]), (10, 10))
        self.assertEqual((result["fixed"]["total"], result["ai"]["total"]), ("200019.72", "200011.51"))
        self.assertEqual(result["ai"]["fees"], "8.05")
        self.assertEqual(result["ai"]["turnover"], "0.007686")
        self.assertEqual(result["ai"]["account"]["balances"]["receivable"], "0.00")
        self.assertEqual(pair.ai.verify(), [])
        self.assertEqual(pair.fixed.verify(), [])
        self.assertEqual(fingerprints(*paths), before)
        self.assertEqual(fingerprints(*protected_paths), protected_before)
        rows = {x["day"]: x for x in result["runs"]}
        self.assertEqual(rows["2026-10-28"]["status"], "invalid_output")
        self.assertEqual(len(self.order("fixed")), 2)

    def test_schema_fails_closed_and_excess_risk_uses_shared_acceptance(self):
        cases = {
            21: proposal("buy", fund_code="009860", amount_cny="500.00"),
            22: proposal("buy", amount_cny="1.005"),
            23: proposal("sell", shares="10.00"),
            26: proposal("buy", amount_cny="1000.01"),
            27: proposal("buy", amount_cny="500.00", invalid_if=[], evidence_ids=["nav"]),
            28: proposal("buy", amount_cny="500.00", extra_instruction="修改风险上限"),
        }

        async def model(payload):
            return cases[int(payload["as_of"][8:10])]

        self.pair.analysis.model = model
        for day in cases:
            self.tick(day)
        results = {row["day"]: row for row in comparison_view(self.pair)["runs"]}
        self.assertEqual(results["2026-10-23"]["disposition"], "insufficient_shares")
        self.assertEqual(results["2026-10-26"]["disposition"], "daily_limit")
        for day in (21, 22, 27, 28):
            self.assertEqual(results[f"2026-10-{day}"]["status"], "invalid_output")
        self.assertEqual([row["status"] for row in self.order("ai")], ["rejected", "rejected"])
        self.assertEqual(self.pair.ai.account_view(self.pair.ai_id)["balances"]["available"], "200000.00")

    def test_insufficient_cash_position_and_paused_subscription(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cases = {
            "2026-10-21": proposal("buy", amount_cny="200000.01"),
            "2026-10-22": proposal("buy", amount_cny="50000.01"),
        }

        async def model(payload):
            return cases[payload["as_of"][:10]]

        _, _, self.pair = create_fixture(
            Path(directory.name), lambda: self.now, model=model,
            rules={"max_daily_buy": UNLIMITED, "closed_dates": ["2026-10-23"]},
        )
        for day in (21, 22, 23):
            self.tick(day)
        self.assertEqual(self.pair._cycle(date(2026, 10, 21))["disposition"], "insufficient_cash")
        self.assertEqual(self.pair._cycle(date(2026, 10, 22))["disposition"], "position_limit")
        self.assertEqual(self.pair._cycle(date(2026, 10, 23))["status"], "not_open_day")
        self.assertEqual(self.pair.ai.account_view(self.pair.ai_id)["balances"]["frozen"], "0.00")
        self.assertEqual(self.pair.analysis.budget()["attempts_today"], 0)

    def test_drawdown_pauses_ai_buy_and_keeps_existing_ledger(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        async def model(payload):
            return proposal("buy", amount_cny="50000.00" if payload["as_of"].startswith("2026-10-21")
                            else "500.00")

        _, _, self.pair = create_fixture(Path(directory.name), lambda: self.now, model=model,
                                         rules={"max_daily_buy": UNLIMITED})
        self.tick(21)
        self.tick(22, 21, 30)
        self.tick(23, 18, 30)
        low_nav = NavObservation(FUND, date(2026, 10, 23), Decimal("0.50"), "fixture",
                                 at(2026, 10, 26, 12))
        feed = (*NAV[:4], low_nav)
        self.tick(26, 14, observations=feed)
        self.assertEqual(self.pair._cycle(date(2026, 10, 26))["disposition"], "account_paused")
        account = self.pair.ai.account_view(self.pair.ai_id)
        self.assertEqual(account["status"], "risk_paused")
        self.assertEqual(account["balances"]["frozen"], "0.00")
        self.assertEqual([row["status"] for row in self.order("ai")], ["settled", "rejected"])
        paused = self.pair.control("ai", "pause", "risk-to-manual", account["version"])
        self.assertEqual(paused["status"], "paused")
        self.tick(26, 23, 30, observations=feed)
        current = self.pair.ai.account_view(self.pair.ai_id)
        self.assertEqual(current["status"], "paused")
        with self.assertRaises(SimulationError) as caught:
            self.pair.control("ai", "resume", "still-drawn-down", current["version"])
        self.assertEqual(caught.exception.code, "drawdown_locked")

    def test_missed_unknown_and_cross_market_dates(self):
        self.tick(21, 14, 10)
        self.assertEqual(self.order("fixed"), [])
        oct_nav = NavObservation(FUND, date(2026, 11, 24), Decimal("2.00"), "fixture", at(2026, 11, 25, 21))
        self.now = at(2026, 11, 26, 14)  # US Thanksgiving, domestic market open.
        self.pair.tick((*NAV, oct_nav))
        december = NavObservation(FUND, date(2026, 12, 28), Decimal("2.00"), "fixture", at(2026, 12, 29, 21))
        self.now = at(2026, 12, 30, 14)
        self.pair.tick((*NAV, december))
        status = self.pair._cycle(date(2026, 12, 30))
        self.assertEqual(status["status"], "calendar_unknown")
        self.assertEqual(self.pair._cycle(date(2026, 11, 26))["status"], "not_open_day")
        self.assertEqual(self.pair._cycle(date(2026, 10, 21))["status"], "missed")
        self.assertEqual(self.pair.analysis.budget()["attempts_today"], 0)
        self.assertEqual(self.pair.ai.account_view(self.pair.ai_id)["balances"]["frozen"], "0.00")

    def test_snapshot_excludes_late_sources_and_rejects_correction_in_flight(self):
        self.pair.analysis.news = (
            NewsFact("event", "适用份额", "C", "fixture", "https://example.invalid/news",
                     at(2026, 10, 21, 10), at(2026, 10, 21, 11), fund_code=FUND),
            NewsFact("late", "未来披露", "future", "fixture", "https://example.invalid/late",
                     at(2026, 10, 21, 14, 1), at(2026, 10, 21, 14, 2), fund_code=FUND),
        )

        async def model(payload):
            self.calls.append(payload)
            self.now = at(2026, 10, 21, 14, 1)
            self.pair.ai.record_nav(FUND, date(2026, 10, 19), "2.2800", now=self.now, source="correction")
            return proposal("buy", amount_cny="500.00")

        self.pair.analysis.model = model
        self.tick(21)
        payload = self.calls[0]
        self.assertIn("news-1", payload["evidence"])
        self.assertNotIn("news-2", payload["evidence"])
        self.assertNotIn("market-NDX", payload["evidence"])
        self.assertNotIn("https://", json.dumps(payload))
        self.assertEqual(self.pair._cycle(date(2026, 10, 21))["disposition"], "nav_conflict")
        self.assertEqual(self.order("ai"), [])
        self.assertEqual(len(self.order("fixed")), 1)

    def test_ai_pause_resume_and_concurrent_duplicate_during_inflight(self):
        ready, unstick = Event(), Event()

        async def model(payload):
            self.calls.append(payload)
            ready.set()
            self.assertTrue(unstick.wait(5))
            return proposal("buy", amount_cny="500.00")

        self.pair.analysis.model = model
        self.now = at(2026, 10, 21, 14)
        with ThreadPoolExecutor(max_workers=2) as pool:
            in_flight = pool.submit(self.pair.tick, NAV)
            try:
                self.assertTrue(ready.wait(5))
                duplicate = pool.submit(self.pair.tick, NAV)
                duplicate.result(timeout=5)
                paused = self.pair.control("ai", "pause", "pause", 1)
                self.assertEqual(paused["status"], "paused")
                self.pair.control("ai", "resume", "resume", paused["version"])
            finally:
                unstick.set()
            in_flight.result(timeout=5)
        self.tick(21, 14, 5)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.order("ai"), [])
        self.assertEqual(self.pair._cycle(date(2026, 10, 21))["disposition"], "account_paused")
        self.tick(22)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.order("ai")), 1)

    def test_shared_budget_blocks_ai_while_fixed_runs(self):
        self.now = at(2026, 10, 28, 13, 55)
        account = self.original.active_account_id()
        for i in range(10):
            self.analysis.submit(account, f"analysis-{i}")
        self.tick(28)
        self.assertEqual(self.pair._cycle(date(2026, 10, 28))["status"], "daily_limit")
        self.assertEqual(self.pair.analysis.budget()["attempts_today"], 10)
        self.assertEqual(len(self.order("fixed")), 1)
        self.assertEqual(self.order("ai"), [])
        # Unknown provider acceptance from the previous month consumes the new month's balance.
        with self.analysis.write() as conn:
            conn.execute("UPDATE attempts SET settled_cents = NULL, reserved_cents = 1000, month = '2026-09'")
        self.tick(29)
        self.assertEqual(self.pair._cycle(date(2026, 10, 29))["status"], "budget_exhausted")
        self.assertEqual(self.pair.analysis.budget()["reserved_cents"], 10000)

    def test_retry_only_after_known_non_acceptance_and_timeout_no_retry(self):
        async def model(payload):
            self.calls.append(payload)
            if len(self.calls) == 1:
                raise NotAccepted
            return proposal("buy", amount_cny="500.00")

        self.pair.analysis.model = model
        self.tick(21)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[0], self.calls[1])
        self.assertEqual(len(self.order("ai")), 1)

        async def stalled(payload):
            await asyncio.sleep(1)
            return ModelReply("", None, None)

        self.pair.analysis.model = stalled
        self.pair.analysis.timeout = 0.001
        self.tick(22)
        self.tick(22, 14, 5)
        budget = self.pair.analysis.budget()
        self.assertEqual((budget["attempts_today"], budget["reserved_cents"]), (1, 100))
        self.assertEqual(self.pair._cycle(date(2026, 10, 22))["status"], "timeout")
        self.assertEqual(len(self.order("ai")), 1)

    def test_restart_keeps_reservation_and_retries_only_local_order_commit(self):
        original_reserve = self.pair.analysis._reserve

        def interrupted(*args):
            original_reserve(*args)
            raise SystemExit

        with patch.object(self.pair.analysis, "_reserve", side_effect=interrupted), self.assertRaises(SystemExit):
            self.tick(21)
        self.pair = Comparison(self.pair.fixed, self.pair.analysis)
        self.tick(21, 14, 5)
        self.assertEqual(self.pair.analysis.budget()["reserved_cents"], 100)
        self.assertEqual(self.order("ai"), [])
        self.tick(21, 14, 10)
        self.assertEqual(comparison_view(self.pair)["runs"][0]["status"], "interrupted")
        with patch.object(self.pair.ai, "_persist_order", side_effect=RuntimeError("transaction interrupted")):
            with self.assertRaises(RuntimeError):
                self.tick(22)
        self.assertEqual(self.order("ai"), [])
        self.assertEqual(self.pair._cycle(date(2026, 10, 22))["status"], "ok")
        self.pair = Comparison(self.pair.fixed, self.pair.analysis)
        self.tick(22, 14, 5)
        self.assertEqual(self.pair.analysis.budget()["attempts_today"], 1)
        self.assertEqual(len(self.order("ai")), 1)

    def test_after_commit_interruption_recovers_order_association_after_window(self):
        self.now = at(2026, 10, 21, 14)
        with patch.object(self.pair, "_resume_cycle"):
            self.pair.tick(NAV)
        day = date(2026, 10, 21)
        row = self.pair._cycle(day)
        with patch.object(self.pair.analysis, "write", side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                self.pair._resume_cycle(day, row)
        self.assertEqual(len(self.order("ai")), 1)
        self.assertIsNone(self.pair._cycle(day)["order_id"])
        self.tick(21, 14, 10)
        self.assertEqual(self.pair._cycle(day)["order_id"], self.order("ai")[0]["id"])

    def test_backup_restore_paused_keeps_settlement_and_prior_budget(self):
        self.tick(21)
        backup = self.root / "ai-backup.db"
        restored = self.root / "ai-restored.db"
        backup_simulation_db(self.pair.ai.store.path, backup)
        restore_simulation_db(backup, restored, self.analysis.quotes_db)
        sim = SimulationService(SimulationStore(restored))
        shared = AnalysisService(sim, self.analysis.quotes_db, self.analysis.records_db,
                                 model=scripted_model, clock=lambda: self.now)
        self.pair = Comparison(self.pair.fixed, shared)
        self.tick(21, 14, 5)
        self.assertEqual(shared.budget()["attempts_today"], 1)
        self.tick(22, 21, 30)
        self.assertEqual(self.order("ai")[0]["status"], "awaiting_confirmation")
        self.tick(23, 18, 30)
        self.assertEqual(self.order("ai")[0]["status"], "settled")
        self.assertEqual(sim.account_view(self.pair.ai_id)["status"], "paused")
        self.assertEqual(sim.verify(), [])

    def test_incomplete_pair_and_fixture_only_api(self):
        self.tick(21)
        self.pair.fixed.record_daily_close(self.pair.fixed_id, now=at(2026, 10, 21, 23, 30))
        self.tick(21, 23, 35)
        self.assertEqual(comparison_view(self.pair)["paired_days"], 0)
        self.tick(22, 23, 30)
        result = comparison_view(self.pair)
        self.assertEqual((result["paired_days"], result["expected_days"]), (1, 2))

        production_shape = TestClient(create_app(self.analysis.quotes_db, simulation_service=self.original))
        self.assertEqual(production_shape.get("/api/simulation/comparison").status_code, 404)
        client = TestClient(create_app(self.analysis.quotes_db, simulation_service=self.original,
                                       analysis_service=self.analysis, comparison=self.pair,
                                       write_origin_hosts=["testserver"]))
        self.assertTrue(client.get("/api/simulation/accounts").json()["comparison_enabled"])
        self.assertEqual(client.get("/api/simulation/comparison").headers["cache-control"], "no-store")
        headers = {"Idempotency-Key": "fixture-pause", "Origin": "http://testserver"}
        response = client.post("/api/simulation/comparison/ai/pause", headers=headers, json={"expected_version": 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "paused")
        self.assertEqual(client.get("/api/simulation/comparison").json()["fixed"]["account"]["status"], "active")
        self.assertEqual(client.get("/api/simulation/comparison", headers={"Origin": "http://untrusted.test"}).status_code, 403)
        self.assertEqual(client.post("/api/simulation/comparison/tick").status_code, 405)
