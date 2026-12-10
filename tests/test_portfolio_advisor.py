"""Unit and API tests for real-account portfolio analysis (sanitized fixtures only)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from fund_analysis.fund_data import FundIntradayEstimate, FundMarketData
from fund_analysis.fund_metadata import INITIAL_FUND_METADATA
from fund_analysis.market_quotes import MarketQuote
from fund_analysis.portfolio_advisor.public_catalog import (
    DEFAULT_PUBLIC_CATALOG,
    PublicCandidateSpec,
    PublicCatalog,
)
from fund_analysis.portfolio_advisor.readonly_main_db import read_main_db_snapshot
from fund_analysis.portfolio_advisor.service import (
    PORTFOLIO_DB_ENV,
    PortfolioAnalysisService,
    resolve_portfolio_db_path,
)
from fund_analysis.portfolio_advisor.stub_model import PublicModelReply
from fund_analysis.simulation.service import SimulationService
from fund_analysis.simulation.store import SimulationStore
from fund_analysis.web.app import _build_funds_api_payload, create_app
from fund_analysis.web.storage import LocalStorage

SHANGHAI_T1 = datetime(2026, 12, 2, 6, 20, 0, tzinfo=timezone.utc)  # 2026-12-02 14:20 +08:00
SHANGHAI_T2 = datetime(2026, 12, 2, 7, 10, 0, tzinfo=timezone.utc)  # 2026-12-02 15:10 +08:00


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _db_business_fingerprint(db_path: Path, tables: tuple[str, ...]) -> str:
    with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        existing = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
        snapshot: dict[str, list[dict]] = {}
        for table in tables:
            if table in existing:
                snapshot[table] = [
                    dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1")
                ]
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _seed_sanitized_main_db(db_path: Path, *, stale_quote: bool = False) -> None:
    storage = LocalStorage(db_path)
    storage.add_holding(
        {
            "code": "008401",
            "name": "示例美股等权QDII人民币C",
            "amount": 2000.00,
            "cost": 1950.00,
            "asset_type": "fund",
            "amount_nav_date": "2026-12-01",
        }
    )
    storage.add_holding(
        {
            "code": "016665",
            "name": "示例全球制造主题QDII C",
            "amount": 6000.00,
            "cost": 6300.00,
            "asset_type": "fund",
            "amount_nav_date": "2026-12-01",
        }
    )
    storage.add_holding(
        {
            "code": "007195",
            "name": "示例短债基金C",
            "amount": 4000.00,
            "cost": 3980.00,
            "asset_type": "fund",
            "amount_nav_date": "2026-12-01",
        }
    )
    storage.save_fund_market_snapshot(
        FundMarketData(
            code="008401",
            name="示例美股等权QDII人民币C",
            nav_date="2026-12-01",
            latest_nav=2.0000,
            daily_return_pct=0.25,
            source="eastmoney_fundmobapi",
            source_urls=["https://example.test/nav/008401"],
            fetched_at="2026-12-02T10:00:00+08:00",
            warnings=[],
        )
    )
    storage.save_fund_market_snapshot(
        FundMarketData(
            code="016665",
            name="示例全球制造主题QDII C",
            nav_date="2026-12-01",
            latest_nav=1.5000,
            daily_return_pct=1.20,
            source="eastmoney_fundmobapi",
            source_urls=["https://example.test/nav/016665"],
            fetched_at="2026-12-02T10:00:00+08:00",
            warnings=[],
        )
    )
    quote_date = "2026-11-20" if stale_quote else "2026-12-01"
    quote_at = "2026-11-20T16:00:00-05:00" if stale_quote else "2026-12-01T16:00:00-05:00"
    fetched_at = "2026-11-21T08:00:00+08:00" if stale_quote else "2026-12-02T10:00:00+08:00"
    storage.save_market_quote_snapshot(
        MarketQuote(
            symbol="NDX",
            name="纳斯达克100",
            instrument_type="index",
            market="US",
            currency="USD",
            last_price=25000.0,
            previous_close=24800.0,
            change_value=200.0,
            change_pct=0.81,
            trade_date=quote_date,
            quoted_at=quote_at,
            source="test_quote_source",
            source_url="https://example.test/ndx",
            fetched_at=fetched_at,
            warnings=[],
            payload={},
        )
    )
    storage.save_market_quote_snapshot(
        MarketQuote(
            symbol="AU9999",
            name="上金所Au99.99",
            instrument_type="spot",
            market="CN",
            currency="CNY",
            last_price=780.0,
            previous_close=785.0,
            change_value=-5.0,
            change_pct=-0.64,
            trade_date="2026-12-01",
            quoted_at="2026-12-01T15:30:00+08:00",
            source="test_sge_source",
            source_url="https://example.test/au9999",
            fetched_at="2026-12-02T10:00:00+08:00",
            warnings=[],
            payload={},
        )
    )


def _sanitized_handoff_profile(
    *,
    min_purchase: str = "10.00",
    purchase_fee_rate: str | None = "0",
    recurring_status: str = "active",
    sellable_shares: str | None = "1200.0000",
    redemption_fee_rate: str | None = "0",
    include_salary_delay_stress: bool = False,
) -> dict:
    """Sanitized arithmetic case matching the portfolio analysis acceptance spec."""
    events = [
        {
            "id": "ev-expense",
            "label": "本期计划支出",
            "direction": "outflow",
            "category": "living_expense",
            "amount": "500.00",
            "event_date": "2026-12-05",
            "status": "planned",
            "included_in_starting_cash": False,
            "fund_code": None,
            "voucher_ref": None,
            "note": None,
        },
        {
            "id": "ev-redemption",
            "label": "示例赎回待到账",
            "direction": "inflow",
            "category": "pending_redemption",
            "amount": "3000.00",
            "event_date": "2026-12-10",
            "status": "pending_arrival",
            "included_in_starting_cash": False,
            "fund_code": "007195",
            "voucher_ref": "示例凭证#1",
            "note": None,
        },
        {
            "id": "ev-old-included",
            "label": "老订单在途申购（已扣起初余额）",
            "direction": "outflow",
            "category": "pending_purchase",
            "amount": "400.00",
            "event_date": "2026-12-01",
            "status": "pending_confirmation",
            "included_in_starting_cash": True,
            "fund_code": "008401",
            "voucher_ref": "示例凭证#0",
            "note": None,
        },
    ]
    if include_salary_delay_stress:
        events.extend(
            [
                {
                    "id": "ev-salary",
                    "label": "预计工资入账",
                    "direction": "inflow",
                    "category": "salary",
                    "amount": "2000.00",
                    "event_date": "2026-12-15",
                    "status": "planned",
                    "included_in_starting_cash": False,
                    "fund_code": None,
                    "voucher_ref": None,
                    "note": None,
                },
                {
                    "id": "ev-big-bill",
                    "label": "月中固定支出",
                    "direction": "outflow",
                    "category": "living_expense",
                    "amount": "1500.00",
                    "event_date": "2026-12-16",
                    "status": "planned",
                    "included_in_starting_cash": False,
                    "fund_code": None,
                    "voucher_ref": None,
                    "note": None,
                },
            ]
        )

    return {
        "starting_cash": "12000.00",
        "cash_verified_at": "2026-12-02 14:00",
        "cash_floor": "10000.00",
        "one_time_budget": "2000.00",
        "used_one_time_budget": "0.00",
        "monthly_extra_budget": "1000.00",
        "used_monthly_budget": "0.00",
        "horizon_end_date": "2026-12-31",
        "salary_delay_days": 2,
        "investment_horizon": "1年以上",
        "risk_preference": "示例脱敏风险偏好",
        "cash_events": events,
        "recurring_plans": [
            {
                "id": "rec-other",
                "fund_code": "007195",
                "fund_name": "示例短债基金C",
                "amount": "300.00",
                "frequency": "period_remaining",
                "calendar": "CN_STOCK",
                "weekday": None,
                "day_of_month": None,
                "start_date": "2026-12-04",
                "end_date": "2026-12-31",
                "status": recurring_status,
                "today_occupied_amount": "0.00",
                "today_included_in_starting_cash": True,
                "suggested_action": "keep",
                "suggested_amount": None,
                "note": None,
            }
        ],
        "channel_conditions": [
            {
                "fund_code": "008401",
                "share_class": "人民币C",
                "channel_name": "支付宝",
                "open_for_subscription": True,
                "daily_limit": "100.00",
                "today_used_amount": "60.00",
                "today_used_included_in_starting_cash": True,
                "min_purchase_amount": min_purchase,
                "purchase_fee_rate": purchase_fee_rate,
                "redemption_fee_rate": "0",
                "sellable_shares": "500.0000",
                "estimated_unit_nav": "2.0000",
                "redemption_settlement_note": "预计 T+4 到账",
                "closed_dates": [],
                "verified_at": "2026-12-02 14:10",
                "note": None,
            },
            {
                "fund_code": "016665",
                "share_class": "C类",
                "channel_name": "支付宝",
                "open_for_subscription": True,
                "daily_limit": None,
                "today_used_amount": "0.00",
                "today_used_included_in_starting_cash": True,
                "min_purchase_amount": "10.00",
                "purchase_fee_rate": "0",
                "redemption_fee_rate": redemption_fee_rate,
                "sellable_shares": sellable_shares,
                "estimated_unit_nav": "1.5000",
                "redemption_settlement_note": "预计 T+4 到账",
                "closed_dates": [],
                "verified_at": "2026-12-02 14:10",
                "note": None,
            },
        ],
        "action_intents": [
            {
                "id": "act-buy-1",
                "side": "buy",
                "fund_code": "008401",
                "fund_name": "示例美股等权QDII人民币C",
                "planned_amount": "500.00",
                "target_fraction": None,
                "subsequent_batch_dates": [],
                "subsequent_batch_amount": None,
                "budget_source": "one_time",
                "require_zero_redemption_fee": True,
                "trigger_condition": "核对当日剩余额度",
                "review_date": "2026-12-09",
            },
            {
                "id": "act-sell-1",
                "side": "sell",
                "fund_code": "016665",
                "fund_name": "示例全球制造主题QDII C",
                "planned_amount": None,
                "target_fraction": "0.3333",
                "subsequent_batch_dates": [],
                "subsequent_batch_amount": None,
                "budget_source": "one_time",
                "require_zero_redemption_fee": True,
                "trigger_condition": "核对零费老份额后减仓",
                "review_date": "2026-12-09",
            },
        ],
        "expected_updated_at": None,
    }


class PortfolioAnalysisTests(unittest.TestCase):
    def test_storage_path_resolution_and_lazy_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main_db = root / "fund_analysis.db"
            sim_db = root / "simulation.db"
            _seed_sanitized_main_db(main_db)

            # 默认落在主库旁
            default_path = resolve_portfolio_db_path(main_db, simulation_db_path=sim_db)
            self.assertEqual(default_path, (root / "portfolio_analysis.db").resolve())

            # 环境变量覆盖生效
            custom_db = root / "override" / "custom_pa.db"
            with patch.dict(os.environ, {PORTFOLIO_DB_ENV: str(custom_db)}):
                self.assertEqual(resolve_portfolio_db_path(main_db), custom_db.resolve())

            # 禁止与主库或模拟库同路径
            with self.assertRaises(ValueError):
                resolve_portfolio_db_path(main_db, explicit_path=main_db)
            with self.assertRaises(ValueError):
                resolve_portfolio_db_path(main_db, explicit_path=sim_db, simulation_db_path=sim_db)

            # 启动与首次 GET 不创建 portfolio_analysis.db
            app = create_app(db_path=main_db, simulation_db_path=sim_db)
            client = TestClient(app, base_url="http://127.0.0.1:8765")
            self.assertFalse(default_path.exists())

            r_profile = client.get("/api/portfolio-analysis/profile")
            self.assertEqual(r_profile.status_code, 200)
            self.assertEqual(r_profile.headers.get("cache-control"), "no-store")
            self.assertFalse(r_profile.json()["exists"])
            self.assertFalse(default_path.exists())

            r_list = client.get("/api/portfolio-analysis/reports")
            self.assertEqual(r_list.status_code, 200)
            self.assertEqual(r_list.headers.get("cache-control"), "no-store")
            self.assertEqual(r_list.json()["items"], [])
            self.assertFalse(default_path.exists())

            r_missing = client.get("/api/portfolio-analysis/reports/pa_missing")
            self.assertEqual(r_missing.status_code, 404)
            self.assertEqual(r_missing.headers.get("cache-control"), "no-store")
            self.assertFalse(default_path.exists())

            # 首次保存才创建私有库
            r_put = client.put(
                "/api/portfolio-analysis/profile",
                json=_sanitized_handoff_profile(),
                headers={"Origin": "http://127.0.0.1:8765"},
            )
            self.assertEqual(r_put.status_code, 200)
            self.assertTrue(default_path.exists())

    def test_origin_protection_sec_fetch_site_and_no_store_on_403(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main_db = root / "fund_analysis.db"
            _seed_sanitized_main_db(main_db)
            app = create_app(db_path=main_db, write_origin_hosts=("127.0.0.1", "fund.example.test"))
            client = TestClient(app, base_url="http://127.0.0.1:8765")

            # 浏览器同源 GET：带 Cookie + Sec-Fetch-Site: same-origin，无需强制 Origin
            ok_resp = client.get(
                "/api/portfolio-analysis/profile",
                headers={
                    "Host": "127.0.0.1:8765",
                    "Cookie": "CF_Authorization=demo-token",
                    "Sec-Fetch-Site": "same-origin",
                },
            )
            self.assertEqual(ok_resp.status_code, 200)
            self.assertEqual(ok_resp.headers.get("cache-control"), "no-store")

            # 跨站 GET（Sec-Fetch-Site: cross-site）被拒，且 403 带 no-store
            cross_resp = client.get(
                "/api/portfolio-analysis/reports",
                headers={
                    "Host": "127.0.0.1:8765",
                    "Cookie": "CF_Authorization=demo-token",
                    "Sec-Fetch-Site": "cross-site",
                },
            )
            self.assertEqual(cross_resp.status_code, 403)
            self.assertEqual(cross_resp.headers.get("cache-control"), "no-store")

            # 携 Cookie 且无来源凭据被拒，403 带 no-store
            cookie_no_origin = client.get(
                "/api/portfolio-analysis/profile",
                headers={
                    "Host": "127.0.0.1:8765",
                    "Cookie": "CF_Authorization=demo-token",
                },
            )
            self.assertEqual(cookie_no_origin.status_code, 403)
            self.assertEqual(cookie_no_origin.headers.get("cache-control"), "no-store")

            # 不可信 Host 被拒，403 带 no-store
            evil_host = client.get(
                "/api/portfolio-analysis/profile",
                headers={
                    "Host": "evil.example.com",
                    "Sec-Fetch-Site": "same-origin",
                },
            )
            self.assertEqual(evil_host.status_code, 403)
            self.assertEqual(evil_host.headers.get("cache-control"), "no-store")

    def test_sanitized_handoff_arithmetic_idempotency_and_fingerprint_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main_db = root / "fund_analysis.db"
            sim_db = root / "simulation.db"
            _seed_sanitized_main_db(main_db)
            # 初始化隔离模拟库用于指纹守恒检查
            sim_service = SimulationService(SimulationStore(sim_db, environment="fixture"))
            sim_service.create_account("init-sim-1")

            main_tables = ("holdings", "fund_market_snapshots", "market_quote_snapshots", "personal_operations")
            sim_tables = ("accounts", "ledger_events", "orders")
            main_fp_before = _db_business_fingerprint(main_db, main_tables)
            sim_fp_before = _db_business_fingerprint(sim_db, sim_tables)
            sim_sha_before = _file_sha256(sim_db)

            # 把主库设为只读权限，验证报告生成严格走 SQLite mode=ro，绝不调用 LocalStorage 写入
            os.chmod(main_db, 0o444)
            try:
                calls = {"count": 0}
                original_stub = PortfolioAnalysisService(main_db).model

                async def counting_stub(payload: dict) -> PublicModelReply:
                    calls["count"] += 1
                    return await original_stub(payload)

                svc = PortfolioAnalysisService(
                    main_db,
                    simulation_db_path=sim_db,
                    model=counting_stub,
                    clock=lambda: SHANGHAI_T1,
                )
                app = create_app(
                    db_path=main_db,
                    simulation_db_path=sim_db,
                    portfolio_analysis_service=svc,
                )
                client = TestClient(app, base_url="http://127.0.0.1:8765")

                save_resp = client.put(
                    "/api/portfolio-analysis/profile",
                    json=_sanitized_handoff_profile(),
                    headers={"Origin": "http://127.0.0.1:8765"},
                )
                self.assertEqual(save_resp.status_code, 200)

                gen_headers = {
                    "Origin": "http://127.0.0.1:8765",
                    "Idempotency-Key": "pa-req-001",
                }
                r1 = client.post("/api/portfolio-analysis/reports", json={}, headers=gen_headers)
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r1.headers.get("cache-control"), "no-store")
                body = r1.json()

                # 核对脱敏算例核心数值：首笔 40.00 元、赎回未到最低余额 11,160.00 元、到账后期末 14,160.00 元
                buy_act = body["actions"]["buy"][0]
                self.assertEqual(buy_act["status"], "executable")
                self.assertEqual(buy_act["first_amount_cap"], "40.00")
                self.assertEqual(buy_act["executable_amount"], "40.00")
                self.assertEqual(buy_act["channel_remaining"], "40.00")
                self.assertEqual(body["hero"]["first_amount"], "40.00")
                self.assertEqual(body["hero"]["min_balance_before_pending"], "11160.00")
                self.assertEqual(body["hero"]["end_balance_after_pending"], "14160.00")
                self.assertFalse(body["hero"]["breaches_floor"])

                # 核对老订单已计入起点余额不重复扣除
                reconciled_ids = {item["id"] for item in body["reconciliation_items"]}
                self.assertIn("ev-old-included", reconciled_ids)
                self.assertIn("ev-redemption", reconciled_ids)

                # 核对明确标明本地替身来源
                self.assertEqual(body["model_source"], "local_stub")
                self.assertIn("本地规则替身", body["model_label"])
                self.assertEqual(body["model_status"], "ok")
                self.assertTrue(body["model_validation"]["passed"])

                # 核对相同 Idempotency-Key 重试返回同一份报告且不重复调用模型
                r1_retry = client.post("/api/portfolio-analysis/reports", json={}, headers=gen_headers)
                self.assertEqual(r1_retry.status_code, 200)
                self.assertEqual(r1_retry.json()["id"], body["id"])
                self.assertEqual(r1_retry.json()["as_of"], body["as_of"])
                self.assertEqual(calls["count"], 1)

                # 相同 Idempotency-Key 不同请求体返回 409
                r1_conflict = client.post(
                    "/api/portfolio-analysis/reports",
                    json={"note": "different-note"},
                    headers=gen_headers,
                )
                self.assertEqual(r1_conflict.status_code, 409)
                self.assertEqual(r1_conflict.headers.get("cache-control"), "no-store")
            finally:
                os.chmod(main_db, 0o644)

            # 生成报告前后真实库和模拟库业务指纹与模拟库 SHA-256 保持一致
            self.assertEqual(_db_business_fingerprint(main_db, main_tables), main_fp_before)
            self.assertEqual(_db_business_fingerprint(sim_db, sim_tables), sim_fp_before)
            self.assertEqual(_file_sha256(sim_db), sim_sha_before)

    def test_boundary_conditions_and_salary_delay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main_db = root / "fund_analysis.db"
            _seed_sanitized_main_db(main_db, stale_quote=True)

            # 1) 最小申购额 (50) > 渠道剩余额度 (40)、定投未确认、费率缺失、无可卖份额、行情陈旧、工资延迟跌破底线
            profile = _sanitized_handoff_profile(
                min_purchase="50.00",
                purchase_fee_rate=None,
                recurring_status="pending_confirmation",
                sellable_shares="0",
                redemption_fee_rate=None,
                include_salary_delay_stress=True,
            )
            svc = PortfolioAnalysisService(main_db, clock=lambda: SHANGHAI_T1)
            app = create_app(db_path=main_db, portfolio_analysis_service=svc)
            client = TestClient(app, base_url="http://127.0.0.1:8765")

            client.put(
                "/api/portfolio-analysis/profile",
                json=profile,
                headers={"Origin": "http://127.0.0.1:8765"},
            )
            resp = client.post(
                "/api/portfolio-analysis/reports",
                json={},
                headers={"Origin": "http://127.0.0.1:8765", "Idempotency-Key": "pa-boundary-1"},
            )
            self.assertEqual(resp.status_code, 200)
            data = resp.json()

            # 最小申购额 > 剩余额度 => 买入阻断
            buy_act = data["actions"]["buy"][0]
            self.assertEqual(buy_act["status"], "blocked")
            self.assertIsNone(buy_act["executable_amount"])

            # 卖出无可卖份额 => 卖出阻断，预估市值与可卖份额分开保留
            sell_act = data["actions"]["sell"][0]
            self.assertEqual(sell_act["status"], "blocked")
            self.assertEqual(sell_act["confirmed_sellable_shares"], "0.0000")
            self.assertIsNotNone(sell_act["estimated_gross_amount"])
            self.assertIsNone(sell_act["estimated_net_proceeds"])

            # 缺口逐条可读
            gap_codes = {g["code"] for g in data["gaps"]}
            self.assertTrue(
                {
                    "below_min_purchase",
                    "purchase_fee_missing",
                    "recurring_unconfirmed",
                    "no_sellable_shares",
                    "redemption_fee_missing",
                    "market_quote_stale",
                }.issubset(gap_codes)
            )

            # 工资延迟 2 天压力测试：原 12-15 工资 2000 推迟到 12-17，12-16 支出 1500 时跌破 10,000 底线
            phased = next(s for s in data["scenarios"] if s["key"] == "phased_buy")
            self.assertFalse(phased["cash"]["breaches_floor"])
            self.assertTrue(phased["cash"]["delayed_salary_breaches_floor"])
            self.assertEqual(phased["cash"]["delayed_salary_min"], "9700.00")
            self.assertEqual(phased["cash"]["delayed_salary_floor_gap"], "300.00")

    def test_public_catalog_privacy_isolation_and_model_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main_db = root / "fund_analysis.db"
            _seed_sanitized_main_db(main_db)

            # 植入私有持仓诱饵（不在独立公开候选池中）与操作日记诱饵
            storage = LocalStorage(main_db)
            storage.add_holding(
                {
                    "code": "999123",
                    "name": "PRIVATE_BAIT_HOLDING_999",
                    "amount": 54321.00,
                    "cost": 50000.00,
                    "asset_type": "fund",
                }
            )
            storage.write_operation(
                {
                    "code": "999123",
                    "name": "PRIVATE_BAIT_JOURNAL_777",
                    "side": "buy",
                    "applied_on": "2026-12-01",
                    "nav_date": None,
                    "nav_date_evidence": None,
                    "confirmed_on": "2026-12-02",
                    "received_on": None,
                    "paid_amount": "1234.56",
                    "received_amount": None,
                    "shares": "1000.0000",
                    "reason": "PRIVATE_BAIT_REASON_555",
                    "tags": ["bait"],
                }
            )

            captured_payloads: list[dict] = []

            async def spy_timeout_model(payload: dict) -> PublicModelReply:
                captured_payloads.append(payload)
                await asyncio.sleep(0.2)
                return PublicModelReply(body="{}")

            async def spy_invalid_ref_model(payload: dict) -> PublicModelReply:
                captured_payloads.append(payload)
                bad = {
                    "schema_version": "portfolio-public-v1",
                    "market_views": [
                        {
                            "market_key": "us_equity",
                            "market_label": "美股",
                            "interpretation": "测试",
                            "basis_distinction": "测试",
                            "supporting_evidence_ids": ["pe999999"],
                            "counter_evidence_ids": [],
                            "counterargument": "测试",
                            "gaps": [],
                        }
                    ],
                    "candidate_views": [],
                    "comparisons": [],
                }
                return PublicModelReply(body=json.dumps(bad, ensure_ascii=False))

            async def spy_forbidden_field_model(payload: dict) -> PublicModelReply:
                captured_payloads.append(payload)
                bad = {
                    "schema_version": "portfolio-public-v1",
                    "market_views": [],
                    "candidate_views": [],
                    "comparisons": [],
                    "amount": "9999",
                }
                return PublicModelReply(body=json.dumps(bad, ensure_ascii=False))

            profile = _sanitized_handoff_profile()
            profile["risk_preference"] = "PRIVATE_BAIT_PREF_888"
            profile["channel_conditions"][0]["note"] = "PRIVATE_BAIT_ALIPAY_666"

            # 1) 超时仍保留现金测算 40 元 / 11,160 元，且绝不泄露任何私有诱饵
            svc_timeout = PortfolioAnalysisService(
                main_db,
                portfolio_db_path=root / "pa_timeout.db",
                model=spy_timeout_model,
                clock=lambda: SHANGHAI_T1,
                timeout=0.05,
            )
            svc_timeout.save_profile(
                __import__("fund_analysis.portfolio_advisor.models", fromlist=["FundingProfileInput"]).FundingProfileInput(**profile)
            )
            rep_timeout = svc_timeout.generate_report("key-timeout")
            self.assertEqual(rep_timeout["model_status"], "timeout")
            self.assertEqual(rep_timeout["hero"]["first_amount"], "40.00")
            self.assertEqual(rep_timeout["hero"]["min_balance_before_pending"], "11160.00")

            # 严格审计模型输入载荷：独立公开候选池，不含私有诱饵、不含 999123、不含金额
            dumped = json.dumps(captured_payloads[0], ensure_ascii=False)
            for bait in (
                "PRIVATE_BAIT_HOLDING_999",
                "PRIVATE_BAIT_JOURNAL_777",
                "PRIVATE_BAIT_REASON_555",
                "PRIVATE_BAIT_PREF_888",
                "PRIVATE_BAIT_ALIPAY_666",
                "999123",
                "54321",
                "12000.00",
                "10000.00",
            ):
                self.assertNotIn(bait, dumped)
            expected_codes = [c.code for c in DEFAULT_PUBLIC_CATALOG.candidates]
            self.assertEqual([c["code"] for c in captured_payloads[0]["candidates"]], expected_codes)

            # 2) 非法证据引用降级为 invalid_output，保留后端现金测算
            svc_invalid = PortfolioAnalysisService(
                main_db,
                portfolio_db_path=root / "pa_invalid.db",
                model=spy_invalid_ref_model,
                clock=lambda: SHANGHAI_T1,
            )
            svc_invalid.save_profile(
                __import__("fund_analysis.portfolio_advisor.models", fromlist=["FundingProfileInput"]).FundingProfileInput(**profile)
            )
            rep_invalid = svc_invalid.generate_report("key-invalid")
            self.assertEqual(rep_invalid["model_status"], "invalid_output")
            self.assertFalse(rep_invalid["model_validation"]["passed"])
            self.assertEqual(rep_invalid["hero"]["first_amount"], "40.00")
            self.assertEqual(rep_invalid["hero"]["min_balance_before_pending"], "11160.00")

            # 3) 额外/禁止字段拦截，保留后端现金测算
            svc_forbid = PortfolioAnalysisService(
                main_db,
                portfolio_db_path=root / "pa_forbid.db",
                model=spy_forbidden_field_model,
                clock=lambda: SHANGHAI_T1,
            )
            svc_forbid.save_profile(
                __import__("fund_analysis.portfolio_advisor.models", fromlist=["FundingProfileInput"]).FundingProfileInput(**profile)
            )
            rep_forbid = svc_forbid.generate_report("key-forbid")
            self.assertEqual(rep_forbid["model_status"], "invalid_output")
            self.assertEqual(rep_forbid["hero"]["min_balance_before_pending"], "11160.00")

    def test_history_freeze_and_reanalyze_generates_new_as_of(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main_db = root / "fund_analysis.db"
            _seed_sanitized_main_db(main_db)

            current_time = [SHANGHAI_T1]
            svc = PortfolioAnalysisService(
                main_db,
                catalog=PublicCatalog(
                    catalog_version="custom-v1",
                    candidates=(
                        PublicCandidateSpec(
                            code="008401",
                            name="示例美股等权QDII人民币C",
                            share_class="人民币C",
                            category="美股宽基",
                            market_group="us_equity",
                            benchmark_name="标普500等权",
                            benchmark_currency="USD",
                            tracking_kind="passive_index",
                        ),
                    ),
                ),
                clock=lambda: current_time[0],
            )
            app = create_app(db_path=main_db, portfolio_analysis_service=svc)
            client = TestClient(app, base_url="http://127.0.0.1:8765")

            # 生成报告 1（起点 12,000）
            p1 = client.put(
                "/api/portfolio-analysis/profile",
                json=_sanitized_handoff_profile(),
                headers={"Origin": "http://127.0.0.1:8765"},
            ).json()
            r1 = client.post(
                "/api/portfolio-analysis/reports",
                json={},
                headers={"Origin": "http://127.0.0.1:8765", "Idempotency-Key": "hist-1"},
            ).json()
            self.assertFalse(r1["expired"])
            self.assertEqual(r1["hero"]["min_balance_before_pending"], "11160.00")

            # 修改资金起点为 13,000 并推进时钟，重新分析生成报告 2
            updated_profile = _sanitized_handoff_profile()
            updated_profile["starting_cash"] = "13000.00"
            updated_profile["expected_updated_at"] = p1["updated_at"]
            client.put(
                "/api/portfolio-analysis/profile",
                json=updated_profile,
                headers={"Origin": "http://127.0.0.1:8765"},
            )
            current_time[0] = SHANGHAI_T2
            r2 = client.post(
                "/api/portfolio-analysis/reports",
                json={},
                headers={"Origin": "http://127.0.0.1:8765", "Idempotency-Key": "hist-2"},
            ).json()
            self.assertNotEqual(r2["id"], r1["id"])
            self.assertNotEqual(r2["as_of"], r1["as_of"])
            self.assertEqual(r2["hero"]["min_balance_before_pending"], "12200.00")
            buy = r2["actions"]["buy"][0]
            self.assertIsNone(buy["executable_amount"])
            self.assertEqual(buy["timing"]["earliest_review_date"], "2026-12-03")
            future = next(row for row in r2["scenarios"] if row["key"] == "future_candidate_window")
            self.assertEqual(future["cash"]["min_balance_before_pending"], "12100.00")

            # 回看旧报告 R1：保留原金额 11,160.00 与原 as_of，且标记 expired=True
            old_read = client.get(f"/api/portfolio-analysis/reports/{r1['id']}").json()
            self.assertEqual(old_read["as_of"], r1["as_of"])
            self.assertEqual(old_read["hero"]["min_balance_before_pending"], "11160.00")
            self.assertTrue(old_read["expired"])

            # 历史列表按时间倒序
            items = client.get("/api/portfolio-analysis/reports").json()["items"]
            self.assertEqual([it["id"] for it in items], [r2["id"], r1["id"]])


def _seed_clock_regression_db(
    db_path: Path,
    *,
    nav_date: str = "2026-12-08",
    daily_return_pct: float = 1.64,
    estimated_at: str = "2026-12-08T15:00:00+08:00",
    estimated_return_pct: float = 1.86,
) -> LocalStorage:
    storage = LocalStorage(db_path)
    meta = INITIAL_FUND_METADATA["025422"]
    storage.add_holding(
        {
            "code": "025422",
            "name": meta.name,
            "amount": 12000.0,
            "asset_type": "fund",
        }
    )
    storage.save_fund_market_snapshot(
        FundMarketData(
            code="025422",
            name=meta.name,
            nav_date=nav_date,
            latest_nav=1.2,
            daily_return_pct=daily_return_pct,
            source="eastmoney_fundmobapi",
            source_urls=["https://example.test/nav/025422"],
            fetched_at=f"{nav_date}T20:00:00+08:00",
            warnings=[],
        )
    )
    storage.save_fund_intraday_estimate(
        FundIntradayEstimate(
            code="025422",
            name=meta.name,
            previous_nav=1.2,
            previous_nav_date="2026-12-07",
            estimated_nav=1.2223,
            estimated_return_pct=estimated_return_pct,
            estimated_at=estimated_at,
            source="eastmoney_fund_core_diy",
            source_url="https://example.test/est/025422",
            fetched_at=estimated_at,
            status="available",
            warnings=[],
            payload={},
        )
    )
    storage.record_data_source_run(
        source_key="eastmoney_fundmobapi",
        job_type="fund_market_snapshot",
        status="success",
        started_at=f"{nav_date}T19:59:00+08:00",
        completed_at=f"{nav_date}T20:00:00+08:00",
        max_data_date=nav_date,
        row_count=1,
    )
    storage.record_data_source_run(
        source_key="fund_intraday_composite",
        job_type="fund_intraday_estimate",
        status="success",
        started_at=estimated_at,
        completed_at=estimated_at,
        max_data_date=estimated_at[:10],
        row_count=1,
    )
    return storage


class ReadonlyMainDbClockTest(unittest.TestCase):
    def _assert_payloads_aligned(self, readonly_payload: dict, api_payload: dict) -> None:
        self.assertEqual(readonly_payload["summary"]["return_date"], api_payload["summary"]["return_date"])
        self.assertEqual(
            readonly_payload["summary"]["today"]["display_session"],
            api_payload["summary"]["today"]["display_session"],
        )
        self.assertEqual(readonly_payload["data_freshness"], api_payload["data_freshness"])
        self.assertEqual(len(readonly_payload["rows"]), len(api_payload["rows"]))
        for ro_row, api_row in zip(readonly_payload["rows"], api_payload["rows"]):
            for key in (
                "code",
                "estimated_return_pct",
                "estimated_status",
                "monitoring_profit",
                "session_profit",
                "today_profit",
                "nav_update_status",
                "target_nav_date",
                "next_disclosure_date",
                "in_disclosure_window",
                "auto_refresh_eligible",
            ):
                self.assertEqual(ro_row[key], api_row[key], f"field mismatch: {key}")

    def test_beijing_0730_excludes_previous_day_estimate_and_matches_funds_api(self) -> None:
        # 2026-12-08T23:30:00Z == 北京时间 2026-12-09 07:30
        clock_utc = datetime(2026, 12, 8, 23, 30, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main_db = root / "fund_analysis.db"
            storage = _seed_clock_regression_db(main_db)

            readonly_payload = read_main_db_snapshot(main_db, now=clock_utc)["holdings_payload"]
            api_payload = _build_funds_api_payload(storage, as_of=clock_utc)

            ds = readonly_payload["summary"]["today"]["display_session"]
            self.assertEqual(ds["mode"], "latest_official")
            self.assertEqual(ds["date"], "2026-12-08")
            self.assertFalse(ds["is_today"])

            row = readonly_payload["rows"][0]
            self.assertIsNone(row["estimated_return_pct"])
            self.assertEqual(row["estimated_status"], "stale")
            self.assertIsNone(row["monitoring_profit"]["amount"])
            self.assertEqual(row["nav_update_status"], "pending")
            self.assertEqual(row["target_nav_date"], "2026-12-09")
            self.assertFalse(row["in_disclosure_window"])
            self.assertEqual(readonly_payload["data_freshness"]["overall_status"], "stale")

            self._assert_payloads_aligned(readonly_payload, api_payload)

            missing_snapshot = read_main_db_snapshot(root / "missing.db", now=clock_utc)
            self.assertFalse(missing_snapshot["db_exists"])
            self.assertEqual(missing_snapshot["holdings_payload"]["summary"]["return_date"], "2026-12-09")

    def test_beijing_daytime_keeps_today_estimate_and_matches_funds_api(self) -> None:
        # 2026-12-08T06:30:00Z == 北京时间 2026-12-08 14:30（盘中未披露当日官方净值）
        clock_intraday_utc = datetime(2026, 12, 8, 6, 30, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            main_db = Path(tmp) / "fund_analysis.db"
            storage = _seed_clock_regression_db(
                main_db,
                nav_date="2026-12-07",
                daily_return_pct=0.50,
                estimated_at="2026-12-08T14:25:00+08:00",
                estimated_return_pct=1.86,
            )

            readonly_payload = read_main_db_snapshot(main_db, now=clock_intraday_utc)["holdings_payload"]
            api_payload = _build_funds_api_payload(storage, as_of=clock_intraday_utc)

            ds = readonly_payload["summary"]["today"]["display_session"]
            self.assertEqual(ds["mode"], "today")
            self.assertEqual(ds["date"], "2026-12-08")
            self.assertTrue(ds["is_today"])

            row = readonly_payload["rows"][0]
            self.assertEqual(row["estimated_return_pct"], 1.86)
            self.assertEqual(row["estimated_status"], "available")
            self.assertEqual(row["monitoring_profit"]["amount"], 223.2)
            self.assertEqual(row["nav_update_status"], "pending")
            self.assertEqual(row["target_nav_date"], "2026-12-08")
            self.assertFalse(row["in_disclosure_window"])
            self.assertEqual(readonly_payload["data_freshness"]["overall_status"], "fresh")

            self._assert_payloads_aligned(readonly_payload, api_payload)

    def test_public_evidence_bundle_handles_bond_yield_and_csi300(self) -> None:
        from fund_analysis.portfolio_advisor.public_catalog import DEFAULT_PUBLIC_CATALOG, build_public_evidence_bundle

        bundle = build_public_evidence_bundle(
            catalog=DEFAULT_PUBLIC_CATALOG,
            market_quotes_payload={
                "items": [
                    {
                        "symbol": "CSI300",
                        "name": "沪深 300",
                        "instrument_type": "index",
                        "currency": "CNY",
                        "trade_date": "2026-12-09",
                        "quoted_at": "2026-12-09T10:00:24+08:00",
                        "last_price": 3996.74,
                        "change_value": -17.10,
                        "change_pct": -0.43,
                        "status": "fresh",
                        "session_status": "trading",
                        "session_label": "交易中",
                        "source": "eastmoney_market_quote",
                        "source_url": "https://push2.eastmoney.com/api/qt/ulist.np/get",
                        "fetched_at": "2026-12-09T02:01:00+00:00",
                        "warning": None,
                    },
                    {
                        "symbol": "CN10Y_CDB_YIELD",
                        "name": "10 年期国开债收益率",
                        "instrument_type": "bond_yield",
                        "currency": "%",
                        "trade_date": "2026-12-09",
                        "quoted_at": "2026-12-09T10:01:00+08:00",
                        "last_price": 1.6882,
                        "change_value": 0.0017,
                        "change_pct": 0.1008,
                        "status": "fresh",
                        "session_status": "trading",
                        "session_label": "交易中",
                        "source": "cfets_yield_curve",
                        "source_url": "https://www.chinamoney.com.cn/ags/ms/cm-u-bk-currency/RtimeYldCurv",
                        "fetched_at": "2026-12-09T02:02:00+00:00",
                        "warning": None,
                    },
                ]
            },
            market_snapshots_by_code={},
            metadata_by_code={},
            as_of_iso="2026-12-09T10:05:00+08:00",
        )
        by_sym = {item["symbol"]: item for item in bundle["markets"]}
        self.assertEqual(by_sym["CSI300"]["market_key"], "cn_equity")
        self.assertEqual(by_sym["CSI300"]["change_pct"], -0.43)
        self.assertEqual(by_sym["CN10Y_CDB_YIELD"]["market_key"], "cn_bond")
        self.assertEqual(by_sym["CN10Y_CDB_YIELD"]["change_bp"], 0.17)
        self.assertIsNone(by_sym["CN10Y_CDB_YIELD"]["change_pct"])
        ev = bundle["evidence"][by_sym["CN10Y_CDB_YIELD"]["evidence_id"]]
        self.assertEqual(ev["details"]["收益率(%)"], 1.6882)
        self.assertEqual(ev["details"]["变动(bp)"], 0.17)
        self.assertNotIn("涨跌幅(%)", ev["details"])

    def test_report_includes_allocation_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main_db = root / "fund_analysis.db"
            _seed_sanitized_main_db(main_db)
            before_sha = _file_sha256(main_db)

            service = PortfolioAnalysisService(
                main_db_path=main_db,
                portfolio_db_path=root / "portfolio_analysis.db",
                clock=lambda: SHANGHAI_T1,
            )
            report = service.generate_report("alloc-summary-key-1")
            allocation = report["allocation"]
            self.assertEqual(allocation["total"], "12000.00")
            self.assertEqual(allocation["pending"], "0.00")
            self.assertEqual(allocation["directions"]["美股宽基"], "2000.00")
            self.assertEqual(allocation["directions"]["主动／主题科技 QDII"], "6000.00")
            self.assertEqual(allocation["directions"]["境内债券"], "4000.00")
            self.assertEqual(allocation["directions"]["QDII 整体"], "8000.00")
            self.assertEqual(_file_sha256(main_db), before_sha)


if __name__ == "__main__":
    unittest.main()
