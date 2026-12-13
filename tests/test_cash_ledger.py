"""Stage 13 cash ledger tests: 5 scenarios, monthly recurrence, cutoff/2027 boundaries, runway, compatibility."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import ValidationError

from fund_analysis.portfolio_advisor.models import FundingProfileInput
from fund_analysis.portfolio_advisor.service import PortfolioAnalysisService
from fund_analysis.simulation.service import SimulationService
from fund_analysis.simulation.store import SimulationStore
from fund_analysis.web.app import create_app
from test_portfolio_advisor import (
    SHANGHAI_T1,
    _db_business_fingerprint,
    _file_sha256,
    _seed_sanitized_main_db,
)


def _stage13_sanitized_profile_no_intents() -> dict:
    """Canonical Stage-13 sanitized arithmetic example (2026-12-02..2026-12-31, no buy/sell intents)."""
    return {
        "starting_cash": "12000.00",
        "cash_verified_at": "2026-12-02 14:00",
        "cash_floor": "10000.00",
        "one_time_budget": "3000.00",
        "used_one_time_budget": "0.00",
        "monthly_extra_budget": "1200.00",
        "used_monthly_budget": "0.00",
        "horizon_end_date": "2026-12-31",
        "salary_delay_days": 2,
        "redemption_delay_days": 2,
        "investment_horizon": "1年以上",
        "risk_preference": "示例脱敏现金底账算例",
        "cash_events": [
            {
                "id": "ev-living",
                "label": "每月生活费",
                "direction": "outflow",
                "category": "living_expense",
                "amount": "800.00",
                "event_date": "2026-12-01",
                "recurrence": "monthly",
                "day_of_month": 5,
                "end_date": None,
                "status": "planned",
                "included_in_starting_cash": False,
                "included_occurrence_date": None,
                "fund_code": None,
                "voucher_ref": None,
                "note": None,
            },
            {
                "id": "ev-redemption",
                "label": "示例赎回待到账",
                "direction": "inflow",
                "category": "pending_redemption",
                "amount": "1500.00",
                "event_date": "2026-12-08",
                "recurrence": "once",
                "day_of_month": None,
                "end_date": None,
                "status": "pending_arrival",
                "included_in_starting_cash": False,
                "included_occurrence_date": None,
                "fund_code": "007195",
                "voucher_ref": "示例凭证#R1",
                "note": None,
            },
            {
                "id": "ev-bill",
                "label": "月中固定支出",
                "direction": "outflow",
                "category": "living_expense",
                "amount": "1800.00",
                "event_date": "2026-12-09",
                "recurrence": "once",
                "day_of_month": None,
                "end_date": None,
                "status": "planned",
                "included_in_starting_cash": False,
                "included_occurrence_date": None,
                "fund_code": None,
                "voucher_ref": None,
                "note": None,
            },
            {
                "id": "ev-salary",
                "label": "每月工资入账",
                "direction": "inflow",
                "category": "salary",
                "amount": "4000.00",
                "event_date": "2026-12-01",
                "recurrence": "monthly",
                "day_of_month": 15,
                "end_date": None,
                "status": "planned",
                "included_in_starting_cash": False,
                "included_occurrence_date": None,
                "fund_code": None,
                "voucher_ref": None,
                "note": None,
            },
            {
                "id": "ev-rent",
                "label": "每月固定房租",
                "direction": "outflow",
                "category": "living_expense",
                "amount": "3000.00",
                "event_date": "2026-12-01",
                "recurrence": "monthly",
                "day_of_month": 16,
                "end_date": None,
                "status": "planned",
                "included_in_starting_cash": False,
                "included_occurrence_date": None,
                "fund_code": None,
                "voucher_ref": None,
                "note": None,
            },
        ],
        "recurring_plans": [
            {
                "id": "rec-wed",
                "fund_code": "008401",
                "fund_name": "示例美股等权QDII人民币C",
                "amount": "100.00",
                "frequency": "weekly",
                "calendar": "CN_STOCK",
                "weekday": 3,
                "day_of_month": None,
                "start_date": "2026-12-02",
                "end_date": None,
                "status": "active",
                "today_occupied_amount": "0.00",
                "today_included_in_starting_cash": True,
                "suggested_action": "keep",
                "suggested_amount": None,
                "note": None,
            }
        ],
        "channel_conditions": [],
        "action_intents": [],
        "expected_updated_at": None,
    }


class Stage13CashLedgerTests(unittest.TestCase):
    def _make_svc(self, root: Path, *, clock=lambda: SHANGHAI_T1) -> tuple[PortfolioAnalysisService, Path, Path]:
        main_db = root / "fund_analysis.db"
        sim_db = root / "simulation.db"
        _seed_sanitized_main_db(main_db)
        sim = SimulationService(SimulationStore(sim_db, environment="fixture"))
        sim.create_account("stage13-sim-init")
        svc = PortfolioAnalysisService(main_db, simulation_db_path=sim_db, clock=clock)
        return svc, main_db, sim_db

    def test_sanitized_five_scenarios_no_intents_and_db_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            svc, main_db, sim_db = self._make_svc(root)
            main_tables = ("holdings", "fund_market_snapshots", "market_quote_snapshots", "personal_operations")
            main_fp = _db_business_fingerprint(main_db, main_tables)
            sim_sha = _file_sha256(sim_db)

            svc.save_profile(FundingProfileInput(**_stage13_sanitized_profile_no_intents()))
            report = svc.generate_report("stage13-five-scenarios")

            self.assertEqual(report["horizon"]["start_date"], "2026-12-02")
            self.assertEqual(report["horizon"]["end_date"], "2026-12-31")
            self.assertEqual(report["horizon"]["salary_delay_days"], 2)
            self.assertEqual(report["horizon"]["redemption_delay_days"], 2)

            ledger = report["cash_ledger"]
            self.assertTrue(ledger["ready"])
            self.assertEqual(ledger["capacity_status"], "ready")
            self.assertEqual(ledger["max_investable_now"]["amount"], "0.00")
            self.assertEqual(ledger["monthly_additional_capacity"]["amount"], "0.00")

            sc = ledger["scenarios"]
            # 1) 正常
            self.assertEqual(sc["normal"]["min_balance"], "10700.00")
            self.assertEqual(sc["normal"]["min_date"], "2026-12-09")
            self.assertEqual(sc["normal"]["end_balance"], "11400.00")
            self.assertEqual(sc["normal"]["floor_buffer"], "700.00")
            self.assertFalse(sc["normal"]["breaches_floor"])
            # 2) 独立工资晚到 2 天
            self.assertEqual(sc["salary_delayed"]["min_balance"], "7600.00")
            self.assertEqual(sc["salary_delayed"]["min_date"], "2026-12-16")
            self.assertEqual(sc["salary_delayed"]["end_balance"], "11400.00")
            self.assertEqual(sc["salary_delayed"]["floor_gap"], "2400.00")
            self.assertTrue(sc["salary_delayed"]["breaches_floor"])
            # 3) 独立赎回款晚到 2 天
            self.assertEqual(sc["redemption_delayed"]["min_balance"], "9200.00")
            self.assertEqual(sc["redemption_delayed"]["min_date"], "2026-12-09")
            self.assertEqual(sc["redemption_delayed"]["end_balance"], "11400.00")
            self.assertEqual(sc["redemption_delayed"]["floor_gap"], "800.00")
            self.assertTrue(sc["redemption_delayed"]["breaches_floor"])
            # 4) 赎回全程未到
            self.assertEqual(sc["without_pending"]["min_balance"], "9200.00")
            self.assertEqual(sc["without_pending"]["min_date"], "2026-12-09")
            self.assertEqual(sc["without_pending"]["end_balance"], "9900.00")
            self.assertEqual(sc["without_pending"]["floor_gap"], "800.00")
            self.assertTrue(sc["without_pending"]["breaches_floor"])
            # 5) 组合压力（工资晚到 + 赎回未到）
            self.assertEqual(sc["combined_stress"]["min_balance"], "6100.00")
            self.assertEqual(sc["combined_stress"]["min_date"], "2026-12-16")
            self.assertEqual(sc["combined_stress"]["end_balance"], "9900.00")
            self.assertEqual(sc["combined_stress"]["floor_gap"], "3900.00")
            self.assertTrue(sc["combined_stress"]["breaches_floor"])

            # 逐日明细：30 天（12-02 至 12-31），12-16 在组合压力下标为最低日且破底线
            self.assertEqual(len(sc["combined_stress"]["daily"]), 30)
            day16 = next(r for r in sc["combined_stress"]["daily"] if r["date"] == "2026-12-16")
            self.assertEqual(day16["intraday_min_balance"], "6100.00")
            self.assertTrue(day16["is_min_day"])
            self.assertTrue(day16["breaches_floor"])

            # 主库与模拟库零写入
            self.assertEqual(_db_business_fingerprint(main_db, main_tables), main_fp)
            self.assertEqual(_file_sha256(sim_db), sim_sha)

    def test_combined_stress_overrides_four_positive_standalone_scenarios(self) -> None:
        """四个独立情景均有正额度，但组合压力将首屏上限与买入意图统一压至 0.00。"""
        with tempfile.TemporaryDirectory() as tmp:
            svc, _, _ = self._make_svc(Path(tmp))
            profile = {
                "starting_cash": "14500.00",
                "cash_verified_at": "2026-12-02 14:00",
                "cash_floor": "10000.00",
                "one_time_budget": "5000.00",
                "monthly_extra_budget": "2000.00",
                "horizon_end_date": "2026-12-31",
                "salary_delay_days": 2,
                "redemption_delay_days": 2,
                "cash_events": [
                    {
                        "id": "ev-red",
                        "label": "赎回待到账",
                        "direction": "inflow",
                        "category": "pending_redemption",
                        "amount": "2000.00",
                        "event_date": "2026-12-08",
                        "status": "pending_arrival",
                    },
                    {
                        "id": "ev-out1",
                        "label": "上旬支出",
                        "direction": "outflow",
                        "category": "living_expense",
                        "amount": "3000.00",
                        "event_date": "2026-12-09",
                    },
                    {
                        "id": "ev-sal",
                        "label": "工资",
                        "direction": "inflow",
                        "category": "salary",
                        "amount": "3000.00",
                        "event_date": "2026-12-15",
                    },
                    {
                        "id": "ev-out2",
                        "label": "中旬支出",
                        "direction": "outflow",
                        "category": "living_expense",
                        "amount": "3000.00",
                        "event_date": "2026-12-16",
                    },
                ],
                "channel_conditions": [
                    {
                        "fund_code": "008401",
                        "open_for_subscription": True,
                        "daily_limit": "1000.00",
                        "today_used_amount": "0.00",
                        "min_purchase_amount": "10.00",
                        "purchase_fee_rate": "0",
                    }
                ],
                "action_intents": [
                    {
                        "id": "buy-1",
                        "side": "buy",
                        "fund_code": "008401",
                        "planned_amount": "400.00",
                        "budget_source": "one_time",
                    }
                ],
            }
            svc.save_profile(FundingProfileInput(**profile))
            report = svc.generate_report("stage13-combined-overrides")

            bd = report["cash_ledger"]["shared_cash_pool"]["breakdown"]
            self.assertEqual(bd["normal_allowable"], "3500.00")
            self.assertEqual(bd["salary_delayed_allowable"], "500.00")
            self.assertEqual(bd["redemption_delayed_allowable"], "1500.00")
            self.assertEqual(bd["without_pending_allowable"], "1500.00")
            self.assertEqual(bd["combined_stress_allowable"], "0.00")

            # 默认硬上限被组合压力压至 0.00，首屏与买入意图完全一致
            self.assertEqual(report["cash_ledger"]["max_investable_now"]["amount"], "0.00")
            buy_act = report["actions"]["buy"][0]
            self.assertEqual(buy_act["status"], "blocked")
            self.assertEqual(buy_act["first_amount_cap"], "0.00")
            self.assertEqual(buy_act["executable_amount"], "0.00")

    def test_monthly_dedup_dec_included_jan_still_deducted(self) -> None:
        """必补回归 1：12 月 5 日已计入起点，12 月 9 日重算时 1 月 5 日仍照常扣款。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 先验证校验器：按月规则缺少生效日 / 每月几号 / 已含起点的具体日期均拒绝
            with self.assertRaises(ValidationError):
                FundingProfileInput(
                    cash_events=[
                        {
                            "id": "bad-m1",
                            "label": "缺生效日",
                            "direction": "outflow",
                            "category": "living_expense",
                            "amount": "500.00",
                            "recurrence": "monthly",
                            "day_of_month": 5,
                        }
                    ]
                )
            with self.assertRaises(ValidationError):
                FundingProfileInput(
                    cash_events=[
                        {
                            "id": "bad-m2",
                            "label": "勾选已含却缺日期",
                            "direction": "outflow",
                            "category": "living_expense",
                            "amount": "500.00",
                            "event_date": "2026-12-01",
                            "recurrence": "monthly",
                            "day_of_month": 5,
                            "included_in_starting_cash": True,
                        }
                    ]
                )

            clock_holder = [datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc)]  # 2026-12-02 14:00 +08
            svc, _, _ = self._make_svc(root, clock=lambda: clock_holder[0])
            profile = {
                "starting_cash": "15000.00",
                "cash_verified_at": "2026-12-02 14:00",
                "cash_floor": "10000.00",
                "horizon_end_date": "2027-01-31",
                "cash_events": [
                    {
                        "id": "ev-living-m",
                        "label": "每月生活费",
                        "direction": "outflow",
                        "category": "living_expense",
                        "amount": "1000.00",
                        "event_date": "2026-11-01",
                        "recurrence": "monthly",
                        "day_of_month": 5,
                        "included_in_starting_cash": True,
                        "included_occurrence_date": "2026-11-05",
                    }
                ],
            }
            svc.save_profile(FundingProfileInput(**profile))
            rep_dec2 = svc.generate_report("dedup-dec2")
            normal_dec2 = rep_dec2["cash_ledger"]["scenarios"]["normal"]
            self.assertEqual(normal_dec2["end_balance"], "13000.00")

            # 推进到 2026-12-09 重新生成报告（并更新核对日）
            clock_holder[0] = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)
            profile["cash_verified_at"] = "2026-12-09 14:00"
            profile["cash_events"][0]["included_occurrence_date"] = "2026-12-05"
            svc.save_profile(FundingProfileInput(**profile))
            rep_dec9 = svc.generate_report("dedup-dec9")
            normal_dec9 = rep_dec9["cash_ledger"]["scenarios"]["normal"]
            # 12-05 已按具体日期跳过且不报逾期；2027-01-05 仍照常扣款 -> 期末 14,000.00
            self.assertEqual(normal_dec9["end_balance"], "14000.00")
            jan5 = next(r for r in normal_dec9["daily"] if r["date"] == "2027-01-05")
            self.assertEqual(jan5["outflow_total"], "1000.00")
            self.assertEqual(rep_dec9["cash_ledger"]["capacity_status"], "ready")

            profile["cash_events"].append({
                "id": "overdue-once", "label": "另列欠款", "direction": "outflow",
                "amount": "200.00", "event_date": "2026-11-05",
            })
            svc.save_profile(FundingProfileInput(**profile))
            with_arrears = svc.generate_report("dedup-dec9-arrears")["cash_ledger"]
            self.assertEqual(with_arrears["capacity_status"], "needs_verification")
            self.assertEqual(with_arrears["scenarios"]["normal"]["daily"][0]["outflow_total"], "200.00")

    def test_cash_summary_separates_reference_limits_from_verified_shared_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc, _, _ = self._make_svc(Path(tmp))
            profile = dict(
                starting_cash="12000", cash_floor="10000", cash_verified_at="2026-12-01",
                one_time_budget="3000", monthly_extra_budget="1000", used_monthly_budget="500",
            )
            svc.save_profile(FundingProfileInput(**profile))
            pending = svc.generate_report("cash-not-verified")
            self.assertEqual(pending["hero"]["capacity_status"], "needs_verification")
            self.assertEqual(pending["hero"]["max_investable_now"], "2000.00")
            self.assertIn("核对", pending["hero"]["next_step_headline"])
            self.assertNotIn("可投", pending["hero"]["next_step_headline"])
            self.assertNotIn("当前核对可用现金", "".join(pending["plain_summary"]))
            self.assertNotIn("最早", "".join(pending["plain_summary"]))

            profile["cash_verified_at"] = "2026-12-02"
            svc.save_profile(FundingProfileInput(**profile))
            ready = svc.generate_report("cash-verified")
            self.assertEqual(ready["hero"]["capacity_status"], "ready")
            self.assertEqual(ready["hero"]["monthly_additional_capacity"], "500.00")
            pool = ready["cash_ledger"]["shared_cash_pool"]
            self.assertEqual(pool["combined_total_cap"], "2000.00")
            self.assertEqual(pool["monthly_remaining_after_max_one_time"], "0.00")
            self.assertEqual(pool["one_time_remaining_after_max_monthly"], "1500.00")
            self.assertIn("合计上限 2,000.00 元", "".join(ready["plain_summary"]))

    def test_overdue_unreconciled_and_stale_verified_at(self) -> None:
        """起点过旧标待核对；逾期未核对支出按今日待扣；逾期未核对收入继续列为在途。"""
        with tempfile.TemporaryDirectory() as tmp:
            svc, _, _ = self._make_svc(Path(tmp))
            profile = {
                "starting_cash": "12000.00",
                "cash_verified_at": "2026-12-01 10:00",  # 早于报告日 2026-12-02
                "cash_floor": "10000.00",
                "horizon_end_date": "2026-12-31",
                "cash_events": [
                    {
                        "id": "ev-old-out",
                        "label": "未核对旧账单",
                        "direction": "outflow",
                        "category": "living_expense",
                        "amount": "1500.00",
                        "event_date": "2026-12-01",
                        "included_in_starting_cash": False,
                    },
                    {
                        "id": "ev-old-in",
                        "label": "逾期未确认报销",
                        "direction": "inflow",
                        "category": "other",
                        "amount": "2000.00",
                        "event_date": "2026-12-01",
                        "included_in_starting_cash": False,
                    },
                ],
                "channel_conditions": [
                    {
                        "fund_code": "008401",
                        "open_for_subscription": True,
                        "daily_limit": "1000.00",
                        "min_purchase_amount": "10.00",
                        "purchase_fee_rate": "0",
                    }
                ],
                "action_intents": [
                    {
                        "id": "buy-check",
                        "side": "buy",
                        "fund_code": "008401",
                        "planned_amount": "300.00",
                    }
                ],
            }
            svc.save_profile(FundingProfileInput(**profile))
            report = svc.generate_report("stage13-stale-overdue")

            ledger = report["cash_ledger"]
            self.assertEqual(ledger["capacity_status"], "needs_verification")
            # 12,000 - 1,500(旧支出保守今日扣) - 10,000(底线) = 500.00，旧收入 2,000 未抬高额度
            self.assertEqual(ledger["max_investable_now"]["amount"], "500.00")
            self.assertEqual(ledger["scenarios"]["normal"]["end_balance"], "10500.00")
            gap_codes = {g["code"] for g in report["gaps"]}
            self.assertTrue({"cash_verified_stale", "overdue_outflow_unreconciled", "overdue_inflow_pending"}.issubset(gap_codes))
            # 买入意图降级为 needs_review（不直接标可执行）
            self.assertEqual(report["actions"]["buy"][0]["status"], "needs_review")
            self.assertIn("核对", report["hero"]["next_step_headline"])
            self.assertNotIn("当前核对可用现金", report["plain_summary"][0])

    def test_horizon_end_truncation_defers_shifted_inflow(self) -> None:
        """12-31 工资延后 2 天落入 2027-01-02，不计入 12 月期末余额，留作期末在途。"""
        with tempfile.TemporaryDirectory() as tmp:
            svc, _, _ = self._make_svc(Path(tmp))
            profile = {
                "starting_cash": "12000.00",
                "cash_verified_at": "2026-12-02 14:00",
                "cash_floor": "10000.00",
                "horizon_end_date": "2026-12-31",
                "salary_delay_days": 2,
                "cash_events": [
                    {
                        "id": "ev-sal-end",
                        "label": "月末工资",
                        "direction": "inflow",
                        "category": "salary",
                        "amount": "5000.00",
                        "event_date": "2026-12-31",
                    }
                ],
            }
            svc.save_profile(FundingProfileInput(**profile))
            report = svc.generate_report("stage13-horizon-trunc")

            sc = report["cash_ledger"]["scenarios"]
            self.assertEqual(sc["normal"]["end_balance"], "17000.00")
            self.assertEqual(sc["normal"]["deferred_after_horizon_total"], "0.00")
            self.assertEqual(sc["salary_delayed"]["end_balance"], "12000.00")
            self.assertEqual(sc["salary_delayed"]["deferred_after_horizon_total"], "5000.00")
            self.assertEqual(sc["salary_delayed"]["deferred_after_horizon_inflows"][0]["shifted_date"], "2027-01-02")
            self.assertEqual(sc["combined_stress"]["end_balance"], "12000.00")

    def test_today_zero_future_cash_window_channel_pending_review(self) -> None:
        """必补回归 2：今日 0 元，未来有现金余量，但渠道额度待当日核实；按未来候选日复算方案。"""
        with tempfile.TemporaryDirectory() as tmp:
            svc, _, _ = self._make_svc(Path(tmp))
            # 12-02 起点 10,500，12-05 支出 800（最低 9,700 < 10,000 -> 今日上限 0），12-15 工资 +3,000（延后到 12-17）
            # 因此 12-17（周四）起至期末 5 情景均有余量 2,700 元；同时今日渠道剩余 5 < 起购额 10
            profile = {
                "starting_cash": "10500.00",
                "cash_verified_at": "2026-12-02 14:00",
                "cash_floor": "10000.00",
                "one_time_budget": "2000.00",
                "horizon_end_date": "2026-12-31",
                "salary_delay_days": 2,
                "cash_events": [
                    {
                        "id": "ev-early-bill",
                        "label": "上旬账单",
                        "direction": "outflow",
                        "category": "living_expense",
                        "amount": "800.00",
                        "event_date": "2026-12-05",
                    },
                    {
                        "id": "ev-mid-sal",
                        "label": "月中工资",
                        "direction": "inflow",
                        "category": "salary",
                        "amount": "3000.00",
                        "event_date": "2026-12-15",
                    },
                ],
                "channel_conditions": [
                    {
                        "fund_code": "008401",
                        "open_for_subscription": True,
                        "daily_limit": "100.00",
                        "today_used_amount": "95.00",
                        "today_used_included_in_starting_cash": True,
                        "min_purchase_amount": "10.00",
                        "purchase_fee_rate": "0",
                    }
                ],
                "action_intents": [
                    {
                        "id": "buy-future",
                        "side": "buy",
                        "fund_code": "008401",
                        "planned_amount": "80.00",
                    }
                ],
            }
            svc.save_profile(FundingProfileInput(**profile))
            report = svc.generate_report("stage13-future-window")

            # 无候选底账：今日 0 元，但最早在 2026-12-17（工资晚到 2 天后次日）有未来现金窗口且附前期缺口警告
            ea = report["cash_ledger"]["earliest_action"]
            self.assertEqual(report["cash_ledger"]["max_investable_now"]["amount"], "0.00")
            self.assertEqual(ea["status"], "future_cash_window")
            # 12-17 当日盘中先扣（无流出）仍是 9,700，日终才入工资变为 12,700，所以 12-18 盘中最低起才 > 10,000！
            self.assertEqual(ea["effective_trade_date"], "2026-12-18")
            self.assertEqual(ea["reference_safe_amount"], "2000.00")
            self.assertIsNotNone(ea["prior_breach_warning"])

            # 买入意图：今日阻断，最早复核日为 2026-12-18（不沿用今日剩余 5 元），金额待当日核实
            buy_act = report["actions"]["buy"][0]
            self.assertEqual(buy_act["status"], "blocked")
            self.assertIsNone(buy_act["executable_amount"])
            self.assertEqual(buy_act["timing"]["timing_status"], "future_review_channel_pending")
            self.assertEqual(buy_act["timing"]["earliest_review_date"], "2026-12-18")
            self.assertEqual(buy_act["timing"]["future_cash_allowable"], "2000.00")
            self.assertTrue(buy_act["timing"]["channel_amount_pending_review"])

            # 方案对照表按同一未来候选日 2026-12-18 扣款复算
            future_sc = next(s for s in report["scenarios"] if s["key"] == "future_candidate_window")
            self.assertIn("2026-12-18", future_sc["title"])
            self.assertEqual(future_sc["total_purchase_outflow"], "80.00")
            self.assertEqual(future_sc["cash"]["end_balance_after_pending"], "12620.00")

    def test_after_cutoff_buy_requires_review_within_horizon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            now = datetime(2026, 12, 2, 7, tzinfo=timezone.utc)
            svc, _, _ = self._make_svc(Path(tmp), clock=lambda: now)
            for horizon, expected_date in (("2026-12-02", None), ("2026-12-03", "2026-12-03")):
                with self.subTest(horizon=horizon):
                    svc.save_profile(FundingProfileInput(
                        starting_cash="12000", cash_floor="10000", cash_verified_at="2026-12-02 15:00",
                        horizon_end_date=horizon,
                        channel_conditions=[{
                            "fund_code": "008401", "daily_limit": "2000", "min_purchase_amount": "10",
                            "purchase_fee_rate": "0",
                        }],
                        action_intents=[{
                            "id": "buy", "side": "buy", "fund_code": "008401", "planned_amount": "1000",
                        }],
                    ))
                    report = svc.generate_report(f"cutoff-buy-{horizon}")
                    buy = report["actions"]["buy"][0]
                    self.assertNotEqual(buy["status"], "executable")
                    self.assertIsNone(buy["executable_amount"])
                    self.assertEqual(buy["timing"]["payment_deduction_date"], expected_date)
                    self.assertEqual(buy["timing"]["earliest_review_date"], expected_date)
                    self.assertEqual(report["scenarios"][1]["total_purchase_outflow"], "0.00")

    def test_blocked_recurring_switch_keeps_original_deduction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc, _, _ = self._make_svc(Path(tmp))
            for amount, expected_switch, expected_other in (
                ("50", None, "300.00"),
                ("400", "400.00", "600.00"),
            ):
                with self.subTest(amount=amount):
                    svc.save_profile(FundingProfileInput(
                        starting_cash="11000", cash_floor="10000", cash_verified_at="2026-12-02 14:00",
                        recurring_plans=[{
                            "id": "r", "fund_code": "008401", "fund_name": "原定投", "amount": "700",
                            "frequency": "weekly", "weekday": 3, "start_date": "2026-12-02", "end_date": "2026-12-02",
                        }],
                        channel_conditions=[
                            {"fund_code": code, "daily_limit": "2500", "min_purchase_amount": "100", "purchase_fee_rate": "0"}
                            for code in ("008401", "007195")
                        ],
                        action_intents=[
                            {"id": "switch", "side": "buy", "fund_code": "008401", "planned_amount": amount,
                             "budget_source": "recurring_switch"},
                            {"id": "other", "side": "buy", "fund_code": "007195", "planned_amount": "1000"},
                        ],
                    ))
                    report = svc.generate_report(f"recurring-switch-{amount}")
                    switch, other = report["actions"]["buy"]
                    self.assertEqual(switch["executable_amount"], expected_switch)
                    if expected_switch is None:
                        self.assertIsNone(switch["timing"]["earliest_review_date"])
                    self.assertEqual(other["executable_amount"], expected_other)
                    self.assertEqual(report["scenarios"][1]["total_purchase_outflow"], "1000.00")
                    self.assertEqual(report["scenarios"][1]["cash"]["combined_stress_min"], "10000.00")

    def test_future_buy_respects_cash_and_budget_allocated_to_today(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc, _, _ = self._make_svc(Path(tmp))
            profile = FundingProfileInput(
                starting_cash="11500", cash_floor="10000", cash_verified_at="2026-12-02 14:00",
                channel_conditions=[
                    {"fund_code": "008401", "daily_limit": "1500", "today_used_amount": "1495",
                     "min_purchase_amount": "10", "purchase_fee_rate": "0"},
                    {"fund_code": "007195", "daily_limit": "2500", "min_purchase_amount": "10",
                     "purchase_fee_rate": "0"},
                ],
                action_intents=[
                    {"id": "future", "side": "buy", "fund_code": "008401", "planned_amount": "1000"},
                    {"id": "today", "side": "buy", "fund_code": "007195", "planned_amount": "1000"},
                ],
            )
            for budget, expected, expected_total, expected_min in (
                ("1400.00", "400.00", "1400.00", "10100.00"),
                ("2000.00", "500.00", "1500.00", "10000.00"),
            ):
                with self.subTest(budget=budget):
                    svc.save_profile(profile.model_copy(update={"one_time_budget": budget}))
                    report = svc.generate_report(f"multi-buy-reservations-{budget}")
                    future, today = report["actions"]["buy"]
                    self.assertEqual(today["executable_amount"], "1000.00")
                    self.assertEqual(future["timing"]["earliest_review_date"], "2026-12-03")
                    self.assertEqual(future["timing"]["future_cash_allowable"], expected)
                    scenario = next(row for row in report["scenarios"] if row["key"] == "future_candidate_window")
                    self.assertEqual(scenario["total_purchase_outflow"], expected_total)
                    self.assertEqual(scenario["cash"]["combined_stress_min"], expected_min)

    def test_suspended_fund_recovery_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc, _, _ = self._make_svc(Path(tmp))
            profile = {
                "starting_cash": "15000.00",
                "cash_verified_at": "2026-12-02 14:00",
                "cash_floor": "10000.00",
                "horizon_end_date": "2026-12-31",
                "channel_conditions": [
                    {
                        "fund_code": "008401",
                        "open_for_subscription": False,
                        "min_purchase_amount": "10.00",
                        "purchase_fee_rate": "0",
                    }
                ],
                "action_intents": [
                    {
                        "id": "buy-susp",
                        "side": "buy",
                        "fund_code": "008401",
                        "planned_amount": "500.00",
                    }
                ],
            }
            svc.save_profile(FundingProfileInput(**profile))
            report = svc.generate_report("stage13-suspended")
            buy_act = report["actions"]["buy"][0]
            self.assertEqual(buy_act["status"], "blocked")
            self.assertEqual(buy_act["timing"]["timing_status"], "suspended_recovery_unknown")
            self.assertIsNone(buy_act["timing"]["effective_trade_date"])
            self.assertIsNone(buy_act["timing"]["earliest_review_date"])

    def test_cutoff_1500_valid_until_and_2027_calendar_safe_boundaries(self) -> None:
        """14:59:59 归当日且 valid_until 截断至 15:00；15:00:00 整归次日；跨入 2027 不抛错且按频率估扣定投。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1) 14:45:00 -> valid_until 截断至 15:00:00 北京时间（UTC 07:00:00）
            t_1445 = datetime(2026, 12, 2, 6, 45, 0, tzinfo=timezone.utc)
            svc1, _, _ = self._make_svc(root / "c1", clock=lambda: t_1445)
            svc1.save_profile(
                FundingProfileInput(
                    starting_cash="15000.00",
                    cash_verified_at="2026-12-02 14:40",
                    cash_floor="10000.00",
                    horizon_end_date="2026-12-31",
                )
            )
            r1 = svc1.generate_report("cutoff-1445")
            self.assertEqual(r1["valid_until"], "2026-12-02T07:00:00.000000Z")
            self.assertEqual(r1["cash_ledger"]["earliest_action"]["effective_trade_date"], "2026-12-02")

            # 2) 15:00:00 整 -> 切换至下一有效交易日 2026-12-03
            t_1500 = datetime(2026, 12, 2, 7, 0, 0, tzinfo=timezone.utc)
            svc2, _, _ = self._make_svc(root / "c2", clock=lambda: t_1500)
            svc2.save_profile(
                FundingProfileInput(
                    starting_cash="15000.00",
                    cash_verified_at="2026-12-02 15:00",
                    cash_floor="10000.00",
                    horizon_end_date="2026-12-31",
                )
            )
            r2 = svc2.generate_report("cutoff-1500")
            self.assertEqual(r2["cash_ledger"]["earliest_action"]["effective_trade_date"], "2026-12-03")
            self.assertEqual(r2["cash_ledger"]["earliest_action"]["payment_deduction_date"], "2026-12-03")

            # 3) 2026-12-31 15:00:00 跨入 2027 年：不抛错、最早可动日标 calendar_unverified，且 2027 年 4 种频率定投按规则估扣
            t_yearend_1500 = datetime(2026, 12, 31, 7, 0, 0, tzinfo=timezone.utc)
            svc3, _, _ = self._make_svc(root / "c3", clock=lambda: t_yearend_1500)
            svc3.save_profile(
                FundingProfileInput(
                    starting_cash="50000.00",
                    cash_verified_at="2026-12-31 15:00",
                    cash_floor="10000.00",
                    horizon_end_date="2027-02-05",
                    recurring_plans=[
                        {
                            "id": "r-daily",
                            "fund_code": "008401",
                            "fund_name": "日定投",
                            "amount": "100.00",
                            "frequency": "daily_trading",
                            "start_date": "2027-01-01",
                            "end_date": "2027-01-31",
                        },
                        {
                            "id": "r-monthly-shift",
                            "fund_code": "007195",
                            "fund_name": "月末顺延定投",
                            "amount": "500.00",
                            "frequency": "monthly",
                            "day_of_month": 31,
                            "start_date": "2027-01-01",
                            "end_date": "2027-02-05",
                        },
                        {
                            "id": "r-monthly-dropped",
                            "fund_code": "016665",
                            "fund_name": "超截止日不扣定投",
                            "amount": "300.00",
                            "frequency": "monthly",
                            "day_of_month": 31,
                            "start_date": "2027-01-01",
                            "end_date": "2027-01-31",
                        },
                    ],
                )
            )
            r3 = svc3.generate_report("cutoff-2027-cross")
            ea3 = r3["cash_ledger"]["earliest_action"]
            self.assertEqual(ea3["status"], "calendar_unverified")
            self.assertIsNone(ea3["effective_trade_date"])
            # 2027-01 共 21 个周一至周五 -> r-daily = 2,100；2027-01-31 周日顺延至 2027-02-01 -> r-monthly-shift = 500；
            # r-monthly-dropped 顺延至 2027-02-01 > end_date(2027-01-31) 故不扣！合计 2,600 -> 期末 47,400.00
            self.assertEqual(r3["cash_ledger"]["scenarios"]["normal"]["end_balance"], "47400.00")
            feb1 = next(row for row in r3["cash_ledger"]["scenarios"]["normal"]["daily"] if row["date"] == "2027-02-01")
            self.assertEqual(feb1["outflow_total"], "500.00")
            # 36 个月跑道在首月无已核实交易日时仍正常给出保守假设
            self.assertTrue(any("首月无已核实交易日" in a for a in r3["cash_ledger"]["monthly_runway"]["assumptions"]))

            # 4) 2026-12-31 14:00:00（15:00 前）-> 当日有效，但确认日跨入 2027 标 calendar_unverified 不抛错
            t_yearend_1400 = datetime(2026, 12, 31, 6, 0, 0, tzinfo=timezone.utc)
            svc4, _, _ = self._make_svc(root / "c4", clock=lambda: t_yearend_1400)
            svc4.save_profile(
                FundingProfileInput(
                    starting_cash="20000.00",
                    cash_verified_at="2026-12-31 14:00",
                    cash_floor="10000.00",
                    horizon_end_date="2027-01-31",
                    recurring_plans=[
                        {
                            "id": "r-weekly-2027",
                            "fund_code": "008401",
                            "fund_name": "周定投",
                            "amount": "100.00",
                            "frequency": "weekly",
                            "weekday": 4,
                            "start_date": "2026-12-31",
                            "end_date": "2027-01-31",
                        },
                        {
                            "id": "r-biweekly-2027",
                            "fund_code": "007195",
                            "fund_name": "双周定投",
                            "amount": "200.00",
                            "frequency": "biweekly",
                            "weekday": 4,
                            "start_date": "2026-12-31",
                            "end_date": "2027-01-31",
                        },
                    ],
                )
            )
            r4 = svc4.generate_report("cutoff-20261231-1400")
            ea4 = r4["cash_ledger"]["earliest_action"]
            self.assertEqual(ea4["effective_trade_date"], "2026-12-31")
            self.assertIsNone(ea4["estimated_confirm_date"])
            self.assertEqual(ea4["calendar_status"], "calendar_unverified")
            # 2026-12-31(周四), 2027-01-07, 01-14, 01-21, 01-28: weekly 5 次 = 500; biweekly 3 次(12-31, 01-14, 01-28) = 600; 合计 1,100
            self.assertEqual(r4["cash_ledger"]["scenarios"]["normal"]["end_balance"], "18900.00")

    def test_monthly_runway_touch_vs_breach_zero_baseline_and_shared_pool(self) -> None:
        """验证 36 个月跑道（碰到/跌破/36个月内未触线/零追加仍有缺口/period_remaining 仅扣一次）与共用余量。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Case A: 正余量 + 共用现金余量 + 精确碰到与跌破 + period_remaining 仅扣 1 次
            svc_a, _, _ = self._make_svc(root / "a")
            svc_a.save_profile(
                FundingProfileInput(
                    starting_cash="12000.00",
                    cash_verified_at="2026-12-02 14:00",
                    cash_floor="10000.00",
                    one_time_budget="1500.00",
                    monthly_extra_budget="1000.00",
                    horizon_end_date="2026-12-31",
                    cash_events=[
                        {
                            "id": "sal",
                            "label": "月薪",
                            "direction": "inflow",
                            "category": "salary",
                            "amount": "5000.00",
                            "event_date": "2026-12-01",
                            "recurrence": "monthly",
                            "day_of_month": 25,
                        },
                        {
                            "id": "liv",
                            "label": "月开销",
                            "direction": "outflow",
                            "category": "living_expense",
                            "amount": "4500.00",
                            "event_date": "2026-12-01",
                            "recurrence": "monthly",
                            "day_of_month": 28,
                        },
                    ],
                    recurring_plans=[
                        {
                            "id": "rec-once",
                            "fund_code": "007195",
                            "fund_name": "本期汇总定投",
                            "amount": "200.00",
                            "frequency": "period_remaining",
                            "start_date": "2026-12-04",
                            "end_date": "2026-12-31",
                        }
                    ],
                )
            )
            rep_a = svc_a.generate_report("runway-a")
            pool = rep_a["cash_ledger"]["shared_cash_pool"]
            # 12-02 12,000 -> 12-04 扣 200 -> 11,800 -> 12-25 工资(延后 12-27) -> 12-28 扣 4,500 -> 12,300
            # 硬余量 = 11,800 - 10,000 = 1,800.00
            self.assertEqual(pool["stress_safe_cash_allowable"], "1800.00")
            self.assertEqual(rep_a["cash_ledger"]["max_investable_now"]["amount"], "1500.00")
            self.assertEqual(rep_a["cash_ledger"]["monthly_additional_capacity"]["amount"], "1000.00")
            self.assertEqual(pool["combined_total_cap"], "1800.00")
            self.assertEqual(pool["monthly_remaining_after_max_one_time"], "300.00")
            self.assertEqual(pool["one_time_remaining_after_max_monthly"], "800.00")

            rw_a = rep_a["cash_ledger"]["monthly_runway"]
            # 零追加每月净增 500 -> 36 个月内未触线（且 period_remaining 只扣 1 次 200）
            self.assertEqual(rw_a["baseline_zero_extra"]["status_text"], "36 个月内未触及保留线")
            # 按月追加 1,000 -> 每月净减 500，必然在 36 个月内跌破保留线
            self.assertTrue(rw_a["with_configured_extra"]["breaches_floor"])
            self.assertIsNotNone(rw_a["with_configured_extra"]["first_breach"])

            # Case B: 零追加基线即跌破保留线 -> 显示「零追加仍有缺口」并给出缺口金额
            svc_b, _, _ = self._make_svc(root / "b")
            svc_b.save_profile(
                FundingProfileInput(
                    starting_cash="11000.00",
                    cash_verified_at="2026-12-02 14:00",
                    cash_floor="10000.00",
                    monthly_extra_budget="500.00",
                    horizon_end_date="2026-12-31",
                    cash_events=[
                        {
                            "id": "liv-b",
                            "label": "高生活费",
                            "direction": "outflow",
                            "category": "living_expense",
                            "amount": "2000.00",
                            "event_date": "2026-12-01",
                            "recurrence": "monthly",
                            "day_of_month": 10,
                        }
                    ],
                )
            )
            rep_b = svc_b.generate_report("runway-b")
            rw_b = rep_b["cash_ledger"]["monthly_runway"]
            self.assertTrue(rw_b["baseline_zero_extra"]["breaches_floor"])
            self.assertIn("零追加仍有缺口", rw_b["baseline_zero_extra"]["status_text"])
            self.assertEqual(rw_b["max_sustainable_monthly_extra_36m"], "0.00")

            # Case C: 精确碰到保留线但不跌破（touches_floor=True, breaches_floor=False）
            svc_c, _, _ = self._make_svc(root / "c")
            svc_c.save_profile(
                FundingProfileInput(
                    starting_cash="11000.00",
                    cash_verified_at="2026-12-02 14:00",
                    cash_floor="10000.00",
                    monthly_extra_budget="1000.00",
                    horizon_end_date="2026-12-31",
                    cash_events=[
                        {
                            "id": "sal-c",
                            "label": "月薪",
                            "direction": "inflow",
                            "category": "salary",
                            "amount": "2000.00",
                            "event_date": "2026-12-01",
                            "recurrence": "monthly",
                            "day_of_month": 20,
                        },
                        {
                            "id": "liv-c",
                            "label": "开销",
                            "direction": "outflow",
                            "category": "living_expense",
                            "amount": "1000.00",
                            "event_date": "2026-12-01",
                            "recurrence": "monthly",
                            "day_of_month": 25,
                        },
                    ],
                )
            )
            rep_c = svc_c.generate_report("runway-c")
            rw_c = rep_c["cash_ledger"]["monthly_runway"]["with_configured_extra"]
            # 首月 12-02 扣 1000 -> 恰好 10,000.00 碰到保留线；每月净额 2000 - 1000 - 1000 = 0，后续每月 1 日回到 10,000 不跌破
            self.assertTrue(rw_c["touches_floor"])
            self.assertFalse(rw_c["breaches_floor"])
            self.assertEqual(rw_c["first_touch"]["month_index"], 1)
            self.assertIsNone(rw_c["first_breach"])
            self.assertIn("碰到保留线", rw_c["status_text"])

    def test_legacy_profile_save_and_legacy_frozen_report_read_compatibility(self) -> None:
        """旧版不含阶段 13 新字段的档案保存与旧版冻结报告 JSON 回看均正常兼容。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            svc, main_db, sim_db = self._make_svc(root)
            app = create_app(db_path=main_db, simulation_db_path=sim_db, portfolio_analysis_service=svc)
            client = TestClient(app, base_url="http://127.0.0.1:8765")

            # 旧版档案载荷（无 redemption_delay_days，cash_events 无 recurrence/day_of_month/end_date/included_occurrence_date）
            legacy_profile = {
                "starting_cash": "12000.00",
                "cash_verified_at": "2026-12-02 14:00",
                "cash_floor": "10000.00",
                "horizon_end_date": "2026-12-31",
                "salary_delay_days": 2,
                "cash_events": [
                    {
                        "id": "old-ev-1",
                        "label": "旧版单次支出",
                        "direction": "outflow",
                        "category": "living_expense",
                        "amount": "500.00",
                        "event_date": "2026-12-05",
                        "status": "planned",
                        "included_in_starting_cash": False,
                        "fund_code": None,
                        "voucher_ref": None,
                        "note": None,
                    }
                ],
                "recurring_plans": [],
                "channel_conditions": [],
                "action_intents": [],
            }
            put_resp = client.put(
                "/api/portfolio-analysis/profile",
                json=legacy_profile,
                headers={"Origin": "http://127.0.0.1:8765"},
            )
            self.assertEqual(put_resp.status_code, 200)
            got_profile = client.get("/api/portfolio-analysis/profile").json()
            self.assertEqual(got_profile["redemption_delay_days"], 2)
            self.assertEqual(got_profile["cash_events"][0]["recurrence"], "once")

            # 直接往私有库注入一条旧版冻结报告 JSON（不含 cash_ledger 及阶段 13 新 hero 字段），验证 GET 回看正常
            legacy_report_json = {
                "schema_version": "portfolio_analysis_report.v1",
                "id": "pa_legacy_001",
                "as_of": "2026-12-02T06:20:00.000000Z",
                "valid_until": "2026-12-02T06:50:00.000000Z",
                "created_at": "2026-12-02T06:20:00.000000Z",
                "note": None,
                "data_scope": "public_catalog_only",
                "model_source": "local_stub",
                "model_name": "local_public_stub",
                "model_label": "本地规则替身",
                "model_config": "local_stub",
                "model_status": "ok",
                "model_error": None,
                "model_validation": {"passed": True, "reason": "ok"},
                "catalog_version": "v1",
                "horizon": {"start_date": "2026-12-02", "end_date": "2026-12-31", "salary_delay_days": 2},
                "plain_summary": ["旧版报告摘要。"],
                "hero": {
                    "starting_cash": "12000.00",
                    "cash_verified_at": "2026-12-02 14:00",
                    "cash_floor": "10000.00",
                    "holdings_total": "12000.00",
                    "holdings_count": 3,
                    "next_step_headline": "维持现状",
                    "executable_action_count": 0,
                    "review_action_count": 0,
                    "first_amount": None,
                    "first_amount_cap": None,
                    "first_amount_status": "none",
                    "first_amount_fund_code": None,
                    "cash_after_first": "12000.00",
                    "min_balance_before_pending": "11500.00",
                    "min_balance_date": "2026-12-05",
                    "end_balance_after_pending": "11500.00",
                    "end_balance_before_pending": "11500.00",
                    "breaches_floor": False,
                    "pending_redemption_total": "0.00",
                    "hold_pre_salary_allowable": "1500.00",
                },
                "actions": {"buy": [], "sell": [], "paused_recurring_codes": []},
                "scenarios": [],
                "reconciliation_items": [],
                "markets": [],
                "holdings": [],
                "comparisons": [],
                "gaps": [],
                "evidence": {},
            }
            with closing(sqlite3.connect(svc.portfolio_db_path)) as conn:
                conn.execute(
                    """INSERT INTO portfolio_reports (
                        id, idempotency_key, request_hash, as_of, valid_until, created_at,
                        source_signature, model_source, model_name, model_label,
                        model_status, model_validation_json, summary_headline, report_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        "pa_legacy_001",
                        "legacy-key-1",
                        "legacy-hash",
                        "2026-12-02T06:20:00.000000Z",
                        "2026-12-02T06:50:00.000000Z",
                        "2026-12-02T06:20:00.000000Z",
                        "old-sig",
                        "local_stub",
                        "local_public_stub",
                        "本地规则替身",
                        "ok",
                        '{"passed":true,"reason":"ok"}',
                        "维持现状",
                        json.dumps(legacy_report_json, ensure_ascii=False),
                    ),
                )
                conn.commit()

            get_old = client.get("/api/portfolio-analysis/reports/pa_legacy_001")
            self.assertEqual(get_old.status_code, 200)
            old_body = get_old.json()
            self.assertEqual(old_body["id"], "pa_legacy_001")
            self.assertNotIn("cash_ledger", old_body)
            self.assertTrue(old_body["expired"])


if __name__ == "__main__":
    unittest.main()
