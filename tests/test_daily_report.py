"""Synthetic snapshot only. Exercise the CLI through the Vue validation boundary."""

import io
import json
import sqlite3
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fund_analysis.cli import main
from fund_analysis.daily_report import _quotes, _rules, generate
from fund_analysis.portfolio_advisor.daily_brief import build_daily_brief
from fund_analysis.portfolio_advisor.decision_rules import RuleSettings
from fund_analysis.portfolio_advisor.readonly_main_db import read_main_db_snapshot

DAY = "2026-09-08"
STAMP = DAY + "T16:00:00+08:00"


class DailyReportTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out"
        self.db = self.root / "snapshot"
        self.db.mkdir()
        (self.db / "SNAPSHOT").write_text(f"pulled_at={STAMP}\nsource_release=test\n")
        (self.db / "fund_dossiers.db").touch()
        self.main = self.db / "fund_analysis.db"
        with closing(sqlite3.connect(self.main)) as conn:
            conn.executescript("""
                CREATE TABLE holdings(id,code,name,amount,amount_nav_date,dca_status);
                CREATE TABLE fund_valuation_profiles(code,name,fund_type,fund_type_label,market,calendar,
                    nav_disclosure_rule,benchmark_name,benchmark_code,source_url,verified_at,created_at,updated_at);
                CREATE TABLE fund_intraday_estimates(code,estimated_at,estimated_nav,estimated_return_pct,
                    previous_nav_date,previous_nav,source,status);
                CREATE TABLE holding_nav_baselines(id,holding_id,status,invalidated_at);
                CREATE TABLE holding_nav_daily(baseline_id,nav_date,previous_nav_date,nav,amount,
                    return_pct,daily_profit,updated_at);
                INSERT INTO holdings VALUES (1,'990001','甲',100,'2026-09-07',1),
                    (2,'990002','乙',50,NULL,0),(3,'990003','丙',50,'2026-09-07',0),
                    (4,'990004','丁',100,'2026-09-04',0);
                INSERT INTO fund_valuation_profiles(code,fund_type)
                    SELECT code,'domestic_index' FROM holdings;
                INSERT INTO fund_intraday_estimates SELECT code,'2026-09-08 15:00',1,0,'2026-09-07',1,
                    'eastmoney_fund_core_diy','available' FROM holdings;
                UPDATE fund_intraday_estimates SET estimated_return_pct=1,estimated_nav=1.01 WHERE code='990001';
                INSERT INTO holding_nav_baselines VALUES (1,1,'ready',NULL),(4,4,'ready',NULL);
                INSERT INTO holding_nav_daily VALUES
                    (1,'2026-09-07','2026-09-04','1','100','-1.01','-1.02','2026-09-07T20:00:00+08:00'),
                    (4,'2026-09-04','2026-09-03','1','100','2','1.96','2026-09-04T20:00:00+08:00');
            """)
        self.settings = RuleSettings().model_dump(mode="json")
        self.settings["strategy"]["targets"]["cn_bond"] = ["11", "35"]
        self.decision = {"as_of": STAMP, "valid_until": DAY + "T16:30:00+08:00", "rule_version_id": 2,
                         "cooling_off_state": {"active": True, "coverage_ready": True}}
        with closing(sqlite3.connect(self.db / "portfolio_analysis.db")) as conn:
            conn.executescript("""
                CREATE TABLE decision_rule_versions(id,state,effective_at,settings_json);
                CREATE TABLE decision_reports(id,rule_version_id,as_of,report_json);
                CREATE TABLE funding_profile(id,payload_json,updated_at);
            """)
            conn.execute("INSERT INTO decision_rule_versions VALUES (2,'active',?,?)", (STAMP, json.dumps(self.settings)))
            conn.execute("INSERT INTO decision_reports VALUES (1,2,?,?)", (STAMP, json.dumps(self.decision)))
            conn.execute("INSERT INTO funding_profile VALUES (1,'{}',?)", (STAMP,))
            conn.commit()

    def cli(self, action, *extra, error=None):
        stderr = io.StringIO()
        with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
            result = main(["daily-report", action, "--date", DAY, "--snapshot-dir", str(self.db),
                           "--output-dir", str(self.out), *extra])
        self.assertEqual(result, 2 if error else 0, stderr.getvalue())
        if error:
            self.assertIn(error, stderr.getvalue())

    def test_pending_purchase_only_changes_tasks(self):
        original = generate(self.db, DAY)["account"]
        for amount in ("25.50", "0.00"):
            profile = {"channel_conditions": [{"fund_code": "990001", "in_transit_buy_amount": amount}]}
            with closing(sqlite3.connect(self.db / "portfolio_analysis.db")) as conn:
                conn.execute("UPDATE funding_profile SET payload_json=?", (json.dumps(profile),))
                conn.commit()
            self.cli("facts")
            account = json.loads((self.out / "facts.json").read_text())["account"]
            if amount == "25.50":
                task = account["tasks"].pop()
                self.assertEqual(task["id"], "pending-990001")
                self.assertIn("25.50 元", task["text"])
                self.assertIn("日报账面仓位未计入", task["text"])
                self.assertIn("生产决策将其计入风险敞口", task["text"])
            self.assertEqual(account, original)

    def test_offline_facts_and_vue(self):
        before = {p.name: p.read_bytes() for p in self.db.iterdir()}
        self.cli("facts")
        self.cli("build", "--facts-only")
        report = self.out / "report.json"
        first = report.read_bytes()
        data = json.loads(first)
        self.assertIn("未进行", data["analysis"]["verdict"])
        account = data["account"]
        self.assertEqual(account["bookTotal"], 300)
        self.assertIsNone(account["holdings"][1]["basisDate"])
        self.assertEqual(next(d for d in account["allocation"] if d["key"] == "cn_bond")["targetPct"], [11, 35])
        change, = account["contributions"]
        self.assertEqual((change["date"], change["coveredBookAmount"], change["coveragePct"]), (DAY, 300, 100))
        self.assertEqual([i["amount"] for i in change["items"]], [1, 0, 0, 0])
        self.assertEqual(change["ratePct"], 0.3333)
        self.cli("facts")
        self.cli("build", "--facts-only")
        self.assertEqual(report.read_bytes(), first)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.db.iterdir()})

    def test_unknown_overseas_and_expired_estimate(self):
        with closing(sqlite3.connect(self.main)) as conn:
            conn.executescript("""
                UPDATE fund_valuation_profiles SET fund_type='qdii_index' WHERE code='990001';
                UPDATE fund_intraday_estimates SET status='stale' WHERE code='990003';
            """)
        with closing(sqlite3.connect(self.db / "fund_dossiers.db")) as conn:
            conn.executescript("""
                CREATE TABLE fund_dossiers(code,payload_json);
                INSERT INTO fund_dossiers VALUES ('990001','{"basic":{"direction_key":"us_sp500"}}');
            """)
        self.cli("facts")
        self.cli("build", "--facts-only")
        batches = json.loads((self.out / "report.json").read_text())["account"]["contributions"]
        self.assertEqual(len(batches), 1)
        self.assertEqual([i["code"] for i in batches[0]["items"]], ["990002", "990004"])
        self.assertEqual((batches[0]["kind"], batches[0]["subtotal"]), ("today", 0))

    def assert_same_change(self, stamp):
        now = datetime.fromisoformat(stamp)
        snapshot = read_main_db_snapshot(self.main, now=now, include_brief_evidence=True)
        today = snapshot["holdings_payload"]["summary"]["today"]
        change = today["change"]
        brief = build_daily_brief(snapshot, None, now)["change"]
        batch, = generate(self.db, now.date().isoformat())["account"]["contributions"]
        self.assertEqual((change["mode"], change["date"], change["profit"], change["rate_pct"], change["count"]),
                         (batch["kind"], batch["date"], batch["subtotal"], batch["ratePct"], len(batch["items"])))
        self.assertEqual(brief["profit"], change["profit"])
        self.assertEqual(brief["rate_pct"], change["rate_pct"])
        for result in (brief, change):
            self.assertEqual({i["code"]: (i["amount"], i["return_pct"], i["status"], i["return_date"])
                              for i in result["items"]},
                             {i["code"]: (i["amount"], i["returnPct"], i["status"], i["returnDate"])
                              for i in batch["items"]})
        return snapshot

    def test_before_open_uses_only_verified_latest_day(self):
        stamp = "2026-09-09T09:29:00+08:00"
        (self.db / "SNAPSHOT").write_text(f"pulled_at={stamp}\nsource_release=test\n")
        snapshot = self.assert_same_change(stamp)
        change = snapshot["holdings_payload"]["summary"]["today"]["change"]
        self.assertEqual((change["mode"], change["profit"], change["count"]), ("latest_official", -1.02, 1))

    def test_evening_nav_precedes_partial_estimate_without_double_counting(self):
        with closing(sqlite3.connect(self.main)) as conn:
            conn.executescript("""
                UPDATE holdings SET amount_nav_date='2026-09-08', amount=101 WHERE id=1;
                INSERT INTO holding_nav_daily VALUES
                    (1,'2026-09-08','2026-09-07','1.01','101','1','1.00','2026-09-08T15:59:00+08:00');
            """)
        self.cli("facts")
        snapshot = self.assert_same_change(STAMP)
        change = snapshot["holdings_payload"]["summary"]["today"]["change"]
        self.assertEqual((change["profit"], change["count"]), (1, 4))
        self.assertEqual([i["status"] for i in change["items"]], ["verified", "estimate", "estimate", "estimate"])
        subset = build_daily_brief(snapshot, ["990002"], datetime.fromisoformat(STAMP))["change"]
        self.assertEqual((subset["count"], subset["total"], subset["profit"]), (1, 1, 0))

    def test_rounding_matches_frontend_at_half_cent_percent(self):
        with closing(sqlite3.connect(self.main)) as conn:
            conn.executescript("""
                UPDATE holdings SET amount=3 WHERE id=3;
                UPDATE holdings SET amount=19797 WHERE id=2;
                DELETE FROM fund_intraday_estimates WHERE code!='990003';
            """)
        self.cli("facts")
        batch = json.loads((self.out / "facts.json").read_text())["account"]["contributions"][0]
        self.assertEqual(batch["coveragePct"], 0.01)

    def test_cooling_requires_valid_coverage(self):
        active = {"id": 2, "settings": self.settings}
        for time, ready, expected in (("16:00", True, "active"), ("16:00", False, "unknown"),
                                      ("16:30", True, "unknown")):
            self.decision["cooling_off_state"]["coverage_ready"] = ready
            now = datetime.fromisoformat(f"{DAY}T{time}:00+08:00")
            self.assertEqual(_rules(active, self.decision, None, now)[1]["coolingStatus"], expected)
        del self.settings["strategy"]["targets"]
        with self.assertRaisesRegex(ValueError, "targets"):
            _rules(active, self.decision, None, now)

    def test_invalid_snapshot(self):
        self.cli("facts", "--date", "2026-09-07", error="pulled_at")
        with closing(sqlite3.connect(self.main)) as conn:
            conn.executescript("INSERT INTO holdings SELECT * FROM holdings WHERE id=1;")
        self.cli("facts", error="重复基金代码")
        self.main.unlink()
        self.cli("facts", error="fund_analysis.db")
        self.assertFalse(self.main.exists())

    def test_changed_facts_and_duplicate_research_keys(self):
        self.cli("facts")
        path = self.out / "facts.json"
        original = path.read_bytes()
        facts = json.loads(original)
        facts["account"]["bookTotal"] += 1
        path.write_text(json.dumps(facts))
        self.cli("build", "--facts-only", error="facts.json")
        path.write_bytes(original)
        (self.out / "research.json").write_text('{"events": [], "events": []}')
        self.cli("build", error="重复字段 events")
        self.assertFalse((self.out / "report.json").exists())

    def test_research_and_preserve_last_good_output(self):
        self.cli("facts")
        facts = json.loads((self.out / "facts.json").read_text())
        research = {k: facts[k] for k in ("reportDate", "snapshotAt", "factsId")}
        event = {"date": DAY, "kind": "published", "title": "测试事件",
                 "codes": ["990001"], "source": "https://example.org/test"}
        task = {"id": "check", "text": "测试事项", "source": "人工记录"}
        events = [dict(event, title=f"测试事件 {i}") for i in range(4)]
        research.update(version="daily-research.v1", events=events[:3], eventBasis="测试",
                        analysis={"verdict": "测试", "changes": []}, manualTasks=[task, task])
        path = self.out / "research.json"
        path.write_text(json.dumps(research))
        self.cli("build")
        report = self.out / "report.json"
        expected = report.read_bytes()
        self.assertEqual(json.loads(expected)["market"]["events"], events[:3])
        self.assertEqual(len(json.loads(expected)["account"]["tasks"]), len(facts["account"]["tasks"]) + 1)
        for key, value, error in (
            ("events", events, "market.events 最多允许 3 条"),
            ("account", {}, "account"), ("factsId", "old", "factsId"), ("reportDate", "2026-09-07", "reportDate"),
            ("snapshotAt", STAMP.replace("16:", "15:"), "snapshotAt"), ("events", [dict(event, codes=["999999"])], "未持有"),
            ("events", [dict(event, source="")], "source"), ("analysis", dict(research["analysis"], account={}), "account"),
        ):
            path.write_text(json.dumps({**research, key: value}))
            self.cli("build", error=error)
            self.assertEqual(report.read_bytes(), expected)
        (self.db / "SNAPSHOT").write_text(f"pulled_at={STAMP.replace('16:', '17:')}\nsource_release=test\n")
        self.cli("build", "--facts-only", error="facts.json")
        self.assertEqual(report.read_bytes(), expected)

    def test_bond_and_overseas_references(self):
        rows = [{"code": "990001", "benchmark_name": "国开债", "market_linkage": None},
                {"code": "990002", "market_linkage": {"filter_symbols": ["NDX"]}}]
        quote = dict(name="测试", trade_date="2026-09-04", quoted_at="2026-09-04", source="test",
                     last_price=2, snapshot_status="fresh", change_value=-0.021, change_pct=-1)
        result = _quotes(rows, {"990001": "cn_bond", "990002": "us_broad_equity"},
                         [dict(quote, symbol="CN10Y_CDB_YIELD", instrument_type="bond_yield"),
                          dict(quote, symbol="NDX", instrument_type="index")], datetime.fromisoformat(STAMP))
        self.assertEqual((result[0]["change"], result[0]["changeUnit"], result[0]["quotedAt"]), (-2.1, "bp", None))
        self.assertEqual((result[1]["tradeDate"], result[1]["codes"]), ("2026-09-04", ["990002"]))
