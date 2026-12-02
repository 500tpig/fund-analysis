from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import ai_news_fixture
from ai_analysis_fixture import AS_OF, BAIT, DOMESTIC, fingerprints, seed
from fund_analysis.ai_analysis.service import AnalysisService, ModelReply, NotAccepted, encode, local_model
from fund_analysis.simulation.acceptance import FIXTURE_CODE, at
from fund_analysis.simulation.store import utc_text
from fund_analysis.simulation.strategy import default_fixture_strategy
from fund_analysis.web.app import create_app


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sim, self.quotes, self.account = seed(self.root)
        self.now = AS_OF
        self.requests: list[dict] = []
        self.ai = self.service()
        self.client = TestClient(create_app(
            self.quotes, simulation_service=self.sim, analysis_service=self.ai,
            write_origin_hosts=["testserver"],
        ))
        self.addCleanup(self.client.close)
        self.url = f"/api/simulation/analysis/{self.account}"

    async def record_model(self, payload):
        self.requests.append(payload)
        return await local_model(payload)

    def service(self, **kwargs):
        options = {"model": self.record_model, "clock": lambda: self.now} | kwargs
        return AnalysisService(self.sim, self.quotes, self.root / "ai.db", **options)

    def post(self, key, *, code=None, report=None, topic="pending"):
        response = self.client.post(
            f"{self.url}/{report}/follow-up" if report else self.url,
            headers={"Idempotency-Key": key},
            json={"topic": topic} if report else {"code": code},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def attempts(self):
        with closing(self.ai.connect()) as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM attempts ORDER BY rowid")]

    def fact(self, report, label):
        return next(fact for fact in report["facts"].values() if fact["label"] == label)

    def test_account_and_fund_numbers_trace_to_raw_rows_with_no_business_writes(self):
        before = fingerprints(self.sim.store.path, self.quotes)
        self.assertEqual(self.client.get(self.url).json()["items"], [])
        self.assertEqual(self.requests, [])
        report = self.post("initial")
        account = self.sim.account_view(self.account)
        self.assertEqual(report["analysis"]["status"], "ok")
        for label, value in [
            ("模拟总资产", account["balances"]["total"]),
            ("可用现金", account["balances"]["available"]),
            ("模拟累计盈亏", account["profit"]),
            ("当前回撤", account["drawdown"]),
            ("待处理订单", str(account["pending_order_count"])),
            ("待确认", "1"),
            ("赎回应收", "128.05"),
            ("赎回待到账", "1"),
            (f"{FIXTURE_CODE} 官方净值涨跌", "0.0"),
        ]:
            self.assertEqual(self.fact(report, label)["value"], value)
        self.assertEqual(report["coverage"], {"priced": 1, "total": 2, "amount_ratio": None})
        position = next(p for p in self.sim.positions_view(self.account) if p["code"] == FIXTURE_CODE)
        fund = self.post("fund", code=FIXTURE_CODE)
        self.assertEqual(fund["coverage"], {"priced": 1, "total": 1, "amount_ratio": "1"})
        fact = self.fact(fund, f"{FIXTURE_CODE} {position['name']} · 模拟市值")
        ref = fund["evidence"][fact["evidence_ids"][-1]]
        with self.sim.store.read(readonly=True) as conn:
            raw = conn.execute("SELECT value, nav_date FROM snapshots WHERE id = ?",
                               (ref["record"].split("/")[-1],)).fetchone()
            self.assertEqual(raw["nav_date"], fact["date"])
            self.assertEqual(Decimal(fact["value"]), Decimal(raw["value"]) * Decimal(position["shares"]))
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("DELETE FROM ledger_events")
        self.assertEqual(self.fact(report, "已估值持仓小计")["value"], fact["value"])
        followup = self.post("ask", report="initial")
        self.assertEqual((followup["as_of"], followup["facts"], followup["evidence"]),
                         (report["as_of"], report["facts"], report["evidence"]))
        self.assertIn("教学示例", followup["follow_up"]["selection"]["learning"]["example"])
        self.assertEqual(self.client.get(f"{self.url}/initial").json()["follow_up"], followup["follow_up"])
        self.assertEqual(self.post("ask", report="initial")["follow_up"], followup["follow_up"])
        self.assertEqual(len(self.requests), 3)
        data = encode(self.requests) + encode(self.attempts())
        for secret in (BAIT, self.account, "70120659.21", "1234567.89", raw["nav_date"] + "?",
                       ref["record"], "https://", "order_id", "ledger_events"):
            self.assertNotIn(secret, data)
        self.assertEqual(fingerprints(self.sim.store.path, self.quotes), before)
        self.assertTrue(all(a["settled_cents"] == 12 for a in self.attempts()))

    def test_qdii_market_clock_conflicts_and_frozen_report(self):
        # Add a future disclosure before the old analysis request; availability filters it out.
        self.sim.record_nav(FIXTURE_CODE, date(2026, 10, 21), "1.3250", now=at(2026, 10, 22, 19))
        old = self.post("old")
        gaps = {gap["reason"]: gap for gap in old["gaps"].values()}
        conflicts = [old["evidence"][ref] for ref in gaps["nav_conflict"]["evidence_ids"]]
        self.assertEqual({r["details"].get("单位净值") for r in conflicts} - {None}, {"1.2600", "1.2700"})
        self.assertIsNone(self.fact(old, f"{FIXTURE_CODE} 盘中估值参考")["date"])
        self.assertEqual(self.fact(old, f"{FIXTURE_CODE} 模拟单位净值")["value"], "1.3000")
        self.assertEqual(self.fact(old, f"{DOMESTIC} 模拟申购")["value"], "规则暂停")
        evidence = {item["record"]: item for item in old["evidence"].values()}
        ndx = evidence["market_quote_snapshots/NDX"]["details"]
        self.assertEqual(ndx["市场时段"], "交易中")
        self.assertTrue(ndx["报价时间"].endswith("-04:00"))
        self.assertEqual(evidence["market_quote_snapshots/HSI"]["status"], "stale")
        self.assertEqual(evidence["market_quote_snapshots/CSI_BANKS"]["details"]["市场时段"], "已收盘")
        self.assertEqual(evidence["market_quote_snapshots/USDCNY_PARITY"]["details"]["市场交易日"], "2026-10-21")
        self.assertEqual(old["valid_until"], utc_text(at(2026, 10, 21, 21, 54)))
        self.assertIn("fx_contribution", gaps)
        # A price correction before expiry invalidates follow-ups immediately.
        with closing(sqlite3.connect(self.quotes)) as conn, conn:
            conn.execute("UPDATE market_quote_snapshots SET change_pct = 5 WHERE symbol = 'NDX'")
        changed = self.post("expired-ask", report="old")
        self.assertTrue(changed["expired"])
        self.assertEqual(changed["follow_up"]["status"], "expired")
        self.assertEqual(changed["facts"], old["facts"])
        self.assertEqual(len(self.requests), 1)
        self.now = at(2026, 10, 22, 20)
        new = self.post("fresh", code=FIXTURE_CODE)
        self.assertEqual(self.fact(new, f"{FIXTURE_CODE} 模拟单位净值")["value"], "1.3250")
        self.now = at(2027, 1, 4, 21)
        cross_year = self.post("new-year", code=FIXTURE_CODE)
        self.assertIn("calendar_unknown", {gap["reason"] for gap in cross_year["gaps"].values()})
        self.assertEqual(self.fact(self.ai.report(self.account, "old"), f"{FIXTURE_CODE} 模拟单位净值")["value"], "1.3000")

    def test_complete_account_preserves_zero_and_uses_same_ledger_valuation(self):
        self.now = at(2026, 10, 21, 18, 1)
        report = self.post("complete")
        self.assertEqual(report["coverage"], {"priced": 2, "total": 2, "amount_ratio": "1"})
        self.assertEqual(self.fact(report, "模拟总资产")["value"], "200038.05")
        self.assertEqual(self.fact(report, "模拟累计盈亏")["value"], "38.05")
        self.assertEqual(self.fact(report, "当前回撤")["value"], "0.000000")

    def test_candidate_plan_preserves_conflicts_and_separates_related_news(self):
        self.now = ai_news_fixture.AS_OF
        self.ai.news = ai_news_fixture.catalogue()
        before = fingerprints(self.sim.store.path, self.quotes)
        report = self.post("news-account")
        plan = report["candidate_plan"]
        self.assertEqual(report["analysis"]["status"], "ok")
        self.assertFalse(report["expired"])
        self.assertEqual(report["valid_until"], utc_text(at(2026, 12, 1, 21, 53)))
        events = {event["label"]: event["evidence_ids"] for event in plan["events"]}
        evidence = report["evidence"]
        self.assertEqual(len(events["11 月中国制造业 PMI"]), 2)  # two claims, one mirror discarded
        disagreement = events["隔离样例 · 美国基准事件"]
        self.assertEqual([evidence[ref]["status"] for ref in disagreement], ["conflict", "conflict"])
        self.assertEqual({evidence[ref]["record"] for ref in disagreement}, {"同一指标 · 100", "同一指标 · 101"})
        self.assertNotIn("隔离样例 · ETF 季节性页", events)
        self.assertNotIn("隔离样例 · 截止后发布", events)
        self.assertNotIn("隔离样例 · 截止后取得", events)
        background = events["隔离样例 · 其他基金同名报道"][0]
        self.assertEqual(evidence[background]["status"], "news_background")
        blocked = events["隔离样例 · 原文不可读"][0]
        self.assertEqual(evidence[blocked]["status"], "news_blocked")
        history = evidence[events["016665 三季报"][0]]
        self.assertEqual((history["status"], history["details"]["持仓披露时点"]), ("news_historical", "2026-09-30"))
        japan = evidence[events["日本银行 11 月讲话"][0]]["details"]
        self.assertEqual((japan["发布时间"], japan["时间精度"]), ("2026-11-30", "日期"))

        funds = {fund["code"]: fund["candidates"] for fund in plan["funds"]}
        options = funds[FIXTURE_CODE]
        self.assertEqual([item["label"] for item in options], ["持有", "加仓", "减仓", "分批建仓", "观察"])
        self.assertEqual([item["label"] for item in options if item["status"] == "可观察"], ["观察"])
        self.assertGreaterEqual(len(plan["personal_gaps"]), 6)
        self.assertIn("0.50%", options[2]["fees"])
        for item in options:
            self.assertTrue(all(item[field] for field in ("basis", "counterargument", "fees", "constraints", "invalidation")))
            self.assertIn("冲突", item["basis"])
            self.assertTrue(set(disagreement) <= set(item["evidence_ids"]))
            self.assertTrue({background, blocked}.isdisjoint(item["evidence_ids"]))
            self.assertNotIn("amount", item)
            self.assertNotIn("shares", item)
        self.assertTrue(all(set(disagreement).isdisjoint(item["evidence_ids"]) for item in funds[DOMESTIC]))
        self.assertEqual(fingerprints(self.sim.store.path, self.quotes), before)

    def test_candidate_snapshot_cutoff_replay_and_news_text_outside_model(self):
        self.now = ai_news_fixture.AS_OF
        baseline = self.post("pre-news", code=FIXTURE_CODE)
        self.ai.news = ai_news_fixture.catalogue("http://testserver")
        self.assertNotIn("candidate_plan", self.ai.report(self.account, baseline["id"]))
        old = self.post("news-old", code=FIXTURE_CODE)
        self.assertEqual(self.requests[-1], self.requests[-2])
        with TestClient(ai_news_fixture.with_news_source(self.client.app)) as browser_app:
            original = browser_app.get("/stage9-source").text
            self.assertIn("STAGE9_ARTICLE_ONLY", original)
            self.assertIn("同一指标 100", original)
            self.assertIn("同一指标 101", browser_app.get("/stage9-source?edition=b").text)
            self.assertEqual(browser_app.get("/stage9-source?edition=blocked").status_code, 403)
        self.assertNotIn("STAGE9_ARTICLE_ONLY", encode(old) + encode(self.requests))
        followup = self.post("news-followup", report=old["id"])
        self.assertEqual(followup["candidate_plan"], old["candidate_plan"])
        self.now += timedelta(minutes=2)
        frozen = self.client.get(f"{self.url}/{old['id']}").json()
        self.assertTrue(frozen["expired"])
        self.assertEqual((frozen["candidate_plan"], frozen["evidence"]), (old["candidate_plan"], old["evidence"]))
        new = self.post("news-new", code=FIXTURE_CODE)
        events = {event["label"] for event in new["candidate_plan"]["events"]}
        self.assertTrue({"隔离样例 · 截止后发布", "隔离样例 · 截止后取得"} <= events)
        self.now = at(2026, 12, 1, 21, 53)
        self.assertTrue(self.ai.report(self.account, new["id"])["expired"])

    def test_failed_model_leaves_fixed_strategy_runnable(self):
        async def failure(_):
            raise RuntimeError("fixture")
        self.ai.model = failure
        self.assertEqual(self.post("failed")["analysis"]["status"], "model_failed")
        day = date(2026, 10, 28)
        self.sim.import_strategy_version(default_fixture_strategy(self.account, day, [FIXTURE_CODE]),
                                         now=at(2026, 10, 28, 13))
        for fund in (FIXTURE_CODE, DOMESTIC):
            self.sim.record_nav(fund, date(2026, 10, 26), "1.3200", now=at(2026, 10, 27, 20))
        self.sim.run_cycle(self.account, now=at(2026, 10, 28, 14))
        runs = self.sim.list_runs(self.account)["items"]
        self.assertEqual(runs[0]["cycle_date"], day.isoformat())
        self.assertEqual(runs[0]["status"], "completed")
        self.assertEqual(len(self.attempts()), 1)

    def test_route_and_input_scope(self):
        blocked = self.client.get(self.url, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(self.client.get(self.url).headers["cache-control"], "no-store")
        self.assertEqual(self.client.post(self.url, headers={"Idempotency-Key": "bad"},
                                          json={"prompt": BAIT}).status_code, 422)
        self.assertEqual(self.client.post(self.url, headers={"Idempotency-Key": "outside"},
                                          json={"code": "987654"}).status_code, 404)
        self.assertEqual(self.requests, [])
        self.post("once")
        self.assertEqual(self.client.get("/api/simulation/analysis/other/once").status_code, 404)
        self.assertEqual(self.client.post(self.url, headers={"Idempotency-Key": "once"},
                                          json={"code": FIXTURE_CODE}).status_code, 409)
        with TestClient(create_app(self.quotes, simulation_service=self.sim)) as disabled:
            self.assertEqual(disabled.get(self.url).status_code, 404)
            self.assertNotIn("analysis_enabled", disabled.get("/api/simulation/accounts").json())

    def test_invalid_response_timeout_and_cost_unknown_keep_original_facts(self):
        self.post("original")
        self.post("answer", report="original")
        valid = self.ai.report(self.account, "original")["facts"]

        async def invalid(_):
            return ModelReply("RAW_MODEL_OUTPUT_STAGE8_BAIT", 20, 12)

        async def invented(payload):
            good = json.loads((await local_model(payload)).body)
            good["fact_ids"] = ["999999"]
            return ModelReply(encode(good), 100, 12)

        async def wrong_relation(payload):
            good = json.loads((await local_model(payload)).body)
            good["explanations"][0]["evidence_ids"] = []
            return ModelReply(encode(good), 100, 12)

        async def order(payload):
            good = json.loads((await local_model(payload)).body)
            good["order"] = {"action": "buy", "amount": 300}
            return ModelReply(encode(good), 100, 12)

        async def timeout(_):
            await asyncio.sleep(2)

        async def unknown(payload):
            return ModelReply((await local_model(payload)).body, None, None)

        cases = [(invalid, "invalid_output", 12), (invented, "invalid_output", 12),
                 (wrong_relation, "invalid_output", 12), (order, "invalid_output", 12),
                 (timeout, "timeout", None), (unknown, "cost_unknown", None)]
        for index, (model, status, cost) in enumerate(cases):
            with self.subTest(status=status, index=index):
                self.ai.model = model
                self.ai.timeout = 0.01
                r = self.post(f"failure-{index}", report="original")
                self.assertEqual(r["follow_up"]["status"], status)
                self.assertEqual(r["facts"], valid)
                self.assertEqual(r["previous_answer"]["status"], "ok")
                self.assertEqual(self.attempts()[-1]["settled_cents"], cost)
        self.assertFalse(b"RAW_MODEL_OUTPUT_STAGE8_BAIT" in (self.root / "ai.db").read_bytes())

    def test_daily_limit_and_one_confirmed_not_accepted_retry(self):
        async def once(payload):
            self.requests.append(payload)
            if len(self.requests) == 1:
                raise NotAccepted
            return await local_model(payload)

        self.ai.model = once
        first = self.post("first")
        for i in range(8):
            self.post(f"ask-{i}", report=first["id"])
        stopped = self.post("no-more", report=first["id"])
        self.assertEqual(stopped["follow_up"]["status"], "daily_limit")
        self.assertEqual(len(self.requests), 10)
        attempts = self.attempts()
        self.assertEqual(attempts[0]["settled_cents"], 0)
        self.assertEqual(attempts[1]["attempt"], 2)

    def test_concurrent_reservation_cross_month_and_restart(self):
        # Outstanding charges from the prior natural month still consume current budget.
        self.now = at(2026, 11, 1, 0, 5)
        with self.ai.write() as conn:
            conn.execute("""INSERT INTO requests(id, account_id, started_at, status, model, config)
                         VALUES ('old-request', ?, ?, 'pending', 'stub', 'fixture')""",
                         (self.account, utc_text(at(2026, 10, 31, 22))))
            conn.executemany(
                """INSERT INTO attempts(request_id, attempt, started_at, day, month, status,
                    input_tokens, rate_version, reserved_cents) VALUES
                    ('old-request', ?, ?, ?, '2026-10', 'reserved', 100, 'fixture-v1', 100)""",
                [(i, utc_text(at(2026, 10, 22 + i // 10)), f"2026-10-{22 + i // 10:02}")
                 for i in range(99)],
            )
        start = threading.Event()
        finish = threading.Event()

        async def held(payload):
            self.requests.append(payload)
            start.set()
            while not finish.is_set():
                await asyncio.sleep(0.001)
            reply = await local_model(payload)
            return ModelReply(reply.body, reply.output_tokens, 100)

        ai = self.service(model=held)
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(ai.submit, self.account, "concurrent-1")
            try:
                self.assertTrue(start.wait(3))
                self.assertEqual(ai.submit(self.account, "concurrent-1")["analysis"]["status"], "pending")
                second = pool.submit(ai.submit, self.account, "concurrent-2").result(3)
                self.assertEqual(second["analysis"]["status"], "budget_exhausted")
            finally:
                finish.set()
            self.assertEqual(first.result(3)["analysis"]["status"], "ok")
        reopened = self.service()
        blocked = reopened.submit(self.account, "after-restart")
        self.assertEqual(blocked["analysis"]["status"], "budget_exhausted")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.attempts()), 100)
        self.assertEqual(reopened.report(self.account, "concurrent-1")["analysis"]["status"], "ok")

    def test_interrupted_reservation_unknown_rate_and_snapshot_expiry(self):
        def interrupt(key, payload):
            self.assertIsNone(self.ai._reserve(key, 1, len(encode(payload).encode())))

        with patch.object(self.ai, "_run", side_effect=interrupt):
            self.assertEqual(self.post("interrupted")["analysis"]["status"], "pending")
        self.now += timedelta(seconds=66)
        reopened = self.service(rate_known=False)
        self.assertEqual(reopened.report(self.account, "interrupted")["analysis"]["status"], "interrupted")
        self.assertEqual(reopened.submit(self.account, "unknown-rate")["analysis"]["status"], "rate_unknown")
        self.assertIsNone(self.attempts()[0]["settled_cents"])
        self.now = at(2026, 10, 21, 22)
        self.assertTrue(reopened.report(self.account, "interrupted")["expired"])
        self.assertEqual(len(self.requests), 0)


if __name__ == "__main__":
    unittest.main()
