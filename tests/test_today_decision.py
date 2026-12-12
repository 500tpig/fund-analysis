"""Business and API checks for the versioned real-account rules, with isolated fixtures."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from fund_analysis.portfolio_advisor.decision import classify, position_room
from fund_analysis.portfolio_advisor.decision_rules import RuleSettings, cooling_off
from fund_analysis.portfolio_advisor.service import PortfolioAnalysisService
from fund_analysis.simulation.rules import SHANGHAI
from fund_analysis.simulation.service import SimulationService
from fund_analysis.simulation.store import SimulationStore
from fund_analysis.trading_calendar import CALENDAR_CN_STOCK, is_trading_day
from fund_analysis.web.app import create_app
from fund_analysis.web.storage import LocalStorage
from test_portfolio_advisor import _file_sha256

PREFIX = "/api/portfolio-analysis"


class TodayDecisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name)
        self.main = path / "main.db"
        self.sim = path / "simulation.db"
        SimulationService(SimulationStore(self.sim, environment="fixture")).list_accounts()
        self.store = LocalStorage(self.main)
        for code, amount in {
            "008401": 1000, "016702": 9900, "021842": 9500, "018036": 9500, "008254": 9500,
            "012922": 9500, "018147": 9500, "004103": 10000, "007195": 10000,
            "008702": 6000, "014674": 8000, "025422": 7600,
        }.items():
            self.store.add_holding({
                "code": code, "name": f"隔离样例 {code} C", "amount": amount, "cost": amount,
                "asset_type": "fund", "amount_nav_date": "2026-12-01",
            })
        self.now = datetime(2026, 12, 2, 14, 20, tzinfo=SHANGHAI)
        self.service = PortfolioAnalysisService(self.main, simulation_db_path=self.sim, clock=lambda: self.now)
        self.client = TestClient(create_app(db_path=self.main, storage=self.store, simulation_db_path=self.sim,
                                            portfolio_analysis_service=self.service), base_url="http://localhost")

    def put_profile(self, **extra):
        return self.client.put(PREFIX + "/profile", json={
            "starting_cash": "125000", "cash_floor": "50000", "cash_verified_at": self.now.date().isoformat(),
            "one_time_budget": "80000", "monthly_extra_budget": "5000", **extra,
        })

    def activate(self, **settings):
        response = self.client.post(PREFIX + "/decision/rules", json={
            "settings": settings, "base_version_id": None, "reason": "确认脱敏首版规则",
            "confirm_discipline": True, "confirm_review": True,
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["id"]

    def decision(self, key):
        response = self.client.post(PREFIX + "/decision/reports", headers={"Idempotency-Key": key})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return response.json()

    def channel(self, code="008401", **extra):
        return {
            "fund_code": code, "daily_limit": "5000", "min_purchase_amount": "10",
            "purchase_fee_rate": "0.0015", "verified_at": self.now.date().isoformat(), **extra,
        }

    def test_private_routes_rules_and_qdii_amount(self):
        main_before, sim_before = _file_sha256(self.main), _file_sha256(self.sim)
        rejected = self.client.get(PREFIX + "/decision/rules", headers={"Origin": "https://elsewhere.example"})
        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(rejected.headers["Cache-Control"], "no-store")
        self.assertFalse(self.service.portfolio_db_path.exists())
        self.assertEqual(self.client.get(PREFIX + "/decision/rules").status_code, 200)
        self.assertFalse(self.service.portfolio_db_path.exists())
        prior = self.decision("no-rule")
        self.assertEqual(prior["primary"]["kind"], "rule")
        version = self.activate()
        self.assertEqual(self.put_profile(cash_floor="40000").status_code, 409)
        self.assertEqual(self.put_profile(channel_conditions=[self.channel()]).status_code, 200)
        report = self.decision("batch")
        self.assertEqual(report["rule_version_id"], version)
        action = report["primary"]
        self.assertEqual((action["status"], action["kind"], action["fund_code"]), ("action", "batch", "008401"))
        self.assertEqual(Decimal(action["amount"]), Decimal("4000"))
        self.assertEqual(action["fee"], "5.99")
        self.assertEqual(action["timing"]["effective_trade_date"], "2026-12-02")
        self.assertEqual(action["timing"]["estimated_confirm_date"], "2026-12-04")
        self.assertEqual(self.decision("batch")["id"], report["id"])
        listed = self.client.get(PREFIX + "/decision/reports").json()["items"][0]
        self.assertNotIn("cash", listed)
        self.assertEqual(listed["id"], report["id"])
        self.assertEqual(self.client.get(PREFIX + f"/decision/reports/{listed['id']}").json(), report)
        self.assertTrue(self.decision("no-rule")["expired"])
        self.assertEqual((_file_sha256(self.main), _file_sha256(self.sim)), (main_before, sim_before))

    def test_pause_keeps_actual_cash_deductions_and_pending_buy(self):
        self.activate()
        self.assertEqual(self.put_profile(
            channel_conditions=[self.channel(daily_limit="50"), self.channel(
                "096001", in_transit_buy_amount="1000", last_batch_status="in_transit",
            )],
            recurring_plans=[{"id": "dca", "fund_code": "021842", "fund_name": "示例 C", "amount": "300",
                              "frequency": "daily_trading", "status": "active"}],
        ).status_code, 200)
        decision = self.decision("pause")
        self.assertEqual(decision["primary"]["codes"], ["021842"])
        self.assertEqual(decision["allocation"]["pending"], "1000.00")
        self.assertIsNone(decision["companion"])
        self.assertGreater(Decimal(decision["comparisons"]["hold"]["total_purchase_outflow"]), 0)
        self.assertEqual(decision["comparisons"]["pause"]["total_purchase_outflow"], "0.00")
        self.assertTrue(any("在途" in item["reason"] for item in decision["candidates"]))

    def test_sell_zero_fee_aged_lots_and_cash_stress(self):
        self.activate()
        verified_sell = self.channel("021842", shares_fee_age_status="verified_zero_fee",
                                     sellable_shares="3000", zero_fee_sellable_shares="1200",
                                     redemption_fee_rate="0", estimated_unit_nav="2",
                                     redemption_settlement_note="预计 12-09 到账，以支付宝为准")
        self.assertEqual(self.put_profile(channel_conditions=[verified_sell]).status_code, 200)
        report = self.decision("zero-fee")
        action = report["primary"]
        self.assertEqual((action["kind"], action["fund_code"]), ("sell", "021842"))
        self.assertEqual((action["shares"], action["net"], action["fee"]), ("400.0000", "800.00", "0.00"))
        self.assertEqual(action["timing"]["estimated_arrival_note"], "预计 12-09 到账，以支付宝为准")
        self.assertEqual(report["comparisons"]["sell"]["cash"]["combined_stress_min"],
                         report["comparisons"]["hold"]["cash"]["combined_stress_min"])
        self.assertEqual(self.put_profile(channel_conditions=[
            {**verified_sell, "shares_fee_age_status": "holding_under_7d", "earliest_zero_fee_date": "2026-12-08"},
        ]).status_code, 200)
        report = self.decision("young-lot")
        self.assertEqual(report["status"], "wait")
        self.assertEqual((report["primary"]["fund_code"], report["primary"]["review_date"]), ("021842", "2026-12-08"))
        candidate = next(item for item in report["candidates"] if item["fund_code"] == "021842")
        self.assertEqual((candidate["status"], candidate["review_date"]), ("wait", "2026-12-08"))
        self.assertNotIn("amount", report["primary"])

    def test_cutoff_recheck_and_missing_data(self):
        self.activate()
        self.assertEqual(self.put_profile(channel_conditions=[self.channel()]).status_code, 200)
        self.now = self.now.replace(hour=15, minute=0)
        report = self.decision("after-cutoff")
        self.assertEqual(report["status"], "wait")
        sell_candidates = [item for item in report["candidates"] if item["kind"] == "sell"]
        self.assertTrue(sell_candidates)
        self.assertTrue(all(item["status"] == "wait" for item in sell_candidates))
        candidate = next(item for item in report["candidates"] if item["fund_code"] == "008401")
        self.assertEqual((candidate["status"], candidate["review_date"]), ("wait", "2026-12-03"))
        self.now += timedelta(days=1)
        decision = self.decision("stale-cash")
        self.assertEqual((decision["status"], decision["primary"]["kind"]), ("missing_data", "cash"))
        self.assertNotIn("amount", decision["primary"])

    def test_future_cash_date_blocks_decision_and_buy_preview(self):
        self.activate()
        self.assertEqual(self.put_profile(
            cash_verified_at="2026-12-03 09:00", channel_conditions=[self.channel()],
            action_intents=[{"id": "buy", "side": "buy", "fund_code": "008401", "planned_amount": "300"}],
        ).status_code, 200)
        report = self.decision("future-cash")
        self.assertEqual(report["cash"]["capacity_status"], "needs_verification")
        self.assertEqual((report["status"], report["primary"]["kind"]), ("missing_data", "cash"))
        self.assertNotIn("amount", report["primary"])
        self.assertIsNone(report["companion"])
        self.assertIn("晚于报告日", report["primary"]["reason"])
        preview = self.service.generate_report("future-preview")
        self.assertEqual(preview["actions"]["buy"][0]["status"], "needs_review")
        self.assertNotIn("早于报告日", "".join(preview["actions"]["buy"][0]["reasons"]))

    def test_current_cash_still_requires_review_of_old_event(self):
        self.activate()
        self.assertEqual(self.put_profile(cash_events=[{
            "id": "old", "label": "生活费预留", "direction": "outflow", "category": "living_expense",
            "amount": "3000", "event_date": "2026-12-01",
        }]).status_code, 200)
        primary = self.decision("old-event")["primary"]
        self.assertEqual((primary["status"], primary["review_date"]), ("missing_data", "2026-12-02"))
        self.assertIn("生活费预留", primary["reason"])
        self.assertIn("2026-12-01", primary["reason"])
        self.assertIn("资金底账", primary["reason"])

    def test_profile_update_expires_decision_without_changing_frozen_amount(self):
        self.activate()
        self.assertEqual(self.put_profile(channel_conditions=[self.channel()]).status_code, 200)
        original = self.decision("before-change")
        self.assertEqual(original["primary"]["amount"], "4000.00")
        self.assertFalse(original["expired"])
        self.now += timedelta(minutes=1)
        self.assertEqual(self.put_profile(starting_cash="50000", channel_conditions=[self.channel()]).status_code, 200)
        path = PREFIX + "/decision/reports"
        listed = self.client.get(path).json()["items"][0]
        detail = self.client.get(f"{path}/{original['id']}").json()
        for item in (listed, detail, self.decision("before-change")):
            self.assertEqual(item["id"], original["id"])
            self.assertTrue(item["expired"])
            self.assertIn("资金档案", item["expired_reason"])
        self.assertEqual(detail["primary"], original["primary"])
        current = self.decision("after-change")
        self.assertFalse(current["expired"])
        self.assertEqual(current["status"], "wait")
        self.assertNotIn("amount", current["primary"])

    def test_small_fallback_uses_channel_and_cash_caps(self):
        self.activate()
        self.assertEqual(self.put_profile(channel_conditions=[self.channel(daily_limit="2999")]).status_code, 200)
        report = self.decision("small")
        self.assertEqual((report["primary"]["kind"], report["primary"]["amount"]), ("buy", "50.00"))
        self.assertTrue(report["primary"]["recurring_note"])
        self.assertIn("recurring", report["comparisons"])

        self.assertEqual(self.put_profile(channel_conditions=[
            self.channel(daily_limit="50", today_used_amount="50"),
        ]).status_code, 200)
        report = self.decision("used-daily-limit")
        self.assertEqual(report["status"], "wait")
        self.assertEqual(report["primary"]["review_date"], "2026-12-03")
        candidate = next(item for item in report["candidates"] if item["kind"] == "buy")
        self.assertEqual((candidate["status"], candidate["review_date"]), ("wait", "2026-12-03"))
        self.assertNotIn("amount", report["primary"])

        self.assertEqual(self.put_profile(starting_cash="50000", channel_conditions=[self.channel()]).status_code, 200)
        report = self.decision("at-floor")
        self.assertEqual(report["status"], "wait")
        self.assertEqual(report["cash"]["shared_cash_pool"]["stress_safe_cash_allowable"], "0.00")
        self.assertNotIn("amount", report["primary"])

    def test_cross_year_blocks_only_transaction_timing(self):
        self.activate()
        self.now = self.now.replace(day=31)
        self.assertEqual(self.put_profile(channel_conditions=[self.channel()]).status_code, 200)
        report = self.decision("unverified-calendar")
        self.assertIsNotNone(report["cash"]["monthly_runway"])
        candidate = next(item for item in report["candidates"] if item["fund_code"] == "008401")
        self.assertEqual(candidate["status"], "missing_data")
        self.assertIn("日历", candidate["reason"])

    def test_cooling_off_defers_rules_until_explicit_confirmation(self):
        old = self.activate()
        old_report = self.decision("old")
        cut = date(2026, 12, 2)
        start = cut - timedelta(days=45)
        with closing(sqlite3.connect(self.main)) as conn, conn:
            codes = [row[0] for row in conn.execute("SELECT code FROM holdings")]
            day = start
            while day <= cut:
                if is_trading_day(CALENDAR_CN_STOCK, day):
                    for code in codes:
                        conn.execute("INSERT INTO fund_unit_nav_observations VALUES (?, ?, '1', ?, '{}', ?)",
                                     (code, day.isoformat(), "-9" if day == cut else "0",
                                      datetime.combine(day, datetime.min.time(), SHANGHAI).isoformat()))
                day += timedelta(days=1)
        response = self.client.post(PREFIX + "/decision/rules", json={
            "settings": {"discipline": {"cash_floor": "51000"}}, "base_version_id": old,
            "reason": "冷静期内提出更高保留线", "confirm_discipline": True,
        })
        self.assertEqual(response.status_code, 200, response.text)
        pending = response.json()["id"]
        self.assertEqual(self.decision("during")["rule_version_id"], old)
        self.assertEqual(self.client.post(PREFIX + f"/decision/rules/{pending}/confirm").status_code, 409)
        self.now += timedelta(days=8)
        self.assertEqual(self.client.get(PREFIX + "/decision/rules").json()["active"]["id"], old)
        self.assertEqual(self.client.post(PREFIX + f"/decision/rules/{pending}/confirm").status_code, 200)
        self.assertTrue(self.decision("old")["expired"])
        self.assertEqual(self.decision("old")["id"], old_report["id"])
        self.assertEqual(self.decision("activated")["rule_version_id"], pending)

    def test_position_identity_and_delayed_disclosure(self):
        self.assertEqual(position_room(Decimal("112000"), Decimal("65000"), Decimal(".60")), Decimal("5500"))
        self.assertEqual(classify("014674", {"market": "HK"}, {}), ("hk_equity", False))
        self.assertEqual(classify("999998", {"market": "HK", "fund_type": "hk_connect"}, {}), ("hk_equity", False))
        self.assertEqual(classify("999999", {"market": "US"}, {}), ("unclassified", True))
        history = {"008401": [{"nav_date": "2026-12-01", "seen_at": "2026-12-02T23:00:00+08:00",
                               "return_pct": "-9"}]}
        val = cooling_off(history, {"008401": Decimal("10")}, self.now, RuleSettings())
        self.assertIsNone(val["trigger_date"])
        self.assertFalse(val["coverage_ready"])

    def test_cooling_off_groups_by_nav_date_even_after_shared_refresh_timestamp(self):
        old = self.activate()
        refreshed_at = self.now.isoformat()
        with closing(sqlite3.connect(self.main)) as conn, conn:
            codes = [row[0] for row in conn.execute("SELECT code FROM holdings")]
            day = self.now.date() - timedelta(days=1)
            added = 0
            while added < 35:
                if is_trading_day(CALENDAR_CN_STOCK, day):
                    for code in codes:
                        conn.execute(
                            "INSERT INTO fund_unit_nav_observations VALUES (?, ?, '1.0000', '-0.25', '{}', ?)",
                            (code, day.isoformat(), refreshed_at),
                        )
                    added += 1
                day -= timedelta(days=1)
        rules_state = self.client.get(PREFIX + "/decision/rules").json()
        self.assertTrue(rules_state["cooling_off"]["coverage_ready"])
        self.assertFalse(rules_state["cooling_off"]["active"])
        self.assertIsNone(rules_state["cooling_off"]["trigger_date"])
        changed = self.client.post(PREFIX + "/decision/rules", json={
            "settings": {"discipline": {"cash_floor": "52000"}},
            "base_version_id": old,
            "reason": "历史净值同日刷新后正常修改规则",
            "confirm_discipline": True,
        })
        self.assertEqual(changed.status_code, 200, changed.text)
        after = self.client.get(PREFIX + "/decision/rules").json()
        self.assertEqual(after["active"]["id"], changed.json()["id"])
        self.assertIsNone(after["pending"])

        # Same-value _record_unit_nav write preserves updated_at via WHERE guard.
        with closing(sqlite3.connect(self.main)) as conn, conn:
            sample = conn.execute(
                "SELECT code, nav_date, updated_at FROM fund_unit_nav_observations LIMIT 1"
            ).fetchone()
            LocalStorage._record_unit_nav(
                conn, sample[0], sample[1], "1.0000", "-0.25", {}, "2026-12-03T10:00:00+08:00"
            )
            after_updated = conn.execute(
                "SELECT updated_at FROM fund_unit_nav_observations WHERE code = ? AND nav_date = ?",
                (sample[0], sample[1]),
            ).fetchone()[0]
        self.assertEqual(after_updated, sample[2])

    def test_in_transit_wait_registered_secondary_gap_and_blank_batch_count(self):
        self.activate()
        # Blank confirmed_batch_count normalizes to 0 instead of 422.
        res = self.put_profile(channel_conditions=[
            self.channel("008401", in_transit_buy_amount="1000", last_batch_status="in_transit",
                         confirmed_batch_count=""),
        ])
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["channel_conditions"][0]["confirmed_batch_count"], 0)
        report = self.decision("in-transit-wait")
        self.assertEqual(report["status"], "wait")
        self.assertIn("在途", report["primary"]["reason"])

        # Registered secondary with stale verification date still blocks as missing_data.
        res2 = self.put_profile(channel_conditions=[
            self.channel("008401", daily_limit="50", today_used_amount="50"),
            self.channel("096001", verified_at="2026-12-01"),
        ])
        self.assertEqual(res2.status_code, 200, res2.text)
        stale_secondary = self.decision("stale-secondary")
        self.assertEqual(stale_secondary["status"], "missing_data")
        self.assertEqual(stale_secondary["primary"]["fund_code"], "096001")

    def test_monthly_extra_covers_non_us_underweight_and_naive_clock_reads(self):
        # Make us_broad_equity meet 15% target while gold (008702) is below 5% target.
        with closing(sqlite3.connect(self.main)) as conn, conn:
            conn.execute("UPDATE holdings SET amount = 17000 WHERE code = '008401'")
            conn.execute("UPDATE holdings SET amount = 2000 WHERE code = '008702'")
        self.activate(strategy={"monthly_extra": "2000"})
        self.assertEqual(self.put_profile(
            used_one_time_budget="15000",
            channel_conditions=[self.channel("008702", daily_limit="5000", purchase_fee_rate="0")],
        ).status_code, 200)
        report = self.decision("monthly-gold")
        self.assertEqual(report["status"], "action")
        self.assertEqual((report["primary"]["kind"], report["primary"]["fund_code"]), ("monthly", "008702"))
        self.assertEqual(Decimal(report["primary"]["amount"]), Decimal("2000"))

        # Naive clock in list_decisions / get_decision must not raise TypeError.
        naive_service = PortfolioAnalysisService(
            self.main,
            portfolio_db_path=self.service.portfolio_db_path,
            simulation_db_path=self.sim,
            clock=lambda: datetime(2026, 12, 2, 14, 25),
        )
        listed = naive_service.list_decisions()
        self.assertEqual(listed[0]["id"], report["id"])
        self.assertFalse(listed[0]["expired"])
        fetched = naive_service.get_decision(report["id"])
        self.assertFalse(fetched["expired"])

    def test_empty_holdings_returns_explicit_missing_data(self):
        empty_main = Path(self.tmp.name) / "empty_main.db"
        empty_store = LocalStorage(empty_main)
        empty_service = PortfolioAnalysisService(empty_main, simulation_db_path=self.sim, clock=lambda: self.now)
        empty_client = TestClient(
            create_app(db_path=empty_main, storage=empty_store, simulation_db_path=self.sim,
                       portfolio_analysis_service=empty_service),
            base_url="http://localhost",
        )
        self.assertEqual(empty_client.post(PREFIX + "/decision/rules", json={
            "settings": {}, "base_version_id": None, "reason": "空仓首版规则",
            "confirm_discipline": True, "confirm_review": True,
        }).status_code, 200)
        self.assertEqual(empty_client.put(PREFIX + "/profile", json={
            "starting_cash": "100000", "cash_floor": "50000", "cash_verified_at": self.now.date().isoformat(),
            "one_time_budget": "80000", "monthly_extra_budget": "5000",
        }).status_code, 200)
        res = empty_client.post(PREFIX + "/decision/reports", headers={"Idempotency-Key": "empty-holdings"})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["status"], "missing_data")
        self.assertEqual(body["primary"]["kind"], "holdings")
