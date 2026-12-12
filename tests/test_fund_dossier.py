from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping
from unittest.mock import patch

from fastapi.testclient import TestClient

from fund_analysis.cli import main as cli_main
from fund_analysis.fund_data import CHINA_TZ, FundDataFetchError, FundSearchHit
from fund_analysis.fund_dossier import (
    EASTMONEY_ASSET_URL,
    EASTMONEY_DETAIL_URL,
    EASTMONEY_HYPZ_URL,
    EASTMONEY_JJFL_URL_TEMPLATE,
    EASTMONEY_MANAGER_URL,
    EASTMONEY_POSITION_URL,
    FundDossierFetcher,
    FundDossierService,
    FundDossierStore,
    _active_style_drift_assessment,
    build_adjusted_nav_series_from_lsjz,
    build_adjusted_nav_series_from_ping,
    build_peer_comparison,
    classify_fund_profile,
    compute_period_metrics,
    compute_portfolio_overlap,
    compute_share_class_comparison,
    parse_jjfl_html,
    resolve_dossier_db_path,
)
from fund_analysis.fund_data import EASTMONEY_BASIC_URL, EASTMONEY_PING_URL_TEMPLATE
from fund_analysis.portfolio_advisor.public_catalog import DEFAULT_PUBLIC_CATALOG, build_public_evidence_bundle
from fund_analysis.portfolio_advisor.service import PortfolioAnalysisService
from fund_analysis.web.app import create_app
from fund_analysis.web.storage import LocalStorage


SAMPLE_JJFL_A_HTML = """
<h4>交易状态</h4>
<table><tr><td>申购状态</td><td>限大额</td><td>赎回状态</td><td>开放赎回</td></tr></table>
<h4>申购与赎回金额</h4>
<table><tr><td>申购起点</td><td>10.00元</td><td>日累计申购限额</td><td>50.00元</td></tr></table>
<h4>交易确认日</h4>
<table><tr><td>买入确认日</td><td>T+2</td><td>卖出确认日</td><td>T+2</td></tr></table>
<h4>运作费用</h4>
<table><tr><td>管理费率</td><td>1.00%（每年）</td><td>托管费率</td><td>0.20%（每年）</td><td>销售服务费率</td><td>0.00%（每年）</td></tr></table>
<h4>申购费率</h4>
<table>
  <tr><th>适用金额</th><th>原费率 | 优惠参考</th></tr>
  <tr><td>小于100万元</td><td>1.50% | 0.15%</td></tr>
  <tr><td>大于等于500万元</td><td>每笔1000元</td></tr>
</table>
<h4>赎回费率</h4>
<table>
  <tr><th>适用期限</th><th>赎回费率</th></tr>
  <tr><td>小于7天</td><td>1.50%</td></tr>
  <tr><td>大于等于7天，小于1年</td><td>0.50%</td></tr>
  <tr><td>大于等于1年，小于2年</td><td>0.25%</td></tr>
  <tr><td>大于等于2年</td><td>0.00%</td></tr>
</table>
"""

SAMPLE_JJFL_C_HTML = """
<h4>交易状态</h4>
<table><tr><td>申购状态</td><td>限大额</td><td>赎回状态</td><td>开放赎回</td></tr></table>
<h4>申购与赎回金额</h4>
<table><tr><td>申购起点</td><td>10.00元</td><td>日累计申购限额</td><td>50.00元</td></tr></table>
<h4>交易确认日</h4>
<table><tr><td>买入确认日</td><td>T+2</td><td>卖出确认日</td><td>T+2</td></tr></table>
<h4>运作费用</h4>
<table><tr><td>管理费率</td><td>1.00%（每年）</td><td>托管费率</td><td>0.20%（每年）</td><td>销售服务费率</td><td>0.30%（每年）</td></tr></table>
<h4>申购费率</h4>
<table>
  <tr><th>适用金额</th><th>原费率</th></tr>
  <tr><td>任意金额</td><td>0.00%</td></tr>
</table>
<h4>赎回费率</h4>
<table>
  <tr><th>适用期限</th><th>赎回费率</th></tr>
  <tr><td>小于7天</td><td>1.50%</td></tr>
  <tr><td>大于等于7天</td><td>0.00%</td></tr>
</table>
"""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ts_ms(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=CHINA_TZ).timestamp() * 1000)


class FundDossierMathAndParsingTests(unittest.TestCase):
    def test_dividend_reinvested_return_and_drawdown_match_lsjz(self) -> None:
        # 400-day series with a dividend ex-date and a clear peak->trough->recovery
        start = date(2025, 10, 1)
        nw_rows: list[dict[str, Any]] = []
        lsjz_rows: list[dict[str, Any]] = []
        nav = 1.0000
        for i in range(400):
            cur_day = start + timedelta(days=i)
            div_text = ""
            if i == 0:
                nav = 1.0000
            elif i == 100:
                # Peak at 1.2000
                nav = 1.2000
            elif i == 101:
                # Cash dividend 0.10 per unit while underlying is flat -> DWJZ drops to 1.1000
                nav = 1.1000
                div_text = "每份派现金0.1000元"
            elif i == 150:
                # Real 10% drawdown from 1.1000 -> 0.9900
                nav = 0.9900
            elif i == 250:
                # Recover back above pre-trough peak (1.1000 -> 1.1500)
                nav = 1.1500
            elif i == 399:
                nav = 1.2100
            nw_rows.append({"x": _ts_ms(cur_day), "y": nav, "equityReturn": 0.0, "unitMoney": div_text})
            lsjz_div_text = "每10份派现金1.0000元" if div_text else ""
            lsjz_rows.append({"FSRQ": cur_day.isoformat(), "DWJZ": f"{nav:.4f}", "FHSP": lsjz_div_text, "JZZZL": "0.00"})

        ping_series = build_adjusted_nav_series_from_ping(nw_rows)
        lsjz_series = build_adjusted_nav_series_from_lsjz(lsjz_rows)
        self.assertEqual(len(ping_series), len(lsjz_series))
        for p, l in zip(ping_series, lsjz_series):
            self.assertEqual(p[0], l[0])
            self.assertAlmostEqual(p[1], l[1], places=8)

        metrics = {m["key"]: m for m in compute_period_metrics(ping_series, estab_date="2025-10-01")}
        # 1y should have exact 10.00% drawdown (NOT a fake dividend drawdown at day 101!)
        m1y = metrics["1y"]
        self.assertEqual(m1y["status"], "ok")
        self.assertEqual(m1y["max_drawdown_pct"], 10.0)
        self.assertEqual(m1y["trough_date"], (start + timedelta(days=150)).isoformat())
        self.assertEqual(m1y["recovered_date"], (start + timedelta(days=250)).isoformat())
        # 3y history is insufficient -> must NOT fabricate 3y return
        self.assertEqual(metrics["3y"]["status"], "insufficient_history")
        self.assertIsNone(metrics["3y"]["return_pct"])

    def test_parse_jjfl_html_and_share_class_breakeven(self) -> None:
        parsed_a = parse_jjfl_html(SAMPLE_JJFL_A_HTML)
        parsed_c = parse_jjfl_html(SAMPLE_JJFL_C_HTML)
        self.assertEqual(parsed_a["operating_fees"]["management_fee_pct"], 1.0)
        self.assertEqual(parsed_a["operating_fees"]["sales_service_fee_pct"], 0.0)
        self.assertEqual(parsed_a["confirm_rules"]["买入确认日"], "T+2")
        self.assertEqual(parsed_a["purchase_tiers"][0]["original_rate_pct"], "1.5")
        self.assertEqual(parsed_a["purchase_tiers"][0]["discount_ref_rate_pct"], "0.15")
        self.assertEqual(parsed_a["redemption_tiers"][1]["min_days"], 7)
        self.assertEqual(parsed_a["redemption_tiers"][1]["max_days"], 365)

        fees_a = {
            "total_annual_fee_pct": 1.20,
            "sales_service_fee_pct": 0.0,
            "purchase_tiers": parsed_a["purchase_tiers"],
            "redemption_tiers": parsed_a["redemption_tiers"],
        }
        fees_c = {
            "total_annual_fee_pct": 1.50,
            "sales_service_fee_pct": 0.30,
            "purchase_tiers": parsed_c["purchase_tiers"],
            "redemption_tiers": parsed_c["redemption_tiers"],
        }
        comp = compute_share_class_comparison(
            current_code="008401",
            current_name="大成标普500等权重指数(QDII)C人民币",
            current_share_class="C类",
            current_fees=fees_c,
            sibling={
                "code": "096001",
                "name": "大成标普500等权重指数(QDII)A人民币",
                "share_class": "A类",
                "fees": fees_a,
            },
        )
        self.assertEqual(comp["status"], "ok")
        horizons = {h["days"]: h for h in comp["horizons"]}
        # At 90 days: A(disc) = 0.15 + 1.20*90/365 + 0.50 = 0.95%, C = 0 + 1.50*90/365 + 0 = 0.37% -> C wins
        self.assertEqual(horizons[90]["favored_discount"], "C类")
        self.assertAlmostEqual(horizons[90]["a_total_discount_pct"], 0.95, places=2)
        self.assertAlmostEqual(horizons[90]["c_total_pct"], 0.37, places=2)
        # At 730 days (2 years): A redemption drops to 0.00%, A(disc) = 0.15 + 2.40 = 2.55% < C 3.00% -> A wins
        self.assertEqual(horizons[730]["favored_discount"], "A类")
        self.assertEqual(comp["breakeven_days_discount"], 487)

    def test_share_class_breakeven_accounts_for_later_redemption_tiers(self) -> None:
        parsed_a = parse_jjfl_html(SAMPLE_JJFL_A_HTML.replace("1.50% | 0.15%", "0.20% | 0.02%"))
        parsed_c = parse_jjfl_html(SAMPLE_JJFL_C_HTML.replace(
            "<tr><td>大于等于7天</td><td>0.00%</td></tr>",
            "<tr><td>大于等于7天，小于30天</td><td>0.50%</td></tr>"
            "<tr><td>大于等于30天</td><td>0.00%</td></tr>",
        ))
        a_fees = {**parsed_a, "total_annual_fee_pct": 1.20}
        c_fees = {**parsed_c, "total_annual_fee_pct": 1.50}
        comparison = dict(
            current_code="000001",
            current_name="示例 A",
            current_share_class="A类",
            current_fees=a_fees,
            sibling={"code": "000002", "name": "示例 C", "share_class": "C类", "fees": c_fees},
        )
        result = compute_share_class_comparison(**comparison)
        self.assertEqual(result["breakeven_days_discount"], 365)
        self.assertEqual(next(h for h in result["horizons"] if h["days"] == 30)["favored_discount"], "C类")

        a_fees["redemption_tiers"] = []
        result = compute_share_class_comparison(**comparison)
        self.assertEqual(result["status"], "fee_incomplete")
        self.assertIsNone(result["breakeven_days_discount"])


class FundDossierFetcherAndOverlapTests(unittest.TestCase):
    def _build_fake_fetcher(
        self, *, fee_page_available: bool = True, c_fee_html: str = SAMPLE_JJFL_C_HTML
    ) -> FundDossierFetcher:
        start = date(2023, 1, 1)
        nw_js = "var Data_netWorthTrend = " + json.dumps(
            [{"x": _ts_ms(start + timedelta(days=i * 3)), "y": round(1.0 + i * 0.002, 4), "equityReturn": 0.2, "unitMoney": ""} for i in range(420)]
        ) + ";"

        def json_getter(url: str, params: Mapping[str, str]) -> Mapping[str, Any]:
            code = params.get("FCODE") or params.get("fundCode") or ""
            if url == EASTMONEY_BASIC_URL:
                if code == "009860":
                    return {"Datas": {
                        "FCODE": "009860", "SHORTNAME": "易方达中证银行ETF联接(LOF)C", "FTYPE": "指数型-股票",
                        "BENCH": "中证银行指数收益率*95%+活期*5%", "INDEXCODE": "399986", "INDEXNAME": "中证银行",
                        "ENDNAV": "1200000000", "FEGMRQ": "2026-09-30", "ESTABDATE": "2020-08-01",
                        "TRKERROR": "0.0965", "SGZT": "开放申购", "SHZT": "开放赎回", "MAXSG": "100000000000",
                        "MINSG": "10", "DWJZ": "1.3520", "FSRQ": "2026-12-08", "RZDF": "0.45",
                    }}
                if code == "008401":
                    return {"Datas": {
                        "FCODE": "008401", "SHORTNAME": "大成标普500等权重指数(QDII)C人民币", "FTYPE": "指数型-海外股票",
                        "BENCH": "标普500等权重指数(全收益指数)", "INDEXCODE": "SP500EWTR", "INDEXNAME": "S&P 500 EW",
                        "ENDNAV": "281107976.62", "FEGMRQ": "2026-09-30", "ESTABDATE": "2023-08-30",
                        "TRKERROR": "0.0957", "SGZT": "限大额", "SHZT": "开放赎回", "MAXSG": "50",
                        "MINSG": "10", "DWJZ": "2.7938", "FSRQ": "2026-12-07", "RZDF": "-0.86",
                    }}
                if code == "096001":
                    return {"Datas": {
                        "FCODE": "096001", "SHORTNAME": "大成标普500等权重指数(QDII)A人民币", "FTYPE": "指数型-海外股票",
                        "BENCH": "标普500等权重指数(全收益指数)", "INDEXCODE": "SP500EWTR", "INDEXNAME": "S&P 500 EW",
                        "ENDNAV": "882881554.85", "FEGMRQ": "2026-09-30", "ESTABDATE": "2011-03-23",
                        "TRKERROR": "0.0957", "SGZT": "限大额", "SHZT": "开放赎回", "MAXSG": "50",
                        "MINSG": "10", "DWJZ": "2.8900", "FSRQ": "2026-12-07", "RZDF": "-0.85",
                    }}
                if code == "004103":
                    return {"Datas": {
                        "FCODE": "004103", "SHORTNAME": "中信保诚稳悦债券C", "FTYPE": "债券型-长债",
                        "BENCH": "中证综合债指数收益率", "ENDNAV": "8979090000", "FEGMRQ": "2026-09-30",
                        "ESTABDATE": "2017-01-01", "SGZT": "开放申购", "SHZT": "开放赎回",
                        "DWJZ": "1.1877", "FSRQ": "2026-12-08", "RZDF": "-0.11",
                    }}
                if code == "016665":
                    return {"Datas": {
                        "FCODE": "016665", "SHORTNAME": "天弘全球高端制造混合(QDII)C", "FTYPE": "QDII-混合偏股",
                        "BENCH": "中证高端装备制造指数*40%+标普Kensho*40%+中债*20%", "ENDNAV": "2576048525",
                        "FEGMRQ": "2026-09-30", "ESTABDATE": "2023-04-26", "SGZT": "限大额", "MAXSG": "1000",
                        "DWJZ": "1.6120", "FSRQ": "2026-12-07", "RZDF": "1.12",
                    }}
                raise FundDataFetchError(f"unknown {code}")

            if url == EASTMONEY_DETAIL_URL:
                if code in {"008401", "096001"}:
                    return {"Datas": {
                        "FCODE": code,
                        "SHORTNAME": "大成标普500等权重指数(QDII)C人民币" if code == "008401" else "大成标普500等权重指数(QDII)A人民币",
                        "FULLNAME": "大成标普500等权重指数证券投资基金",
                        "JJGS": "大成基金", "TGYH": "中国银行",
                        "MGREXP": "1.00%", "TRUSTEXP": "0.20%",
                        "SALESEXP": "0.30%" if code == "008401" else "0.00%",
                    }}
                if code == "009860":
                    return {"Datas": {
                        "FCODE": code, "FULLNAME": "易方达中证银行交易型开放式指数证券投资基金联接基金",
                        "JJGS": "易方达基金", "MGREXP": "0.15%", "TRUSTEXP": "0.05%", "SALESEXP": "0.30%",
                    }}
                if code == "004103":
                    return {"Datas": {
                        "FCODE": code, "FULLNAME": "中信保诚稳悦债券型证券投资基金",
                        "JJGS": "中信保诚基金", "MGREXP": "0.30%", "TRUSTEXP": "0.10%", "SALESEXP": "0.10%",
                    }}
                return {"Datas": {
                    "FCODE": code, "FULLNAME": "天弘全球高端制造混合型证券投资基金(QDII)",
                    "JJGS": "天弘基金", "MGREXP": "1.20%", "TRUSTEXP": "0.20%", "SALESEXP": "0.30%",
                }}

            if url == EASTMONEY_ASSET_URL:
                if code == "004103":
                    return {"Datas": [{"FSRQ": "2026-09-30", "GP": "--", "ZQ": "112.50", "HB": "0.10", "JZC": "89.79"}], "Expansion": "2026-09-30"}
                return {"Datas": [{"FSRQ": "2026-09-30", "GP": "91.20", "ZQ": "0.00", "HB": "5.30", "JJ": "3.50", "JZC": "12.00"}], "Expansion": "2026-09-30"}

            if url == EASTMONEY_POSITION_URL:
                if code == "009860":
                    return {"Datas": {"fundStocks": [], "fundboods": [], "ETFCODE": "516310", "ETFSHORTNAME": "银行ETF易方达"}, "Expansion": "2026-09-30"}
                if code == "516310":
                    return {"Datas": {"fundStocks": [
                        {"GPDM": "600036", "GPJC": "招商银行", "JZBL": "14.20", "NEWTEXCH": "1"},
                        {"GPDM": "601166", "GPJC": "兴业银行", "JZBL": "10.10", "NEWTEXCH": "1"},
                    ], "fundboods": []}, "Expansion": "2026-09-30"}
                if code == "004103":
                    return {"Datas": {"fundStocks": [], "fundboods": [
                        {"ZQDM": "2600002", "ZQMC": "26超长特别国债02", "ZJZBL": "42.16", "ISBROKEN": "--"},
                        {"ZQDM": "2600004", "ZQMC": "26超长特别国债04", "ZJZBL": "28.89", "ISBROKEN": "--"},
                    ]}, "Expansion": "2026-09-30"}
                if code == "016665":
                    return {"Datas": {"fundStocks": [
                        {"GPDM": "NVDA", "GPJC": "英伟达", "JZBL": "4.50", "NEWTEXCH": "105"},
                        {"GPDM": "MRVL", "GPJC": "迈威尔科技", "JZBL": "3.10", "NEWTEXCH": "105"},
                        {"GPDM": "005930", "GPJC": "三星电子", "JZBL": "2.10", "NEWTEXCH": "--"},
                        {"GPDM": "002384", "GPJC": "东山精密", "JZBL": "1.20", "NEWTEXCH": "0"},
                    ], "fundboods": []}, "Expansion": "2026-09-30"}
                return {"Datas": {"fundStocks": [
                    {"GPDM": "NVDA", "GPJC": "英伟达", "JZBL": "0.25", "NEWTEXCH": "105"},
                    {"GPDM": "MRNA", "GPJC": "Moderna Inc", "JZBL": "0.28", "NEWTEXCH": "105"},
                ], "fundboods": []}, "Expansion": "2026-09-30"}

            if url == EASTMONEY_MANAGER_URL:
                return {"Datas": [{"MGRNAME": "刘冬", "DAYS": "816", "FEMPDATE": "2024-09-14", "LEMPDATE": "--", "PENAVGROWTH": "51.52"}]}

            if url == EASTMONEY_HYPZ_URL:
                if code == "016665":
                    return {"Data": {"QuarterInfos": [
                        {"JZRQ": "2026-09-30", "HYPZInfo": [{"HYMC": "信息技术", "ZJZBL": "71.43"}, {"HYMC": "工业", "ZJZBL": "8.17"}]},
                        {"JZRQ": "2026-06-30", "HYPZInfo": [{"HYMC": "信息技术", "ZJZBL": "66.40"}, {"HYMC": "工业", "ZJZBL": "11.04"}]},
                    ]}}
                return {"Data": {"QuarterInfos": []}}

            raise FundDataFetchError(f"unexpected url {url}")

        def text_getter(url: str, params: Mapping[str, str]) -> str:
            if not fee_page_available and "jjfl_" in url:
                raise FundDataFetchError("fee page unavailable")
            if url == EASTMONEY_JJFL_URL_TEMPLATE.format(code="096001"):
                return SAMPLE_JJFL_A_HTML
            if url.endswith(".html"):
                return c_fee_html
            if url.startswith("https://fund.eastmoney.com/pingzhongdata/"):
                return nw_js
            raise FundDataFetchError(f"unexpected text url {url}")

        def searcher(keyword: str, limit: int = 8) -> list[FundSearchHit]:
            if "大成标普500" in keyword:
                return [
                    FundSearchHit("008401", "大成标普500等权重指数(QDII)C人民币"),
                    FundSearchHit("096001", "大成标普500等权重指数(QDII)A人民币"),
                    FundSearchHit("015545", "大成标普500等权重指数(QDII)C美元"),
                ]
            return []

        return FundDossierFetcher(
            json_getter=json_getter,
            text_getter=text_getter,
            fund_searcher=searcher,
            clock=lambda: datetime(2026, 12, 9, 15, 0, tzinfo=CHINA_TZ),
        )

    def test_etf_penetration_bond_clues_active_drift_and_qdii_sibling(self) -> None:
        fetcher = self._build_fake_fetcher()

        # 1. ETF feeder penetration
        etf_feeder = fetcher.fetch("009860")
        self.assertTrue(etf_feeder["holdings_disclosure"]["etf_penetration"]["penetrated"])
        self.assertEqual(etf_feeder["holdings_disclosure"]["etf_penetration"]["code"], "516310")
        self.assertEqual(etf_feeder["holdings_disclosure"]["top_stocks"][0]["name"], "招商银行")
        self.assertEqual(etf_feeder["basic"]["fund_category"], "index")
        self.assertAlmostEqual(etf_feeder["type_evaluation"]["index"]["tracking_error_pct"], 0.0965, places=4)

        # 2. QDII index with sibling A-class (ignoring USD sibling 015545)
        qdii_c = fetcher.fetch("008401")
        self.assertTrue(qdii_c["basic"]["is_qdii"])
        self.assertEqual(qdii_c["share_class_comparison"]["status"], "ok")
        self.assertEqual(qdii_c["share_class_comparison"]["sibling"]["code"], "096001")
        self.assertIn("USD/CNY", qdii_c["type_evaluation"]["qdii"]["fx_exposure"])

        # 3. Bond fund duration & credit clues + boundary statement
        bond = fetcher.fetch("004103")
        self.assertEqual(bond["basic"]["fund_category"], "bond")
        self.assertIn("偏长久期线索", bond["type_evaluation"]["bond"]["duration_clue"])
        self.assertIn("未披露精确组合久期", bond["type_evaluation"]["bond"]["duration_boundary_note"])
        self.assertIn("正回购杠杆", bond["type_evaluation"]["bond"]["credit_risk_clue"])

        # 4. Active QDII manager tenure & style stability
        active = fetcher.fetch("016665")
        self.assertEqual(active["basic"]["fund_category"], "active")
        self.assertEqual(active["type_evaluation"]["active"]["lead_manager_name"], "刘冬")
        self.assertEqual(active["type_evaluation"]["active"]["style_drift"]["status"], "stable")

        # 5. Overlap check: 096001 vs held [008401, 016665]
        qdii_a = fetcher.fetch("096001")
        overlap = compute_portfolio_overlap(
            target_dossier=qdii_a,
            holding_rows=[
                {"code": "008401", "name": "大成标普500等权重指数(QDII)C人民币", "is_cash_asset": False},
                {"code": "016665", "name": "天弘全球高端制造混合(QDII)C", "is_cash_asset": False},
            ],
            holding_dossiers={"008401": qdii_c, "016665": active},
        )
        self.assertEqual(overlap["overall_level"], "high")
        by_code = {m["code"]: m for m in overlap["matches"]}
        self.assertTrue(by_code["008401"]["same_index"])
        self.assertEqual(by_code["016665"]["shared_stock_count"], 1)
        self.assertEqual(by_code["016665"]["shared_stocks"][0]["code"], "NVDA")

        # 6. Peer comparison
        peer = build_peer_comparison(
            target_dossier=qdii_a,
            holding_codes={"008401"},
            available_dossiers={"008401": qdii_c, "096001": qdii_a},
        )
        self.assertEqual(len(peer["items"]), 2)
        self.assertTrue(any("30 bp" in note for note in peer["takeaways"]))

    def test_c_service_fee_stops_after_disclosed_period(self) -> None:
        capped = SAMPLE_JJFL_C_HTML.replace(
            "<td>销售服务费率</td><td>0.30%（每年）</td></tr></table>",
            "</tbody></table><table><tr><th>适用期限</th><th>销售服务费率</th></tr>"
            "<tr><td>小于等于365天</td><td>0.30%</td></tr><tr><td>大于365天</td><td>0.00%</td></tr></table>",
        )
        dossier = self._build_fake_fetcher(c_fee_html=capped).fetch("008401")
        comparison = dossier["share_class_comparison"]
        costs = {h["days"]: h["c_total_pct"] for h in comparison["horizons"]}
        self.assertEqual([costs[365], costs[730], costs[1095]], [1.5, 2.7, 3.9])
        self.assertEqual(comparison["breakeven_days_discount"], 730)
        self.assertIsNone(comparison["breakeven_days_original"])
        self.assertEqual(dossier["fees"].keys(), self._build_fake_fetcher().fetch("008401")["fees"].keys())

    def test_qdii_six_digit_ticker_does_not_identify_a_share_market(self) -> None:
        disclosure = self._build_fake_fetcher().fetch("016665")["holdings_disclosure"]
        weights = disclosure["region_allocation"]["top10_market_breakdown"]
        self.assertEqual({w["region"]: w["top10_weight_pct"] for w in weights}, {"美股": 7.6, "其他": 2.1, "A股": 1.2})

    def test_current_manager_tenure_includes_time_before_team_change(self) -> None:
        fetcher = FundDossierFetcher(json_getter=lambda url, params: {
            "Datas": [{"MGRNAME": "甲,乙", "FEMPDATE": "2024-06-18", "LEMPDATE": "--", "DAYS": "907"}],
            "Expansion": [
                {"MGRNAME": "甲", "FEMPDATE": "2023-03-17", "DAYS": "1366", "PENAVGROWTH": "105.98"},
                {"MGRNAME": "乙", "FEMPDATE": "2024-06-18", "DAYS": "907", "PENAVGROWTH": "46.37"},
            ],
        })
        managers, provenance, _ = fetcher._fetch_managers("018147", "2026-12-12T12:00:00+08:00")
        self.assertEqual(
            [(m["name"], m["start_date"], m["tenure_days"], m["tenure_return_pct"]) for m in managers],
            [("甲", "2023-03-17", 1366, 105.98), ("乙", "2024-06-18", 907, 46.37)],
        )
        self.assertEqual(provenance["data_date"], "2024-06-18")

    def test_shared_quote_does_not_make_different_active_benchmarks_overlap(self) -> None:
        target = {"code": "016665", "basic": {"benchmark_name": "纳斯达克100指数×70%＋恒生指数×10%＋中债×20%"}}
        holding = {"code": "016702", "basic": {"benchmark_name": "纳斯达克100指数*80%+中债*20%"}}
        overlap = compute_portfolio_overlap(
            target_dossier=target,
            holding_rows=[{"code": "016702"}],
            holding_dossiers={"016702": holding},
        )
        self.assertEqual(overlap["overall_level"], "none")
        self.assertEqual(overlap["matches"], [])

    def test_money_market_fund_can_be_compared_manually(self) -> None:
        money_fund = classify_fund_profile(
            code="000198", name="示例货币基金", ftype="货币型",
            benchmark_name="七天通知存款利率", index_code=None, index_name=None,
        )
        self.assertEqual(money_fund["direction_key"], "other")
        # Also exclude older cache entries that used the equity direction for other fund types.
        cash = {"code": "000198", "basic": {**money_fund, "direction_key": "cn_active_equity"}}
        equity = {"code": "000001", "basic": {"direction_key": "cn_active_equity", "fund_category": "active"}}
        args = dict(
            target_dossier=equity, holding_codes={"000198"},
            available_dossiers={"000001": equity, "000198": cash},
        )
        self.assertEqual([p["code"] for p in build_peer_comparison(**args)["items"]], ["000001"])
        manual = build_peer_comparison(**args, extra_codes=["000198"])
        self.assertEqual([p["code"] for p in manual["items"]], ["000001", "000198"])
        self.assertFalse(any("当前已持有同方向基金" in note for note in manual["takeaways"]))

    def test_style_drift_checks_the_middle_quarter(self) -> None:
        quarters = [
            {
                "report_period": period,
                "items": [{"name": sector, "weight_pct": weight}, {"name": "消费", "weight_pct": 15}],
            }
            for period, sector, weight in [
                ("2026-09-30", "科技", 75), ("2026-06-30", "地产", 80), ("2026-03-31", "科技", 75),
            ]
        ]
        drift = _active_style_drift_assessment(quarters)
        self.assertEqual(drift["status"], "shifted")
        self.assertIn("2026-06-30 地产", drift["details"])


class FundDossierStoreApiAndA7Tests(unittest.TestCase):
    def test_store_lazy_creation_path_guards_and_api_main_db_immutability(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            main_db = tmp_path / "main.db"
            sim_db = tmp_path / "sim.db"
            dossier_db = tmp_path / "fund_dossiers.db"

            storage = LocalStorage(main_db)
            storage.add_holding({"code": "008401", "name": "大成标普500等权重指数(QDII)C人民币", "amount": 5000.0})
            main_sha_before = _sha256(main_db)

            # Path collision guard
            with self.assertRaises(ValueError):
                resolve_dossier_db_path(main_db, explicit_path=main_db)
            with self.assertRaises(ValueError):
                resolve_dossier_db_path(main_db, explicit_path=sim_db, simulation_db_path=sim_db)

            # Lazy creation: initializing store and reading non-existent dossier does not create DB file
            store = FundDossierStore(main_db, dossier_db_path=dossier_db, simulation_db_path=sim_db)
            self.assertFalse(dossier_db.exists())
            self.assertIsNone(store.get("008401"))
            self.assertFalse(dossier_db.exists())

            fetcher = FundDossierFetcherAndOverlapTests()._build_fake_fetcher()
            service = FundDossierService(store, fetcher, clock=lambda: datetime(2026, 12, 9, 15, 0, tzinfo=CHINA_TZ))
            app = create_app(
                main_db,
                simulation_db_path=sim_db,
                dossier_service=service,
                fund_searcher=lambda q, limit=8: [FundSearchHit("096001", "大成标普500等权重指数(QDII)A人民币")],
            )
            client = TestClient(app, base_url="http://127.0.0.1:8765")

            # Sync holdings + catalog subset via POST (cross-origin blocked, same-origin allowed)
            r_forbidden = client.post(
                "/api/funds/dossiers/sync",
                json={"codes": ["008401"]},
                headers={"Origin": "https://evil.example"},
            )
            self.assertEqual(r_forbidden.status_code, 403)

            r_sync = client.post("/api/funds/dossiers/sync", json={"codes": ["008401"]})
            self.assertEqual(r_sync.status_code, 200)
            self.assertEqual(r_sync.json()["refreshed_count"], 1)
            self.assertTrue(dossier_db.exists())

            # Query unheld fund 096001 -> returns overlap with held 008401, no-store header, main DB untouched
            r_unheld = client.get("/api/funds/096001/dossier")
            self.assertEqual(r_unheld.status_code, 200)
            self.assertEqual(r_unheld.headers.get("cache-control"), "no-store")
            body = r_unheld.json()
            self.assertFalse(body["holding_status"]["is_held"])
            self.assertEqual(body["overlap"]["overall_level"], "high")
            self.assertEqual(body["overlap"]["matches"][0]["code"], "008401")

            # Compare endpoint
            r_cmp = client.get("/api/funds/compare?codes=008401,096001")
            self.assertEqual(r_cmp.status_code, 200)
            self.assertEqual(r_cmp.headers.get("cache-control"), "no-store")
            self.assertEqual(len(r_cmp.json()["comparison"]["items"]), 2)

            # The fee page failed but basic fund data still loaded.
            original_fees = store.get("008401")["fees"]
            service.fetcher = FundDossierFetcherAndOverlapTests()._build_fake_fetcher(fee_page_available=False)
            r_partial = client.post("/api/funds/008401/dossier/refresh")
            self.assertEqual(r_partial.status_code, 200)
            self.assertTrue(r_partial.json()["stale_fallback"])
            self.assertEqual(r_partial.json()["fees"], original_fees)
            self.assertEqual(store.get("008401")["fees"], original_fees)

            # Stale fallback when upstream fails on refresh
            def failing_json(url: str, params: Mapping[str, str]) -> Mapping[str, Any]:
                raise FundDataFetchError("upstream down")

            service.fetcher = FundDossierFetcher(json_getter=failing_json)
            r_ref = client.post("/api/funds/008401/dossier/refresh")
            self.assertEqual(r_ref.status_code, 200)
            self.assertTrue(r_ref.json()["stale_fallback"])

            # Main DB SHA-256 is 100% unchanged after all dossier queries/sync/refresh!
            self.assertEqual(_sha256(main_db), main_sha_before)

    def test_sync_cli_rejects_default_and_configured_portfolio_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            main_db = Path(tmp) / "main.db"
            for override in ("", str(Path(tmp) / "private.db")):
                with self.subTest(override=bool(override)), patch.dict("os.environ", {"FUND_ANALYSIS_PORTFOLIO_DB_PATH": override}):
                    portfolio_db = PortfolioAnalysisService(main_db).portfolio_db_path
                    for protected in (portfolio_db, portfolio_db.with_name(portfolio_db.name + "-wal")):
                        stderr = io.StringIO()
                        with redirect_stderr(stderr), patch.object(FundDossierFetcher, "fetch") as fetch:
                            result = cli_main([
                                "sync-dossiers", "--db-path", str(main_db), "--dossier-db", str(protected),
                                "--codes", "008401",
                            ])
                        self.assertEqual(result, 2)
                        self.assertIn("组合分析私有库", stderr.getvalue())
                        fetch.assert_not_called()
                        self.assertFalse(protected.exists())

    def test_a7_public_catalog_uses_real_data_dates_not_report_generation_time(self) -> None:
        as_of_iso = "2026-12-09T15:30:00Z"
        # 1. Without cached dossiers, obtained_at must NOT blindly copy report generation time as_of_iso
        bundle_no_cache = build_public_evidence_bundle(
            catalog=DEFAULT_PUBLIC_CATALOG,
            market_quotes_payload={"items": []},
            market_snapshots_by_code={},
            metadata_by_code={},
            as_of_iso=as_of_iso,
        )
        for ev in bundle_no_cache["evidence"].values():
            if ev["kind"] in {"public_filing", "public_rule"}:
                self.assertNotEqual(ev["obtained_at"], as_of_iso)
                self.assertIn("资料日期", ev["details"])

        # 2. A pre-fix cache entry must keep the filing date and distinguish when fees were fetched.
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            main_db = tmp_path / "main.db"
            LocalStorage(main_db)
            store = FundDossierStore(main_db)
            fetcher = FundDossierFetcherAndOverlapTests()._build_fake_fetcher()
            dossier = fetcher.fetch("008401")
            fee_provenance = dossier["fees"]["provenance"]
            self.assertIsNone(fee_provenance["data_date"])
            fee_provenance["data_date"] = fee_provenance["fetched_at"][:10]
            store.save(dossier)
            cached = store.get("008401")
            self.assertIsNone(cached["fees"]["provenance"]["data_date"])
            self.assertIsNone(cached["share_class_comparison"]["breakeven_days_discount"])
            self.assertEqual(cached["share_class_comparison"]["horizons"], dossier["share_class_comparison"]["horizons"])

            pa_service = PortfolioAnalysisService(
                main_db,
                clock=lambda: datetime(2026, 12, 9, 15, 30, tzinfo=timezone.utc),
            )
            dossiers = pa_service._read_public_catalog_dossiers()
            self.assertIn("008401", dossiers)
            bundle = build_public_evidence_bundle(
                catalog=DEFAULT_PUBLIC_CATALOG,
                market_quotes_payload={"items": []},
                market_snapshots_by_code={},
                metadata_by_code={},
                as_of_iso=as_of_iso,
                dossiers_by_code=dossiers,
            )
            cand_008401 = next(c for c in bundle["candidates"] if c["code"] == "008401")
            filing_ev = bundle["evidence"][cand_008401["filing_evidence_id"]]
            rule_ev = bundle["evidence"][cand_008401["rule_evidence_id"]]
            self.assertEqual(filing_ev["details"]["资料日期"], "2026-09-30")
            self.assertEqual(filing_ev["status"], "recorded")
            self.assertEqual(rule_ev["details"]["资料日期"], "未知")
            self.assertEqual(rule_ev["obtained_at"], fee_provenance["fetched_at"])
            self.assertEqual(rule_ev["status"], "needs_channel_check")
            self.assertIn("管理费 1.0%", rule_ev["details"]["运作费口径"])


if __name__ == "__main__":
    unittest.main()
