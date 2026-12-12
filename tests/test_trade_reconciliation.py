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
        self.assertEqual(by_report["valuation_points"], 3)
        self.assertEqual(by_report["results"]["actual"], {"profit": "5097.90", "return_pct": "2.27", "drawdown_pct": "2.17"})
        self.assertEqual(by_report["results"]["hold"]["profit"], "5000.00")
        self.assertEqual(by_report["fee_difference"], "-3.99")
        self.assertEqual(by_report["cash_minimum"]["actual"], "123000.00")

        after = f.decision("after-receipt")
        self.assertEqual(len(after["tracking_basis"]["positions"]), len(codes))
        stale = next(p for p in after["tracking_basis"]["positions"] if p["code"] == BUY["code"])
        self.assertIsNone(stale["nav_date"])
        blocked = f.client.get(f"{BASE}/reports/{after['id']}/tracking").json()
        self.assertEqual(blocked["valuation_points"], 0)
        self.assertEqual(blocked["results"], {})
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

    def test_recurring_trade_needs_new_position_even_after_automatic_nav_roll(self):
        f = self.fixture
        f.activate()
        f.put_profile()
        code = BUY["code"]
        holding = next(h for h in f.store.get_all_holdings() if h["code"] == code)
        f.store.update_holding(holding["id"], {"shares": "500", "amount_nav_date": None})

        def position(key):
            report = f.decision(key)
            return next(p for p in report["tracking_basis"]["positions"] if p["code"] == code)

        self.assertEqual(position("shares-only")["shares"], "500")
        f.now = datetime(2026, 12, 4, 14, 20, tzinfo=SHANGHAI)
        receipt = {**BUY, "execution": "different", "budget_source": "recurring"}
        self.assertEqual(f.client.post(JOURNAL, json=receipt).status_code, 201)
        self.assertEqual(f.client.post(JOURNAL, json=receipt).status_code, 409)
        self.assertEqual(f.store.get_holding(holding["id"])["shares"], "500")
        f.store.update_holding(holding["id"], {"theme": "只改备注"})
        self.assertIsNone(position("after-recurring")["shares"])
        self.assertEqual(position("shares-only")["shares"], "500")
        # 未设置现金接账日时，早于最近 100 条的成交仍然改变持仓。
        for _ in range(100):
            f.store.write_operation(dict(code="010101", name="其他基金", side="buy", paid_amount="100", tags=[]))
        self.assertIsNone(position("older-receipt")["shares"])

        history = [nav(1, "2"), nav(2, "2"), nav(3, "2.2"), nav(4, "2.1")]

        def confirm(amount, snapshot_day, nav_day):
            doc = {
                "expected_holdings_sha256": f.store.holdings_fingerprint(f.store.get_all_holdings()),
                "items": [{"code": code, "name": holding["name"], "amount": amount, "holding_profit": "0",
                           "source": "隔离样例", "snapshot_date": snapshot_day, "nav_date": nav_day,
                           "nav": "2", "evidence": {"nav_rows": history}}],
            }
            self.assertEqual(f.store.import_nav_baselines(doc), f.store.import_nav_baselines(doc, apply=True))
            baseline = f.store.get_nav_baselines()[0]
            self.assertIsNone(f.store.apply_nav_history(baseline["id"], history))

        confirm("1000", "2026-12-01", "2026-12-01")
        self.assertEqual(f.store.get_holding(holding["id"])["amount_nav_date"], "2026-12-04")
        rolled = position("automatic-roll")
        self.assertIsNone(rolled["nav_date"])
        self.assertIsNone(rolled["shares"])
        f.store.update_holding(holding["id"], {"cost": 888})
        self.assertIsNone(position("invalidated-roll")["nav_date"])
        confirm("2998", "2026-12-04", "2026-12-02")
        self.assertEqual(position("reconfirmed"), {
            "code": code, "amount": 3147.9, "nav_date": "2026-12-04", "shares": None,
        })
        report = f.decision("reconfirmed")
        tracked = f.service.track_decision(
            lambda *_: history, report_id=report["id"], action="primary",
        )
        self.assertEqual(tracked["gaps"], [])
        self.assertEqual(tracked["valuation_points"], 1)
        self.assertEqual(tracked["results"]["hold"]["profit"], "0.00")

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

    def test_reconciliation_edge_cases_do_not_drop_outflow_or_forge_channel(self):
        profile = {
            **empty_profile_payload(),
            "operations_start_on": "2026-12-01",
            "cash_verified_at": "2026-12-04",
            "cash_events": [{
                "id": "ev-settled", "label": "已入起点赎回", "direction": "inflow",
                "category": "pending_redemption", "status": "pending_arrival",
                "amount": "500.00", "event_date": "2026-12-03", "fund_code": "008401",
                "included_in_starting_cash": True,
            }],
            "recurring_plans": [{
                "id": "plan-1", "fund_code": "008401", "fund_name": "测试基",
                "amount": "300.00", "frequency": "daily_trading", "status": "active",
                "today_occupied_amount": "200.00", "today_included_in_starting_cash": False,
            }],
            "channel_conditions": [{
                "fund_code": "008401", "verified_at": "2026-12-04",
                "today_used_amount": "600.00", "today_used_included_in_starting_cash": False,
                "in_transit_buy_amount": "0.00",
            }],
        }
        ops = [
            {
                **BUY, "id": 10, "applied_on": "2026-12-04", "confirmed_on": "2026-12-04",
                "paid_amount": "100.00", "budget_source": "recurring", "recurring_plan_id": "plan-1",
                "cash_in_starting_balance": False, "channel_usage_included": True,
                "voucher_ref": "REC-10",
            },
            {
                **BUY, "id": 11, "code": "096001", "applied_on": "2026-12-02", "confirmed_on": "2026-12-03",
                "paid_amount": "1000.00", "budget_source": "one_time", "voucher_ref": "UNREG-11",
            },
            {
                "id": 12, "code": "008401", "name": "测试基", "side": "sell",
                "applied_on": "2026-12-01", "confirmed_on": "2026-12-02", "received_on": None,
                "redemption_gross": "500.00", "fee": "0.00", "voucher_ref": "SELL-12",
                "cash_event_id": "ev-settled",
            },
            {
                "id": 13, "code": "008401", "name": "测试基", "side": "sell",
                "applied_on": "2026-12-03", "confirmed_on": None, "received_on": "2026-12-04",
                "received_amount": "300.00", "voucher_ref": "SELL-13",
            },
        ]
        settled = reconcile_funding(profile, ops, date(2026, 12, 4))
        # 定投原 200 未含起点，凭证只覆盖 100，计划只应跳过 100（余量 200 仍按计划扣款）
        self.assertEqual(settled["recurring_plans"][0]["today_occupied_amount"], "100.00")
        # 渠道手填 600 未含起点，减去凭证 100 与定投占额 200 后，应为残余 300 生成补扣事件
        residual = [ev for ev in settled["cash_events"] if ev["id"] == "channel-journal-008401"]
        self.assertEqual(len(residual), 1)
        self.assertEqual(residual[0]["amount"], "300.00")
        # 未登记渠道 096001 不应被注入 channel_conditions，而应计入 reconciled_batches
        self.assertEqual([ch["fund_code"] for ch in settled["channel_conditions"]], ["008401"])
        self.assertEqual(settled["reconciled_batches"][0]["fund_code"], "096001")
        # 已入起点赎回缺到账日、以及接账日后漏填确认日的卖出均应触发 gaps
        self.assertTrue(any("已含在起点现金中" in g for g in settled["reconciliation_gaps"]))
        self.assertTrue(any("#13" in g for g in settled["reconciliation_gaps"]))

    def test_tracking_revalues_opening_offsets_cash_event_and_fetches_stale_code(self):
        report = {
            "id": "decision_0000000000000001",
            "as_of": "2026-12-02T14:00:00+08:00",
            "primary": {"status": "wait", "kind": "hold", "reason": "观望"},
            "cash": {
                "scenarios": {
                    "normal": {
                        "min_balance": "8000.00",
                        "daily": [{
                            "date": "2026-12-02",
                            "intraday_min_balance": "8000.00",
                            "events": [{
                                "event_id": "pending-buy-1", "category": "pending_purchase",
                                "direction": "outflow", "amount": "2000.00",
                            }],
                        }],
                    },
                },
            },
            "tracking_basis": {
                "starting_cash": "10000.00",
                "positions": [{"code": "008401", "amount": "10000.00", "shares": "5000.0000", "nav_date": "2026-11-30"}],
                "journal_ids": [],
            },
        }
        op = {**BUY, "id": 20, "cash_event_id": "pending-buy-1", "execution": "different", "reason": "独立买入"}
        outcome = build_tracking(
            report=report, action="primary", operations=[op], today="2026-12-04",
            load_history=lambda codes, start, end: {
                "008401": [
                    {"FSRQ": "2026-11-28", "DWJZ": "1.8", "FHSP": "分红"},
                    {"FSRQ": "2026-11-30", "DWJZ": "2.0"},
                    nav(2, "2.2"), nav(3, "2.2"), nav(4, "2.2"),
                ],
            },
        )
        # 11-28 历史分红不应截断 12-02~12-04 观察期；11-30 到 12-02 决策前涨跌不应串入 hold 收益
        self.assertEqual(outcome["through_date"], "2026-12-04")
        self.assertEqual(outcome["results"]["hold"]["profit"], "0.00")
        # 关联的 pending-buy-1 (2000) 已在 daily 中扣过，actual 最低现金不应重复再扣 2000
        self.assertEqual(outcome["cash_minimum"]["actual"], "8000.00")

        # 买入超出现金起点时应报告 gap 而非算负现金收益
        overspend = {**BUY, "id": 21, "paid_amount": "12000.00", "confirmed_nav": "2.2", "shares": "5000.0000",
                     "execution": "different", "reason": "超额买入"}
        bad = build_tracking(
            report=report, action="primary", operations=[overspend], today="2026-12-04",
            load_history=lambda codes, start, end: {"008401": [nav(2, "2.2"), nav(3, "2.2")]},
        )
        self.assertNotIn("actual", bad["results"])
        self.assertTrue(any("超出快照期初现金" in g for g in bad["gaps"]))

    def test_validation_and_put_side_switch(self):
        f = self.fixture
        # 无凭证号时也应拒绝日期倒置
        bad_dates = {
            "confirmed": True, "code": "008401", "name": "测试基", "side": "buy",
            "applied_on": "2026-12-04", "confirmed_on": "2026-12-02", "paid_amount": "100.00",
        }
        self.assertEqual(f.client.post(JOURNAL, json=bad_dates).status_code, 422)
        # 卖出到账净额大于赎回毛额（即使无手续费）应被拒绝
        bad_sell = {
            "confirmed": True, "code": "008401", "name": "测试基", "side": "sell",
            "redemption_gross": "800.00", "received_amount": "900.00",
        }
        self.assertEqual(f.client.post(JOURNAL, json=bad_sell).status_code, 422)
        # PUT 局部改买卖方向不应因回填旧买入专属字段触发 422
        created = f.client.post(JOURNAL, json={
            "confirmed": True, "code": "008401", "name": "测试基", "side": "buy",
            "applied_on": "2026-12-02", "paid_amount": "1000.00",
            "requested_amount": "1000.00", "budget_source": "one_time",
        })
        self.assertEqual(created.status_code, 201, created.text)
        [saved] = f.client.get(JOURNAL).json()["items"]
        switched = f.client.put(f"{JOURNAL}/{saved['id']}", json={
            "confirmed": True, "code": "008401", "name": "测试基", "side": "sell",
            "applied_on": "2026-12-02", "received_amount": "900.00",
            "expected_updated_at": saved["updated_at"],
        })
        self.assertEqual(switched.status_code, 200, switched.text)


if __name__ == "__main__":
    unittest.main()
