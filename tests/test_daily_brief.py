"""Isolated Stage 12B report, disclosure, and private API contracts."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, time, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from dataclasses import replace

from fastapi.testclient import TestClient

from fund_analysis.portfolio_advisor.service import PortfolioAnalysisService, resolve_portfolio_db_path
from fund_analysis.market_quotes import MarketQuote
from fund_analysis.simulation.service import SimulationService
from fund_analysis.simulation.store import SimulationStore
from fund_analysis.trading_calendar import CALENDAR_HK_STOCK, UNVERIFIED_EARLY_CLOSES
from fund_analysis.web.app import create_app
from fund_analysis.web.storage import LocalStorage
from test_holding_nav import nav
from test_portfolio_advisor import _db_business_fingerprint, _file_sha256, _seed_sanitized_main_db
from test_web_storage import market_data


REPORTS = "/api/portfolio-analysis/daily-brief/reports"
MAIN_TABLES = (
    "holdings", "fund_unit_nav_observations", "holding_nav_baselines", "holding_nav_daily",
    "fund_market_snapshots", "market_quote_snapshots", "fund_nav_updates",
)


class StorageClock(datetime):
    instant = datetime.fromisoformat("2026-12-02T20:00:00+08:00")

    @classmethod
    def now(cls, tz=None):
        return cls.instant.astimezone(tz)


class DailyBriefTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.main = self.root / "main.db"
        self.sim = self.root / "simulation.db"
        self.storage = LocalStorage(self.main)
        self.now = datetime.fromisoformat("2026-12-02T14:30:00+08:00")
        self.service = PortfolioAnalysisService(self.main, simulation_db_path=self.sim, clock=lambda: self.now)
        self.client = TestClient(create_app(
            db_path=self.main, simulation_db_path=self.sim, portfolio_analysis_service=self.service,
            lazy_storage=True,
        ), base_url="http://127.0.0.1")
        self.addCleanup(self.client.close)

    def holding(self, code, day, *, confirmed=False):
        self.storage.add_holding({"code": code, "name": f"测试基金 {code} C", "amount": 1000})
        self.disclose(code, day)
        if not confirmed:
            return None
        self.storage.import_nav_baselines({
            "expected_holdings_sha256": self.storage.holdings_fingerprint(self.storage.get_all_holdings()),
            "items": [{
                "code": code,
                "name": f"测试基金 {code} C",
                "amount": "1000.00",
                "holding_profit": "0",
                "snapshot_date": day,
                "nav_date": day,
                "nav": "2",
                "source": "fixture",
                "evidence": {"nav_rows": [nav(day, "2")]},
            }],
        }, apply=True)
        return next(row["id"] for row in self.storage.get_nav_baselines() if row["code"] == code)

    def disclose(self, code, day, value=2, rate=0):
        self.storage.save_fund_market_snapshot(
            market_data(code, nav_date=day, latest_nav=value, daily_return_pct=rate)
        )

    def generate(self, codes=None, *, key="one"):
        response = self.client.post(REPORTS, json={"fund_codes": codes}, headers={"Idempotency-Key": key})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return response.json()

    def test_lazy_private_api_idempotency_and_fingerprints(self):
        SimulationService(SimulationStore(self.sim, environment="fixture")).create_account("stage12b")
        _seed_sanitized_main_db(self.main)
        main_before = _db_business_fingerprint(self.main, MAIN_TABLES)
        file_before = _file_sha256(self.main)
        sim_before = _file_sha256(self.sim)
        private = self.service.portfolio_db_path
        self.assertEqual(self.client.get(REPORTS).json(), {"items": []})
        missing = self.client.get(f"{REPORTS}/missing")
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.headers["Cache-Control"], "no-store")
        missing_key = self.client.post(REPORTS, json={})
        self.assertEqual(missing_key.status_code, 422)
        self.assertEqual(missing_key.headers["Cache-Control"], "no-store")
        for codes, expected in (([], 422), (["ABC123"], 422), (["999999"], 400)):
            failure = self.client.post(REPORTS, json={"fund_codes": codes}, headers={"Idempotency-Key": "bad"})
            self.assertEqual(failure.status_code, expected)
            self.assertEqual(failure.headers["Cache-Control"], "no-store")
        for method in ("GET", "POST", "HEAD", "OPTIONS", "PUT", "DELETE"):
            for headers in (
                {"Origin": "http://foreign.test"},
                {"Sec-Fetch-Site": "same-site"},
                {"Host": "rebind.test", "Origin": "http://rebind.test"},
                {"Cookie": "session=fixture"},
            ):
                rejected = self.client.request(method, REPORTS, headers=headers)
                self.assertEqual(rejected.status_code, 403)
                self.assertEqual(rejected.headers["Cache-Control"], "no-store")
        self.assertFalse(private.exists())
        with patch.object(self.service, "list_daily_briefs", side_effect=RuntimeError("fixture storage failure")):
            with self.assertLogs("fund_analysis.web.app", level="ERROR"):
                failure = self.client.get(REPORTS)
        self.assertEqual(failure.status_code, 500)
        self.assertEqual(failure.headers["Cache-Control"], "no-store")
        # An existing private DB may contain reports from before 12B.
        with closing(self.service._connect_write()) as conn:
            conn.execute("DROP TABLE daily_brief_reports")
        self.assertEqual(self.client.get(REPORTS).json(), {"items": []})
        self.assertIsNone(self.client.app.state.storage)
        self.service.model = lambda _: self.fail("daily brief invoked a model")
        report = self.generate(["008401", "007195"])
        self.now = datetime.fromisoformat("2026-12-03T14:30:00+08:00")
        self.assertEqual(report, self.generate(["007195", "008401", "008401"]))
        conflict = self.client.post(REPORTS, json={}, headers={"Idempotency-Key": "one"})
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.headers["Cache-Control"], "no-store")
        self.assertEqual(len(self.generate(key="all")["funds"]), 3)
        historical = self.client.get(f"{REPORTS}/{report['id']}")
        self.assertEqual(historical.status_code, 200)
        self.assertEqual(historical.headers["Cache-Control"], "no-store")
        self.assertEqual(len(historical.json().pop("post_hoc_check")), 2)
        self.assertEqual(_db_business_fingerprint(self.main, MAIN_TABLES), main_before)
        self.assertEqual(_file_sha256(self.main), file_before)
        self.assertEqual(_file_sha256(self.sim), sim_before)
        self.assertIsNone(self.client.app.state.storage)

    def test_private_path_rejects_simulation_override_and_main_alias(self):
        alias = self.root / "main-alias.db"
        os.link(self.main, alias)
        with self.assertRaises(ValueError):
            resolve_portfolio_db_path(self.main, explicit_path=alias)
        with self.assertRaises(ValueError):
            resolve_portfolio_db_path(self.main, explicit_path=self.root / "main.db-wal")
        with patch.dict(os.environ, {"FUND_ANALYSIS_SIMULATION_DB_PATH": str(self.sim)}):
            with self.assertRaises(ValueError):
                resolve_portfolio_db_path(self.main, explicit_path=self.sim)

    def test_parallel_writers_commit_one_report_for_the_same_key(self):
        self.holding("009860", "2026-12-01")
        second = PortfolioAnalysisService(self.main, simulation_db_path=self.sim, clock=lambda: self.now)
        with ThreadPoolExecutor(2) as workers:
            results = list(workers.map(lambda service: service.generate_daily_brief("race", None), [self.service, second]))
        self.assertEqual(results[0], results[1])
        self.assertEqual(len(self.service.list_daily_briefs()), 1)

    def test_target_disclosed_at_report_and_frozen_history_with_late_intermediate_nav(self):
        basis = self.holding("009860", "2026-11-30", confirmed=True)
        self.holding("007195", "2026-12-02")
        report = self.generate()
        funds = {fund["code"]: fund for fund in report["funds"]}
        overdue = funds["009860"]["nav_period"]
        self.assertEqual(overdue["expected_previous_nav_date"], "2026-12-01")
        self.assertEqual(overdue["snapshot_latest_nav_date"], "2026-11-30")
        self.assertEqual(overdue["covered_trading_dates"], ["2026-12-02"])
        self.assertEqual(overdue["missing_nav_dates"], [{"nav_date": "2026-12-01", "status": "overdue"}])
        disclosed = funds["007195"]
        self.assertEqual(disclosed["nav_period"]["status"], "disclosed_at_report")
        self.assertEqual(float(disclosed["target_official_nav"]["nav"]), 2)

        self.assertIsNone(self.storage.apply_nav_history(basis, [
            nav("2026-11-30", "2"), nav("2026-12-01", "2.02", "1"), nav("2026-12-02", "2.04", "0.99"),
        ]))
        self.now = datetime.fromisoformat("2026-12-03T07:30:00+08:00")
        private_before = _file_sha256(self.service.portfolio_db_path)
        read = self.service.get_daily_brief(report["id"])
        checks = read.pop("post_hoc_check")
        self.assertEqual(read, report)
        self.assertEqual(_file_sha256(self.service.portfolio_db_path), private_before)
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0]["status"], "verified_single_day")
        self.assertEqual(checks[0]["result"]["daily_profit"], "10.00")
        self.assertEqual(checks[0]["result"]["previous_nav_date"], "2026-12-01")

    def test_compare_mismatch_and_observation_fallback_without_verified_amount(self):
        basis = self.holding("009860", "2026-11-30", confirmed=True)
        self.holding("007195", "2026-12-01")
        self.holding("008401", "2026-12-01")
        report = self.generate()
        self.assertIsNone(self.storage.apply_nav_history(basis, [
            nav("2026-11-30", "2"), nav("2026-12-02", "2.04", "2"),
        ]))
        self.disclose("007195", "2026-12-02", 2.04, 2)
        self.disclose("008401", "2026-12-02", 2.04, 2)
        checks = {item["code"]: item for item in self.service.get_daily_brief(report["id"])["post_hoc_check"]}
        self.assertEqual(checks["009860"]["status"], "rule_calendar_mismatch")
        self.assertEqual(checks["007195"]["status"], "observed_single_day")
        self.assertEqual(checks["007195"]["result"]["source"], "fund_unit_nav_observations")
        self.assertEqual(checks["008401"]["status"], "period_unknown")
        self.assertEqual(checks["008401"]["result"]["span_days"], 1)
        for check in checks.values():
            self.assertIsNone(check["result"]["daily_profit"])

    def test_official_nav_without_a_provider_rate_is_still_a_result(self):
        self.holding("007195", "2026-12-01")
        report = self.generate()
        self.disclose("007195", "2026-12-02", 2.04, None)
        check = self.service.get_daily_brief(report["id"])["post_hoc_check"][0]
        self.assertEqual(check["status"], "result_only")
        self.assertEqual(check["result"]["source"], "fund_market_snapshots")
        self.assertEqual(check["result"]["nav"], 2.04)
        self.assertIsNone(check["result"]["daily_profit"])

    def test_qdii_multi_day_across_cn_holiday_uses_overseas_sessions(self):
        self.now = datetime.fromisoformat("2026-10-09T14:30:00+08:00")
        basis = self.holding("016702", "2026-09-30", confirmed=True)
        report = self.generate()
        period = report["funds"][0]["nav_period"]
        self.assertEqual(period["expected_previous_nav_date"], "2026-09-30")
        self.assertEqual(period["target_nav_date"], "2026-10-08")
        self.assertEqual(period["covered_trading_dates"], [
            "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07", "2026-10-08",
        ])
        self.assertIsNone(self.storage.apply_nav_history(basis, [
            nav("2026-09-30", "2"), nav("2026-10-08", "2.04", "2"),
        ]))
        check = self.service.get_daily_brief(report["id"])["post_hoc_check"][0]
        self.assertEqual(check["status"], "multi_day")
        self.assertEqual(check["result"]["span_days"], 8)
        self.assertIsNone(check["result"]["daily_profit"])

    def test_beijing_morning_reads_today_disclosures_and_late_verification(self):
        basis = self.holding("009860", "2026-11-30", confirmed=True)
        self.holding("016702", "2026-11-30")
        with patch("fund_analysis.web.storage.datetime", StorageClock):
            StorageClock.instant = datetime.fromisoformat("2026-12-01T20:00:00+08:00")
            self.disclose("009860", "2026-12-01", 2.02, 1)
            StorageClock.instant = datetime.fromisoformat("2026-12-02T07:15:00+08:00")
            self.disclose("016702", "2026-12-01", 2.02, 1)
            self.assertIsNone(self.storage.apply_nav_history(basis, [nav("2026-11-30", "2"), nav("2026-12-01", "2.02", "1")]))
        self.now = datetime(2026, 12, 1, 23, 30, tzinfo=timezone.utc)
        report = self.generate()
        self.assertEqual(report["as_of"], "2026-12-02T07:30:00+08:00")
        self.assertEqual([item["code"] for item in report["nav_updates"]], ["016702"])
        self.assertEqual([item["code"] for item in report["retroactive_verifications"]], ["009860"])
        self.assertIsNone(report["nav_update_summary"]["verified_profit"])

    def test_uncovered_year_and_unverified_close_do_not_inherit_fresh(self):
        _seed_sanitized_main_db(self.main)
        self.now = datetime.fromisoformat("2028-01-04T14:30:00+08:00")
        report = self.generate()
        ndx = next(item for item in report["market_quotes"] if item["symbol"] == "NDX")
        self.assertEqual(ndx["quality"], "calendar_unknown")
        self.assertTrue(all(fund["nav_period"]["status"] == "period_unknown" for fund in report["funds"]))
        self.assertTrue(all(fund["nav_period"]["target_nav_date"] is None for fund in report["funds"]))
        self.now = datetime.fromisoformat("2026-12-23T12:30:00+08:00")
        with patch.dict(UNVERIFIED_EARLY_CLOSES[CALENDAR_HK_STOCK], {"2026-12-23": time(12)}):
            brief = self.generate(key="unverified-close")
        hsi = next(item for item in brief["market_quotes"] if item["symbol"] == "HSI")
        self.assertEqual(hsi["quality"], "close_time_unverified")

    def test_old_gold_quote_keeps_stale_quality_during_lunch_break(self):
        self.holding("009860", "2026-12-01")
        self.now = datetime.fromisoformat("2026-12-02T11:45:00+08:00")
        quote = MarketQuote(
            symbol="AU9999", name="黄金", instrument_type="spot", market="GOLD_SGE", currency="CNY",
            last_price=900, previous_close=899, change_value=1, change_pct=0.11, trade_date="2026-11-27",
            quoted_at="2026-11-27T15:30:00+08:00", source="fixture", source_url="https://example.test",
            fetched_at="2026-11-27T15:30:00+08:00", warnings=[], payload={},
        )
        self.storage.save_market_quote_snapshot(quote)
        report = self.generate()
        gold = next(item for item in report["market_quotes"] if item["symbol"] == "AU9999")
        self.assertEqual(gold["quality"], "stale")
        self.storage.save_market_quote_snapshot(replace(
            quote, trade_date="2026-12-02", quoted_at="2026-12-02T11:30:00+08:00",
        ))
        updated = self.generate(key="same-day")
        self.assertEqual(next(item for item in updated["market_quotes"] if item["symbol"] == "AU9999")["quality"], "fresh")

        self.storage.record_data_source_run(
            source_key="fixture", job_type="market_quote", status="failed",
            started_at=self.now.isoformat(), completed_at=self.now.isoformat(),
            evidence={"failures": {"AU9999": "timeout"}},
        )
        failed = self.generate(key="failed-after-success")
        item = next(q for q in failed["market_quotes"] if q["symbol"] == "AU9999")
        self.assertEqual((item["snapshot_status"], item["quality"]), ("fresh", "failed"))

    def test_missing_nav_dates_are_bounded_with_summary(self):
        self.now = datetime.fromisoformat("2026-12-09T14:30:00+08:00")
        self.holding("009860", "2026-10-29")
        report = self.generate(key="long-gap")
        period = report["funds"][0]["nav_period"]
        self.assertEqual(len(period["missing_nav_dates"]), 5)
        self.assertGreater(period["missing_nav_total"], 20)
        self.assertEqual(period["missing_nav_truncated"], period["missing_nav_total"] - 5)
        self.assertEqual(period["missing_nav_dates"][-1]["nav_date"], "2026-12-08")
        self.assertTrue(all(item["status"] == "overdue" for item in period["missing_nav_dates"]))

    def test_post_hoc_marks_invalidated_basis_instead_of_awaiting_verification(self):
        self.holding("009860", "2026-12-01", confirmed=True)
        report = self.generate(key="basis-edit")
        holding_id = self.storage.get_all_holdings()[0]["id"]
        self.storage.update_holding(holding_id, {"amount": 1500})
        self.disclose("009860", "2026-12-02", 2.04, 2)
        check = self.service.get_daily_brief(report["id"])["post_hoc_check"][0]
        self.assertEqual(check["status"], "basis_invalidated")
        self.assertEqual(check["result"]["nav_date"], "2026-12-02")
        self.assertIsNone(check["result"]["daily_profit"])
