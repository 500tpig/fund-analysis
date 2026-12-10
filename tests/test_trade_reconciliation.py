"""Stage 16 receipt, cash handoff, and official-NAV reconciliation."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

import test_today_decision
from fund_analysis.portfolio_advisor.models import empty_profile_payload
from fund_analysis.portfolio_advisor.reconciliation import reconcile_funding
from fund_analysis.portfolio_advisor.tracking import build_tracking
from fund_analysis.simulation.rules import SHANGHAI
from fund_analysis.web.storage import LocalStorage

JOURNAL = "/api/personal-operations"
BASE = "/api/portfolio-analysis/decision"
BUY = {
    "confirmed": True, "code": "008401", "name": "脱敏申购样例 C", "side": "buy",
    "applied_on": "2026-12-02", "nav_date": "2026-12-02", "nav_date_evidence": "脱敏凭证",
    "confirmed_on": "2026-12-04", "paid_amount": "2000.00", "requested_amount": "2000.00",
    "fee": "2.00", "confirmed_nav": "2.00", "shares": "999.0000", "voucher_ref": "FIXTURE-BUY-01",
    "execution": "partial", "reason": "预算内先成交一部分", "budget_source": "one_time",
}


def nav(day, price):
    return {"FSRQ": f"2026-12-{day:02d}", "DWJZ": price}


class TradeReconciliationTest(unittest.TestCase):
    def setUp(self):
        # Reuse the decision fixture without repeating its test cases.
        fixture = test_today_decision.TodayDecisionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture

    def test_partial_buy_bidirectional_tracking_and_budget_replay(self):
        f = self.fixture
        f.activate()
        self.assertEqual(f.put_profile(operations_start_on="2026-12-01",
                                       channel_conditions=[f.channel()]).status_code, 200)
        report = f.decision("original")
        self.assertEqual(report["primary"]["kind"], "batch")
        with closing(sqlite3.connect(f.main)) as conn, conn:
            codes = [row[0] for row in conn.execute("SELECT code FROM holdings")]
            for code in codes:
                for row in (nav(1, "2"), nav(2, "2"), nav(3, "2.2"), nav(4, "2.1")):
                    LocalStorage._record_unit_nav(conn, code, row["FSRQ"], row["DWJZ"], None, row,
                                                  "2026-12-04T14:20:00+08:00")
        f.now = datetime(2026, 12, 4, 14, 20, tzinfo=SHANGHAI)
        pending = {"id": "fixture-pending", "label": "原待确认申购", "direction": "outflow",
                   "category": "pending_purchase", "status": "pending_confirmation",
                   "amount": "2000.00", "event_date": "2026-12-02", "fund_code": "008401"}
        self.assertEqual(f.put_profile(operations_start_on="2026-12-01", used_one_time_budget="1000",
                                       channel_conditions=[f.channel(in_transit_buy_amount="2000")],
                                       cash_events=[pending]).status_code, 200)
        payload = {**BUY, "decision_id": report["id"], "decision_action": "primary",
                   "cash_event_id": pending["id"], "channel_pending_included": True}
        response = f.client.post(JOURNAL, json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        oid = response.json()["id"]
        self.assertEqual(f.client.post(JOURNAL, json=payload).status_code, 409)
        self.assertEqual(f.client.post(JOURNAL, json={**payload, "voucher_ref": "FIXTURE-BUY-02"}).status_code, 409)
        self.assertEqual(f.client.get(JOURNAL, headers={"Origin": "https://elsewhere.example"}).status_code, 403)
        before = (test_today_decision._file_sha256(f.main), test_today_decision._file_sha256(f.sim))
        by_receipt = f.client.get(f"{BASE}/operations/{oid}/tracking").json()
        by_report = f.client.get(f"{BASE}/reports/{report['id']}/tracking").json()
        self.assertEqual(by_receipt, by_report)
        self.assertEqual(by_report["gaps"], [])
        self.assertEqual(by_report["results"]["actual"], {"profit": "5097.90", "return_pct": "2.27", "drawdown_pct": "2.17"})
        self.assertEqual(by_report["results"]["hold"]["profit"], "5000.00")
        self.assertEqual(by_report["fee_difference"], "-3.99")
        self.assertEqual(by_report["cash_minimum"]["actual"], "123000.00")

        after = f.decision("after-receipt")
        self.assertEqual(after["cash"]["shared_cash_pool"]["breakdown"]["remaining_one_time_budget"], "12000.00")
        self.assertEqual(after["allocation"]["pending"], "0.00")
        self.assertEqual(after["cash"]["scenarios"]["normal"]["total_outflow"], "0.00")
        self.assertEqual(after["cash"], f.decision("after-receipt-repeat")["cash"])
        self.assertEqual(report["cash"], f.decision("original")["cash"])
        self.assertEqual((test_today_decision._file_sha256(f.main), test_today_decision._file_sha256(f.sim)), before)

        saved = f.client.get(JOURNAL).json()["items"][0]
        fixed = f.client.put(f"{JOURNAL}/{oid}", json={**payload, "fee": "3.00", "paid_amount": "2001.00",
                             "expected_updated_at": saved["updated_at"]})
        self.assertEqual(fixed.status_code, 200, fixed.text)
        self.assertEqual(f.client.get(f"{BASE}/operations/{oid}/tracking").json()["total_fees"], "3.00")
        self.assertEqual(f.decision("after-correction")["cash"]["shared_cash_pool"]["breakdown"]["remaining_one_time_budget"],
                         "11999.00")

    def test_pending_redemption_settles_once_and_same_day_cash_requires_review(self):
        f = self.fixture
        f.activate()
        self.assertEqual(f.put_profile(operations_start_on="2026-12-01",
            cash_events=[{"id": "legacy-sell", "label": "旧赎回预计到账", "direction": "inflow",
                          "category": "pending_redemption", "status": "pending_arrival", "amount": "810",
                          "event_date": "2026-12-03", "fund_code": "008401"}]).status_code, 200)
        sell = {"confirmed": True, "code": "008401", "name": "境外宽基 C", "side": "sell",
                "applied_on": "2026-12-01", "nav_date": "2026-12-01", "nav_date_evidence": "脱敏凭证",
                "confirmed_on": "2026-12-02", "redemption_gross": "810", "fee": "10", "shares": "400",
                "confirmed_nav": "2.025", "voucher_ref": "FIXTURE-SELL-01", "cash_event_id": "legacy-sell",
                "execution": "different", "reason": "独立操作"}
        created = f.client.post(JOURNAL, json=sell)
        self.assertEqual(created.status_code, 201, created.text)
        waiting = f.decision("waiting-redemption")["cash"]["scenarios"]
        self.assertEqual(waiting["normal"]["total_inflow"], "800.00")
        self.assertEqual(waiting["without_pending"]["total_inflow"], "0.00")
        [row] = f.client.get(JOURNAL).json()["items"]
        url = f"{JOURNAL}/{row['id']}"
        receipt = {**sell, "received_on": "2026-12-02", "received_amount": "800",
                   "expected_updated_at": row["updated_at"]}
        self.assertEqual(f.client.put(url, json=receipt).status_code, 200)
        self.assertEqual(f.decision("review-starting-cash")["primary"]["kind"], "reconciliation")
        [row] = f.client.get(JOURNAL).json()["items"]
        receipt["expected_updated_at"] = row["updated_at"]
        self.assertEqual(f.client.put(url, json={**receipt, "cash_in_starting_balance": False}).status_code, 200)
        received = f.decision("received-redemption")["cash"]["scenarios"]
        self.assertEqual(received["normal"]["total_inflow"], "800.00")
        self.assertEqual(received["without_pending"]["total_inflow"], "800.00")
        [row] = f.client.get(JOURNAL).json()["items"]
        receipt["expected_updated_at"] = row["updated_at"]
        self.assertEqual(f.client.put(url, json={**receipt, "cash_in_starting_balance": True}).status_code, 200)
        self.assertEqual(f.decision("already-in-cash")["cash"]["scenarios"]["normal"]["total_inflow"], "0.00")

    def test_monthly_cutover_and_missing_voluntary_trade_inputs(self):
        profile = {**empty_profile_payload(), "operations_start_on": "2026-11-25",
                   "used_one_time_budget": "700", "used_monthly_budget": "500"}
        first = {**BUY, "id": 1, "budget_source": "monthly"}
        other = {**first, "id": 2, "confirmed_on": "2026-11-24", "applied_on": "2026-11-23"}
        settled = reconcile_funding(profile, [first, other], date(2026, 12, 4))
        self.assertEqual(settled["used_monthly_budget"], "2000.00")
        self.assertEqual(settled["used_one_time_budget"], "700.00")
        self.assertFalse(settled["reconciliation_gaps"])
        needs_input = reconcile_funding(profile, [{**first, "budget_source": None}], date(2026, 12, 4))
        self.assertTrue(needs_input["reconciliation_gaps"])

    def test_standalone_trade_compares_official_nav_and_fee(self):
        actual = {**BUY, "id": 3, "execution": "different", "reason": "独立操作"}
        outcome = build_tracking(report=None, action=None, operations=[actual], today="2026-12-04",
                                  load_history=lambda codes, start, end: {"008401": [
                                      nav(2, "2"), nav(3, "2.2"), nav(4, "2.1"),
                                  ]})
        self.assertEqual(outcome["results"]["hold"]["profit"], "0.00")
        self.assertEqual(outcome["results"]["actual"],
                         {"profit": "97.90", "return_pct": "4.90", "drawdown_pct": "4.55"})
        sold = {**actual, "side": "sell", "shares": "400", "redemption_gross": "800", "fee": "10"}
        sale = build_tracking(report=None, action=None, operations=[sold], today="2026-12-04",
                              load_history=lambda codes, start, end: {"008401": [nav(2, "2"), nav(3, "2.2"), nav(4, "2.1")]})
        self.assertEqual(sale["results"]["hold"], {"profit": "40.00", "return_pct": "5.00", "drawdown_pct": "4.55"})
        self.assertEqual(sale["results"]["actual"], {"profit": "-10.00", "return_pct": "-1.25", "drawdown_pct": "1.25"})
        gap = build_tracking(report=None, action=None, operations=[actual], today="2026-12-04",
                              load_history=lambda codes, start, end: {"008401": [
                                  nav(2, "2"), {**nav(3, "1.2"), "FHSP": "拆分"}, nav(4, "1.3"),
                              ]})
        self.assertEqual(gap["through_date"], "2026-12-02")
        self.assertTrue(gap["gaps"])

    def test_migrates_legacy_journal_in_place(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "legacy.db"
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute("""CREATE TABLE personal_operations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL, name TEXT NOT NULL,
                    side TEXT NOT NULL, applied_on TEXT, nav_date TEXT, nav_date_evidence TEXT,
                    confirmed_on TEXT, received_on TEXT, paid_amount TEXT, received_amount TEXT,
                    shares TEXT, reason TEXT, tags TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
                conn.execute("""INSERT INTO personal_operations
                    (code, name, side, paid_amount, tags, created_at, updated_at)
                    VALUES ('008401', '旧日记', 'buy', '100.00', '["原记录"]', 'old', 'old')""")
            [row] = LocalStorage(path).personal_operations()
            self.assertEqual((row["id"], row["paid_amount"], row["tags"], row["updated_at"]),
                             (1, "100.00", ["原记录"], "old"))
            self.assertIsNone(row["voucher_ref"])
            self.assertEqual(LocalStorage(path).personal_operations(), [row])


if __name__ == "__main__":
    unittest.main()
