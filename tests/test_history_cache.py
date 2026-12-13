from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from fund_analysis.fund_data import CHINA_TZ, DailySeries, FundDataFetchError
from fund_analysis.history_cache import HistoryCache, _closed_day
from fund_analysis.web.app import create_app
from fund_analysis.web.storage import LocalStorage


class HistoryCacheTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.main = Path(temp.name) / "main.db"
        self.cache = HistoryCache(self.main)
        self.start = date(2026, 11, 10)
        self.end = date(2026, 12, 11)
        clock = patch("fund_analysis.history_cache.datetime")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.clock.now.return_value = datetime(2026, 12, 10, 18, tzinfo=CHINA_TZ)

    def test_http_shared_history_restart_and_502(self):
        storage = LocalStorage(self.main)
        storage.add_holding({"code": "016665", "name": "基金", "amount": 1000})
        before = self.main.read_bytes()
        app = create_app(self.main, storage=storage)
        provider = app.state.curve_provider
        provider._today = self.end
        self.assertFalse(self.cache.path.exists())
        provider._fetch_ping_history = Mock(return_value=[("2026-12-09", 1), ("2026-12-10", 1.1)])
        provider._fetch_csindex_daily = Mock(return_value=[("2026-12-09", 100), ("2026-12-10", 105)])
        provider._fetch_index_kline = Mock(side_effect=AssertionError("duplicate benchmark"))
        url = "/api/funds/016665/performance?range=1y&benchmark=000300"
        with TestClient(app) as client:
            market = client.get("/api/market-quotes/CSI300/history?range=1y")
            self.assertEqual(market.status_code, 200)
            result = client.get(url).json()
            self.assertEqual(result["benchmark"]["points"][-1]["return_pct"], 5)
            risk = client.get("/api/funds/portfolio-risk").json()
            self.assertEqual(risk["funds"][0]["nav_point_count"], 2)
            self.assertEqual(provider._fetch_ping_history.call_count, 1)
        self.assertEqual(self.main.read_bytes(), before)
        app = create_app(self.main, storage=storage)
        provider = app.state.curve_provider
        provider._today = self.end
        provider._text_getter = Mock(side_effect=OSError("502"))
        provider._json_getter = Mock(side_effect=OSError("502"))
        with TestClient(app) as client:
            self.assertEqual(client.get(url).json(), result)
            provider._text_getter.assert_not_called()
            provider._json_getter.assert_not_called()
            self.clock.now.return_value = datetime(2026, 12, 11, 18, tzinfo=CHINA_TZ)
            stale = client.get(url).json()
            self.assertEqual(stale["points"], result["points"])
            self.assertEqual(stale["end_date"], "2026-12-10")
            self.assertIn("沿用缓存", stale["warnings"][0])
            risk = client.get("/api/funds/portfolio-risk").json()
            self.assertIn("沿用缓存", risk["basis"]["note"])
            self.assertEqual(provider._text_getter.call_count, 1)
            self.assertEqual(client.get("/api/funds/999999/performance").status_code, 502)
            self.assertEqual(client.get("/api/market-quotes/NDX/history").status_code, 502)

    def test_prefix_tail_and_same_key_concurrency(self):
        def load(start):
            return self.cache.load("index:1.000300", start, self.end, fetch)
        fetch = Mock(return_value=DailySeries([("2026-12-10", 100), ("2026-12-11", 999)], "index"))
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(load, [self.start] * 8))
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(results[0].points, [("2026-12-10", 100)])
        fetch.return_value = DailySeries([("2026-10-10", 80)], "index")
        earlier = date(2026, 10, 1)
        self.assertEqual(len(load(earlier).points), 2)
        self.assertLess(fetch.call_args.args[1], self.end)
        self.clock.now.return_value = datetime(2026, 12, 11, 18, tzinfo=CHINA_TZ)
        fetch.return_value = DailySeries([("2026-12-10", 101), ("2026-12-11", 104)], "index")
        self.assertEqual(load(earlier).points, [("2026-10-10", 80), ("2026-12-10", 101), ("2026-12-11", 104)])
        fetch.assert_called_with(date(2026, 12, 10), self.end)

    def test_official_disclosure_breaks_cooldown_and_basis_is_never_spliced(self):
        with closing(sqlite3.connect(self.main)) as db, db:
            db.execute("CREATE TABLE fund_market_snapshots (code TEXT, nav_date TEXT)")
            db.execute("INSERT INTO fund_market_snapshots VALUES ('016665', '2026-12-09')")
        fetch = Mock(return_value=DailySeries([("2026-12-09", 2)], "ping", "accumulated_nav"))
        def load():
            return self.cache.load("fund:016665", self.start, self.end, fetch)
        load()
        load()
        self.assertEqual(fetch.call_count, 1)
        with closing(sqlite3.connect(self.main)) as db, db:
            db.execute("UPDATE fund_market_snapshots SET nav_date='2026-12-10'")
        fetch.return_value = DailySeries([("2026-12-10", 1.1)], "lsjz", "unit_nav")
        series = load()
        self.assertEqual(series.points, [("2026-12-10", 1.1)])
        fetch.assert_called_with(self.start, date(2026, 12, 10))
        self.assertIn("单位净值", load().warnings[0])

    def test_failed_expansion_reuses_partial_window_until_retry(self):
        fetch = Mock(return_value=DailySeries([("2026-12-10", 100)], "index"))
        self.cache.load("index:1.000300", self.start, self.end, fetch)
        fetch.side_effect = FundDataFetchError("502")
        for _ in range(2):
            series = self.cache.load("index:1.000300", date(2026, 9, 1), self.end, fetch)
            self.assertIn("沿用缓存", series.warnings[0])
        self.assertEqual(fetch.call_count, 2)
        self.clock.now.return_value = datetime(2026, 12, 10, 18, 16, tzinfo=CHINA_TZ)
        fetch.side_effect = None
        fetch.return_value = DailySeries([("2026-09-02", 90)], "index")
        recovered = self.cache.load("index:1.000300", date(2026, 9, 1), self.end, fetch)
        self.assertEqual(len(recovered.points), 2)
        self.assertFalse(recovered.warnings)

    def test_qdii_weekend_waits_for_disclosure_window(self):
        with closing(sqlite3.connect(self.main)) as db, db:
            db.execute("CREATE TABLE fund_market_snapshots (code TEXT, nav_date TEXT)")
            db.execute("INSERT INTO fund_market_snapshots VALUES ('123456', '2026-12-10')")
            db.execute("CREATE TABLE fund_valuation_profiles (code TEXT, calendar TEXT, nav_disclosure_rule TEXT)")
            db.execute("INSERT INTO fund_valuation_profiles VALUES ('123456', 'US_STOCK', 'qdii_next_day_night')")
        fetch = Mock(return_value=DailySeries([("2026-12-10", 2)], "ping", "accumulated_nav"))
        for day in (12, 13, 14):
            self.clock.now.return_value = datetime(2026, 12, day, 17, tzinfo=CHINA_TZ)
            self.cache.load("fund:123456", self.start, date(2026, 12, day), fetch)
        self.assertEqual(fetch.call_count, 1)
        self.clock.now.return_value = datetime(2026, 12, 14, 20, tzinfo=CHINA_TZ)
        fetch.return_value = DailySeries([("2026-12-11", 2.1)], "ping", "accumulated_nav")
        history = self.cache.load("fund:123456", self.start, date(2026, 12, 14), fetch)
        self.assertEqual(history.points[-1], ("2026-12-11", 2.1))

    def test_market_cutoffs(self):
        friday = date(2026, 12, 11)
        thursday = date(2026, 12, 10)
        now = datetime(2026, 12, 11, 15, 10, tzinfo=CHINA_TZ)
        self.assertEqual(_closed_day("index:1.000300", now), friday)
        for key in ("index:100.HSI", "index:100.NDX100", "index:118.AU9999"):
            self.assertEqual(_closed_day(key, now), thursday)
        self.assertEqual(_closed_day("index:100.NDX100", now.replace(day=12, hour=6)), friday)

    def test_isolation_and_intraday(self):
        with self.assertRaises(ValueError):
            create_app(self.main, portfolio_analysis_db_path=self.cache.path)
        provider = create_app(self.main).state.curve_provider
        provider._json_getter = Mock(side_effect=OSError("502"))
        with self.assertRaises(FundDataFetchError):
            provider.fetch_intraday("016665")
        self.assertFalse(self.cache.path.exists())
        self.assertFalse(self.main.exists())
