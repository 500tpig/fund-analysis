"""Unit and API tests for read-only verified profit calendar."""

from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from fund_analysis.portfolio_advisor.profit_calendar import build_profit_calendar_payload
from fund_analysis.portfolio_advisor.service import PortfolioAnalysisService
from fund_analysis.web.app import create_app
from fund_analysis.web.storage import LocalStorage

SHANGHAI_NOW = datetime(2026, 12, 13, 9, 0, 0, tzinfo=timezone.utc)  # 2026-12-13 17:00 +08:00


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _seed_calendar_db(db_path: Path) -> None:
    storage = LocalStorage(db_path)
    h1 = storage.add_holding({
        "code": "016665",
        "name": "示例全球制造QDII C",
        "amount": 10000.00,
        "cost": 9800.00,
        "asset_type": None,
    })
    h2 = storage.add_holding({
        "code": "007195",
        "name": "示例短债基金C",
        "amount": 5000.00,
        "cost": 5000.00,
        "asset_type": "债券基金",
    })
    h3 = storage.add_holding({
        "code": "021842",
        "name": "示例未确认基准QDII C",
        "amount": 3000.00,
        "cost": 3000.00,
        "asset_type": "海外基金",
    })
    # 现金行不应计入基金持仓覆盖分母
    storage.add_holding({
        "code": "CASH",
        "name": "可用现金",
        "amount": 20000.00,
        "cost": 20000.00,
        "asset_type": "cash",
    })

    with closing(sqlite3.connect(db_path)) as conn:
        # 1) 旧失效基准（绝不能计入）
        cur = conn.execute(
            """INSERT INTO holding_nav_baselines
               (holding_id, code, amount, nav_date, nav, holding_profit, snapshot_date, source,
                evidence_json, created_at, invalidated_at, status, reason, last_checked_at)
               VALUES (?, '016665', '9000.00', '2026-11-01', '1.0000', '0.00', '2026-11-02', 'screenshot',
                       '{}', '2026-11-02T00:00:00Z', '2026-11-20T00:00:00Z', 'ready', NULL, '2026-11-15T00:00:00Z')""",
            (h1,),
        )
        old_b1 = cur.lastrowid
        conn.execute(
            """INSERT INTO holding_nav_daily
               (baseline_id, nav_date, nav, previous_nav_date, previous_nav, amount, daily_profit,
                holding_profit, return_pct, evidence_json, updated_at)
               VALUES (?, '2026-12-10', '1.1000', '2026-12-09', '1.0000', '9900.00', '999.99',
                       '900.00', '10.00', '{}', '2026-12-10T12:00:00Z')""",
            (old_b1,),
        )

        # 2) h1 当前有效 ready 基准（含 QDII 跨日与跨月延迟披露）
        cur = conn.execute(
            """INSERT INTO holding_nav_baselines
               (holding_id, code, amount, nav_date, nav, holding_profit, snapshot_date, source,
                evidence_json, created_at, invalidated_at, status, reason, last_checked_at)
               VALUES (?, '016665', '10000.00', '2026-11-28', '1.0000', '0.00', '2026-11-29', 'screenshot',
                       '{}', '2026-11-29T00:00:00Z', NULL, 'ready', NULL, '2026-12-12T00:00:00Z')""",
            (h1,),
        )
        b1 = cur.lastrowid

        # 3) h2 当前有效 ready 基准（含真实 0.00 持平）
        cur = conn.execute(
            """INSERT INTO holding_nav_baselines
               (holding_id, code, amount, nav_date, nav, holding_profit, snapshot_date, source,
                evidence_json, created_at, invalidated_at, status, reason, last_checked_at)
               VALUES (?, '007195', '5000.00', '2026-11-28', '1.0000', '0.00', '2026-11-29', 'screenshot',
                       '{}', '2026-11-29T00:00:00Z', NULL, 'ready', NULL, '2026-12-12T00:00:00Z')""",
            (h2,),
        )
        b2 = cur.lastrowid

        # 4) h3 未确认基准（blocked）
        conn.execute(
            """INSERT INTO holding_nav_baselines
               (holding_id, code, amount, nav_date, nav, holding_profit, snapshot_date, source,
                evidence_json, created_at, invalidated_at, status, reason, last_checked_at)
               VALUES (?, '021842', '3000.00', NULL, NULL, NULL, '2026-12-10', 'screenshot',
                       '{}', '2026-12-10T00:00:00Z', NULL, 'blocked', 'basis_unconfirmed', '2026-12-12T00:00:00Z')""",
            (h3,),
        )

        # 11-30 跨月回补（首次收到于 12-01）
        conn.execute(
            """INSERT INTO holding_nav_daily
               (baseline_id, nav_date, nav, previous_nav_date, previous_nav, amount, daily_profit,
                holding_profit, return_pct, evidence_json, updated_at)
               VALUES (?, '2026-11-30', '1.0150', '2026-11-28', '1.0000', '10150.00', '150.00',
                       '150.00', '1.50', '{}', '2026-12-01T11:30:00+08:00')""",
            (b1,),
        )
        # 12-10 两只都有记录（h1 延迟于 12-11 披露，h2 当日披露）
        conn.execute(
            """INSERT INTO holding_nav_daily
               (baseline_id, nav_date, nav, previous_nav_date, previous_nav, amount, daily_profit,
                holding_profit, return_pct, evidence_json, updated_at)
               VALUES (?, '2026-12-10', '0.9900', '2026-12-09', '1.0000', '9900.00', '-100.25',
                       '-100.25', '-1.00', '{}', '2026-12-11T11:30:00+08:00')""",
            (b1,),
        )
        conn.execute(
            """INSERT INTO holding_nav_daily
               (baseline_id, nav_date, nav, previous_nav_date, previous_nav, amount, daily_profit,
                holding_profit, return_pct, evidence_json, updated_at)
               VALUES (?, '2026-12-10', '1.0010', '2026-12-09', '1.0000', '5005.00', '5.05',
                       '5.05', '0.10', '{}', '2026-12-10T20:00:00+08:00')""",
            (b2,),
        )
        # 12-11 仅 h2 披露且真实持平 0.00
        conn.execute(
            """INSERT INTO holding_nav_daily
               (baseline_id, nav_date, nav, previous_nav_date, previous_nav, amount, daily_profit,
                holding_profit, return_pct, evidence_json, updated_at)
               VALUES (?, '2026-12-11', '1.0010', '2026-12-10', '1.0010', '5005.00', '0.00',
                       '5.05', '0.00', '{}', '2026-12-11T20:00:00+08:00')""",
            (b2,),
        )

        # fund_nav_updates 记录首次收到时间
        conn.executemany(
            "INSERT INTO fund_nav_updates (code, nav_date, first_seen_at) VALUES (?, ?, ?)",
            [
                ("016665", "2026-11-30", "2026-12-01T11:00:00+08:00"),
                ("016665", "2026-12-10", "2026-12-11T10:30:00+08:00"),
                ("007195", "2026-12-10", "2026-12-10T19:40:00+08:00"),
                ("007195", "2026-12-11", "2026-12-11T19:45:00+08:00"),
            ],
        )

        # 旧收益表 fund_official_daily_profit 绝不能被混入日历
        conn.execute(
            """INSERT INTO fund_official_daily_profit
               (code, nav_date, holding_amount, official_nav, official_return_pct,
                profit_amount, source, recorded_at, updated_at)
               VALUES ('016665', '2026-10-15', 10000.0, 1.02, 2.0, 200.0,
                       'eastmoney', '2026-10-15T20:00:00+08:00', '2026-10-15T20:00:00+08:00')"""
        )
        conn.commit()


class ProfitCalendarUnitTests(unittest.TestCase):
    def test_complete_coverage_when_all_holdings_verified(self) -> None:
        holdings = [
            {"id": 1, "code": "016665", "name": "基金A", "amount": 1000.0, "asset_type": None},
            {"id": 2, "code": "007195", "name": "基金B", "amount": 2000.0, "asset_type": "债券"},
        ]
        baselines = [
            {"id": 10, "holding_id": 1, "code": "016665", "status": "ready", "invalidated_at": None},
            {"id": 11, "holding_id": 2, "code": "007195", "status": "ready", "invalidated_at": None},
        ]
        daily = [
            {
                "baseline_id": 10, "nav_date": "2026-12-10", "code": "016665", "name": "基金A",
                "daily_profit": "12.34", "return_pct": "1.23", "first_seen_at": "2026-12-10T20:00:00+08:00",
            },
            {
                "baseline_id": 11, "nav_date": "2026-12-10", "code": "007195", "name": "基金B",
                "daily_profit": "-2.34", "return_pct": "-0.12", "first_seen_at": "2026-12-10T20:05:00+08:00",
            },
        ]
        payload = build_profit_calendar_payload(
            holdings, baselines, daily, month="2026-12", today=date(2026, 12, 13),
        )
        self.assertEqual(payload["account_coverage"]["unconfirmed_count"], 0)
        self.assertEqual(payload["account_coverage"]["verified_amount_pct"], "100.00")
        self.assertEqual(payload["month_summary"]["coverage_status"], "complete")
        self.assertEqual(payload["month_summary"]["verified_profit"], "10.00")
        self.assertEqual(payload["days"][0]["coverage_status"], "complete")
        self.assertFalse(payload["days"][0]["has_delayed_disclosure"])

    def test_invalid_month_or_year_raises(self) -> None:
        with self.assertRaises(ValueError):
            build_profit_calendar_payload([], [], [], month="2026-13", today=date(2026, 12, 13))
        with self.assertRaises(ValueError):
            build_profit_calendar_payload([], [], [], month="2026-12", year=2025, today=date(2026, 12, 13))
        with self.assertRaises(ValueError):
            build_profit_calendar_payload([], [], [], year=1999, today=date(2026, 12, 13))
        with self.assertRaises(ValueError):
            build_profit_calendar_payload([], [], [], date_basis="unknown", today=date(2026, 12, 13))

    def test_missing_first_seen_excluded_from_disclosure_basis(self) -> None:
        holdings = [{"id": 1, "code": "016665", "name": "基金A", "amount": 1000.0, "asset_type": None}]
        baselines = [{"id": 10, "holding_id": 1, "code": "016665", "status": "ready", "invalidated_at": None}]
        daily = [
            {
                "baseline_id": 10, "nav_date": "2026-11-10", "code": "016665", "name": "基金A",
                "daily_profit": "20.00", "return_pct": "2.00", "first_seen_at": None,
            },
            {
                "baseline_id": 10, "nav_date": "2026-12-10", "code": "016665", "name": "基金A",
                "daily_profit": "-10.00", "return_pct": "-1.00", "first_seen_at": "2026-12-11T18:00:00+08:00",
            },
        ]
        disc = build_profit_calendar_payload(
            holdings, baselines, daily, month="2026-12", date_basis="disclosure_date", today=date(2026, 12, 13),
        )
        self.assertEqual(disc["unattributed_records"], 1)
        self.assertEqual([d["date"] for d in disc["days"]], ["2026-12-11"])
        self.assertEqual(disc["days"][0]["verified_profit"], "-10.00")

        nav = build_profit_calendar_payload(
            holdings, baselines, daily, month="2026-11", date_basis="nav_date", today=date(2026, 12, 13),
        )
        self.assertEqual(nav["unattributed_records"], 0)
        self.assertEqual([d["date"] for d in nav["days"]], ["2026-11-10"])
        self.assertEqual(nav["days"][0]["verified_profit"], "20.00")


class ProfitCalendarApiTests(unittest.TestCase):
    def test_profit_calendar_endpoint_readonly_and_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main_db = root / "fund_analysis.db"
            portfolio_db = root / "portfolio_analysis.db"
            _seed_calendar_db(main_db)
            before_sha = _sha256(main_db)

            service = PortfolioAnalysisService(
                main_db,
                portfolio_db_path=portfolio_db,
                clock=lambda: SHANGHAI_NOW,
            )
            app = create_app(db_path=main_db, portfolio_analysis_service=service)
            client = TestClient(app, base_url="http://127.0.0.1:8765")

            # 1) 默认按披露日（同支付宝）查询当月（2026-12）：
            # 12-01 收到 11-30 的 h1 (+150.00)；12-10 收到 12-10 的 h2 (+5.05)；
            # 12-11 收到 12-10 的 h1 (-100.25) 与 12-11 的 h2 (0.00)，合计 -100.25
            resp = client.get("/api/portfolio-analysis/profit-calendar")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("cache-control"), "no-store")
            body = resp.json()

            self.assertEqual(body["month"], "2026-12")
            self.assertEqual(body["year"], 2026)
            self.assertEqual(body["date_basis"], "disclosure_date")
            self.assertEqual(body["scope"], "fund_holdings_only")
            self.assertEqual(body["unattributed_records"], 0)

            cov = body["account_coverage"]
            self.assertEqual(cov["total_holdings"], 3)
            self.assertEqual(cov["verified_holdings"], 2)
            self.assertEqual(cov["unconfirmed_count"], 1)
            self.assertEqual(cov["verified_amount"], "15000.00")
            self.assertEqual(cov["total_amount"], "18000.00")
            self.assertEqual(cov["verified_amount_pct"], "83.33")
            self.assertEqual(cov["unconfirmed_holdings"][0]["code"], "021842")
            self.assertFalse(cov["account_curve_ready"])

            disc_by_date = {d["date"]: d for d in body["days"]}
            self.assertEqual(set(disc_by_date.keys()), {"2026-12-01", "2026-12-10", "2026-12-11"})
            self.assertEqual(disc_by_date["2026-12-01"]["verified_profit"], "150.00")
            self.assertEqual(disc_by_date["2026-12-10"]["verified_profit"], "5.05")
            self.assertEqual(disc_by_date["2026-12-11"]["verified_profit"], "-100.25")
            self.assertEqual(disc_by_date["2026-12-11"]["verified_count"], 2)
            self.assertEqual([item["code"] for item in disc_by_date["2026-12-11"]["items"]], ["016665", "007195"])
            self.assertEqual(disc_by_date["2026-12-11"]["items"][0]["nav_date"], "2026-12-10")

            # 2) 按净值所属日查询当月（2026-12）
            resp_nav = client.get("/api/portfolio-analysis/profit-calendar?date_basis=nav_date")
            self.assertEqual(resp_nav.status_code, 200)
            nav_body = resp_nav.json()
            self.assertEqual(nav_body["date_basis"], "nav_date")

            summary = nav_body["month_summary"]
            self.assertEqual(summary["verified_profit"], "-95.20")
            self.assertEqual(summary["recorded_days"], 2)
            self.assertEqual(summary["positive_days"], 0)
            self.assertEqual(summary["negative_days"], 1)
            self.assertEqual(summary["flat_days"], 1)
            self.assertEqual(summary["min_covered_holdings"], 1)
            self.assertEqual(summary["max_covered_holdings"], 2)
            self.assertEqual(summary["coverage_status"], "partial")
            self.assertIsNone(summary["return_rate"])

            # 12-10 校验：不包含失效旧基准 999.99；明细按绝对值降序；标记 QDII 延迟披露
            days_by_date = {d["nav_date"]: d for d in nav_body["days"]}
            self.assertEqual(set(days_by_date.keys()), {"2026-12-10", "2026-12-11"})
            d10 = days_by_date["2026-12-10"]
            self.assertEqual(d10["verified_profit"], "-95.20")
            self.assertEqual(d10["verified_count"], 2)
            self.assertEqual(d10["coverage_status"], "partial")
            self.assertTrue(d10["has_delayed_disclosure"])
            self.assertEqual([item["code"] for item in d10["items"]], ["016665", "007195"])
            self.assertTrue(d10["items"][0]["is_delayed_disclosure"])
            self.assertEqual(d10["items"][0]["first_seen_date"], "2026-12-11")
            self.assertFalse(d10["items"][1]["is_delayed_disclosure"])

            # 12-11 真实零收益保留 "0.00"
            d11 = days_by_date["2026-12-11"]
            self.assertEqual(d11["verified_profit"], "0.00")
            self.assertEqual(d11["verified_count"], 1)

            # 11 月按净值日：跨月回补归属 11-30，且不包含 10 月的 fund_official_daily_profit
            self.assertEqual(nav_body["available_months"], ["2026-11", "2026-12"])
            resp_nov = client.get("/api/portfolio-analysis/profit-calendar?month=2026-11&date_basis=nav_date")
            self.assertEqual(resp_nov.status_code, 200)
            nov = resp_nov.json()
            self.assertEqual(nov["month_summary"]["verified_profit"], "150.00")
            self.assertEqual(nov["days"][0]["nav_date"], "2026-11-30")
            self.assertTrue(nov["days"][0]["items"][0]["is_delayed_disclosure"])
            self.assertEqual(nov["days"][0]["items"][0]["first_seen_date"], "2026-12-01")

            # 10 月无有效基准记录（旧收益表被忽略）
            resp_oct = client.get("/api/portfolio-analysis/profit-calendar?month=2026-10&date_basis=nav_date")
            self.assertEqual(resp_oct.status_code, 200)
            oct_body = resp_oct.json()
            self.assertIsNone(oct_body["month_summary"]["verified_profit"])
            self.assertEqual(oct_body["month_summary"]["coverage_status"], "none")
            self.assertEqual(oct_body["days"], [])

            # 非法参数返回 400
            bad = client.get("/api/portfolio-analysis/profit-calendar?month=bad")
            self.assertEqual(bad.status_code, 400)
            self.assertEqual(bad.headers.get("cache-control"), "no-store")
            bad_basis = client.get("/api/portfolio-analysis/profit-calendar?date_basis=invalid")
            self.assertEqual(bad_basis.status_code, 400)

            # 非法 Host 返回 403 且带 Cache-Control: no-store
            forbidden = client.get(
                "/api/portfolio-analysis/profit-calendar",
                headers={"Host": "evil.example.com"},
            )
            self.assertEqual(forbidden.status_code, 403)
            self.assertEqual(forbidden.headers.get("cache-control"), "no-store")

            # 严格只读：主库文件字节未变化，私有库未提前创建
            self.assertEqual(_sha256(main_db), before_sha)
            self.assertFalse(portfolio_db.exists())


if __name__ == "__main__":
    unittest.main()
