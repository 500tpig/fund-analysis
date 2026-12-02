import contextlib
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from fund_analysis.fund_data import FundDataFetchError
from fund_analysis.simulation.acceptance import FIXTURE_CODE, at
from fund_analysis.simulation.rules import FIXTURE_QDII_C_V1
from fund_analysis.simulation.service import SimulationService
from fund_analysis.simulation.store import SimulationStore
from fund_analysis.web.app import create_app
from fund_analysis.web.storage import LocalStorage

BASE = "/api/personal-operations"
BUY = dict(code="990011", name="示例基金 A", side="buy", confirmed=True,
           applied_on="2026-11-06", nav_date="2026-11-09", nav_date_evidence="确认单载明 2026-11-09",
           confirmed_on="2026-11-10", paid_amount="1001.00", shares="800.0000",
           reason="按月投入", tags=["定投"])
SELL = dict(code="990011", name="示例基金 A", side="sell", confirmed=True,
            applied_on="2026-11-19", confirmed_on="2026-11-23", shares="800.0000",
            reason="预留下月学费", tags=["用款"])


def snapshot(path, exclude=()):
    with contextlib.closing(sqlite3.connect(path)) as conn:
        tables = conn.execute("SELECT name FROM sqlite_schema WHERE type='table'")
        return {name: conn.execute(f'SELECT * FROM "{name}" ORDER BY rowid').fetchall()
                for name, in tables if name not in exclude and not name.startswith("sqlite_")}


class JournalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.main, self.sim = (Path(tmp.name) / name for name in ("main.db", "sim.db"))
        self.storage = LocalStorage(self.main)
        self.market = Mock()
        self.client = TestClient(create_app(self.main, storage=self.storage, market_provider=self.market,
            simulation_db_path=self.sim, write_origin_hosts=["testserver"]))
        self.addCleanup(self.client.close)

    def test_journal_crud_isolated_from_populated_ledgers(self):
        code = BUY["code"]
        holding = self.storage.add_holding(dict(code=code, name=BUY["name"], amount=1000, shares="800", cost=950))
        nav_row = {"FSRQ": "2026-11-09", "DWJZ": "1.25", "LJJZ": "1.25", "JZZZL": "0"}
        self.storage.import_nav_baselines({
            "expected_holdings_sha256": self.storage.holdings_fingerprint(self.storage.get_all_holdings()),
            "items": [dict(code=code, name=BUY["name"], amount="1000.00", holding_profit="50.00",
                snapshot_date="2026-11-10", nav_date="2026-11-09", nav="1.25", source="虚构凭证",
                evidence={"nav_rows": [nav_row], "date_confirmation": "已核对"})]}, apply=True)
        self.storage.apply_nav_history(self.storage.get_nav_baselines()[0]["id"], [
            nav_row, {**nav_row, "FSRQ": "2026-11-10", "DWJZ": "1.30", "LJJZ": "1.30", "JZZZL": "4"}])
        self.assertTrue(self.storage.get_nav_daily_records(code))
        service = SimulationService(SimulationStore(self.sim, environment="fixture"))
        service.import_rule(FIXTURE_QDII_C_V1)
        account = service.create_account("init", now=at(2026, 10, 14, 9))[0]["id"]
        service.record_nav(FIXTURE_CODE, date(2026, 10, 9), "1.2000", now=at(2026, 10, 13, 18, 30))
        service.submit_order(account, "buy", side="buy", code=FIXTURE_CODE, amount="1000.00",
                             now=at(2026, 10, 14, 14))
        service.record_nav(FIXTURE_CODE, date(2026, 10, 14), "1.2500", now=at(2026, 10, 15, 20))
        service.settle(account, now=at(2026, 10, 16, 18))
        self.assertTrue(service.positions_view(account))
        def books():
            return snapshot(self.main, {"personal_operations"}), snapshot(self.sim)
        before = books()
        for payload in (BUY, SELL):
            response = self.client.post(BASE, json=payload)
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(books(), before)
        sell, buy = self.client.get(BASE, params={"code": code}).json()["items"]
        self.assertIsNone(sell["nav_date"])
        self.assertIsNone(sell["received_amount"])
        url = f"{BASE}/{sell['id']}"
        correction = {**SELL, "received_on": "2026-11-25", "received_amount": "1038.70",
                      "nav_date": "2026-11-20", "nav_date_evidence": "确认单载明 2026-11-20",
                      "expected_updated_at": sell["updated_at"]}
        self.assertEqual(self.client.put(url, json=correction).status_code, 200)
        self.assertEqual(books(), before)
        self.assertEqual(self.client.put(url, json=correction).status_code, 409)
        self.assertEqual(self.client.delete(url, params={"expected_updated_at": sell["updated_at"]}).status_code, 409)
        self.storage.delete_holding(holding)
        before = books()
        fixed, kept = self.client.get(BASE).json()["items"]
        self.assertEqual(kept, buy)
        self.assertEqual((fixed["received_amount"], fixed["shares"]), ("1038.70", "800.0000"))
        self.assertEqual(self.client.delete(url, params={"expected_updated_at": fixed["updated_at"]}).status_code, 200)
        self.assertEqual(books(), before)
        self.assertEqual(self.client.get(BASE).json()["items"], [buy])

    def test_history_uses_exact_published_unit_nav_without_a_holding(self):
        self.market.fetch_unit_nav_history.return_value = [
            {"FSRQ": "2026-11-19", "DWJZ": "1.2900", "LJJZ": "2.1000"},
            {"FSRQ": "2026-11-23", "DWJZ": "1.3100", "LJJZ": "2.1200"},
        ]
        path = "/api/funds/990011/unit-nav-history"
        window = {"start": "2026-11-18", "end": "2026-11-25"}
        response = self.client.get(path, params=window)
        self.assertEqual(response.json(), {"code": "990011", "points": [
            {"nav_date": "2026-11-19", "unit_nav": "1.2900"},
            {"nav_date": "2026-11-23", "unit_nav": "1.3100"},
        ]})
        self.market.fetch_unit_nav_history.assert_called_once_with("990011", *window.values())
        self.market.fetch_unit_nav_history.side_effect = FundDataFetchError("上游不可用")
        self.assertEqual(self.client.get(path, params=window).status_code, 502)
        self.assertEqual(self.client.post(BASE, json=SELL).status_code, 201)
        self.assertEqual(len(self.client.get(BASE).json()["items"]), 1)
        self.assertFalse(self.sim.exists())

    def test_rejects_incomplete_evidence_and_invalid_receipt_fields(self):
        for patch in ({"nav_date_evidence": " "}, {"nav_date": None}, {"applied_on": "2026-02-30"},
                      {"side": "other"}, {"code": "99001A"}, {"paid_amount": 1001},
                      {"paid_amount": "1.001"}, {"shares": "0"}, {"shares": "1.00001"},
                      {"shares": "1e2"}, {"confirmed": False}, {"received_amount": "5.00"}):
            with self.subTest(patch=patch):
                self.assertEqual(self.client.post(BASE, json={**BUY, **patch}).status_code, 422)
        self.assertEqual(self.client.post(BASE, json=BUY, headers={"Origin":"https://other.invalid"}).status_code, 403)
        self.assertEqual(self.client.get(BASE).json()["items"], [])
        self.assertFalse(self.sim.exists())

