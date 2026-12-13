from __future__ import annotations

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from fund_analysis.market_linkage import (
    FUND_MARKET_LINKAGE_REGISTRY,
    build_portfolio_market_linkage,
    build_row_market_linkage,
)
from fund_analysis.market_quotes import build_market_quotes_payload


SAMPLE_19_HOLDINGS = [
    ("016702", "银华海外数字经济量化选股混合发起式(QDII)C", 12616.45, "2026-11-30"),
    ("021842", "国富全球科技互联混合(QDII)人民币C", 11357.04, "2026-11-27"),
    ("018036", "长城全球新能源车股票发起式(QDII)C", 11120.63, "2026-11-27"),
    ("004103", "中信保诚稳悦债券C", 9992.07, "2026-11-30"),
    ("021011", "上银中债5-10年国开行债券指数C", 8001.17, "2026-11-30"),
    ("014674", "富国中证港股通互联网ETF发起式联接C", 7603.24, "2026-11-30"),
    ("008254", "华宝致远混合(QDII)C", 7480.65, "2026-11-30"),
    ("021277", "广发全球精选股票(QDII)人民币C", 5962.45, "2026-11-27"),
    ("007195", "长城短债C", 5877.65, "2026-11-30"),
    ("025422", "浦银数字经济混合C", 5000.00, "2026-11-30"),
    ("012922", "易方达全球成长精选混合(QDII)人民币C", 4673.00, "2026-11-27"),
    ("014002", "浦银全球智能科技(QDII)C", 4373.27, "2026-11-27"),
    ("008702", "华夏黄金ETF联接C", 4000.00, "2026-11-30"),
    ("027138", "广发红利低波指数C", 3703.13, "2026-11-30"),
    ("009860", "易方达中证银行ETF联接(LOF)C", 2927.40, "2026-11-30"),
    ("017731", "嘉实全球产业升级股票发起式(QDII)C", 2451.30, "2026-11-30"),
    ("018147", "建信新兴市场混合(QDII)C", 2274.65, "2026-11-27"),
    ("016665", "天弘全球高端制造混合(QDII)C", 1896.88, "2026-11-27"),
    ("008401", "大成标普500等权重指数(QDII)C人民币", 1252.02, "2026-11-27"),
]


def _sample_quotes_payload(now: datetime | None = None) -> dict:
    current = now or datetime(2026, 12, 1, 18, 20, tzinfo=ZoneInfo("Asia/Shanghai"))
    snapshots = [
        {"symbol": "CSI_ALL_SHARE", "last_price": 5039.57, "previous_close": 5091.30, "change_value": -51.73, "change_pct": -1.02, "trade_date": "2026-12-01", "quoted_at": "2026-12-01T16:11:54+08:00", "source": "eastmoney_market_quote"},
        {"symbol": "AU9999", "last_price": 779.99, "previous_close": 784.93, "change_value": -4.94, "change_pct": -0.63, "trade_date": "2026-12-01", "quoted_at": "2026-12-01T15:45:00+08:00", "source": "eastmoney_market_quote"},
        {"symbol": "NDX", "last_price": 27065.43, "previous_close": 26726.39, "change_value": 339.04, "change_pct": 1.27, "trade_date": "2026-11-30", "quoted_at": "2026-11-30T16:00:00-05:00", "source": "eastmoney_market_quote"},
        {"symbol": "CSI_HKC_INTERNET", "last_price": 584.33, "previous_close": 597.05, "change_value": -12.72, "change_pct": -2.13, "trade_date": "2026-12-01", "quoted_at": "2026-12-01T16:29:55+08:00", "source": "eastmoney_market_quote"},
        {"symbol": "HSI", "last_price": 22800.89, "previous_close": 22902.43, "change_value": -101.54, "change_pct": -0.44, "trade_date": "2026-12-01", "quoted_at": "2026-12-01T16:08:40+08:00", "source": "eastmoney_market_quote"},
        {"symbol": "CSI_DIGITAL_ECON", "last_price": 1406.61, "previous_close": 1443.78, "change_value": -37.17, "change_pct": -2.57, "trade_date": "2026-12-01", "quoted_at": "2026-12-01T16:29:55+08:00", "source": "eastmoney_market_quote"},
        {"symbol": "CSI_DIV_LOW_VOL", "last_price": 11363.73, "previous_close": 11342.47, "change_value": 21.26, "change_pct": 0.19, "trade_date": "2026-12-01", "quoted_at": "2026-12-01T16:29:55+08:00", "source": "eastmoney_market_quote"},
        {"symbol": "CSI_BANKS", "last_price": 8063.08, "previous_close": 8026.84, "change_value": 36.24, "change_pct": 0.45, "trade_date": "2026-12-01", "quoted_at": "2026-12-01T16:11:21+08:00", "source": "eastmoney_market_quote"},
        {"symbol": "USDCNY_PARITY", "last_price": 6.7069, "previous_close": 6.7080, "change_value": -0.0011, "change_pct": -0.02, "trade_date": "2026-12-01", "quoted_at": "2026-12-01T09:15:10+08:00", "source": "eastmoney_market_quote"},
        {"symbol": "USDCNH", "last_price": 6.6631, "previous_close": 6.6523, "change_value": 0.0108, "change_pct": 0.16, "trade_date": "2026-12-01", "quoted_at": "2026-12-01T18:18:00+08:00", "source": "eastmoney_market_quote"},
        {"symbol": "HKDCNY_PARITY", "last_price": 0.8560, "previous_close": 0.8566, "change_value": -0.0006, "change_pct": -0.07, "trade_date": "2026-12-01", "quoted_at": "2026-12-01T09:15:10+08:00", "source": "eastmoney_market_quote"},
        {"symbol": "HKDCNH", "last_price": 0.8502, "previous_close": 0.8495, "change_value": 0.0007, "change_pct": 0.08, "trade_date": "2026-12-01", "quoted_at": "2026-12-01T18:18:00+08:00", "source": "eastmoney_market_quote"},
        {"symbol": "CSI_AGG_BOND", "last_price": 250.96, "previous_close": 250.75, "change_value": 0.21, "change_pct": 0.09, "trade_date": "2026-11-30", "quoted_at": "2026-11-30", "source": "csindex_eod_quote"},
    ]
    return build_market_quotes_payload(snapshots, [], now=current)


class MarketLinkageTest(unittest.TestCase):
    def test_first_batch_registry_covers_8_linked_and_11_non_realtime(self) -> None:
        linked = [code for code, spec in FUND_MARKET_LINKAGE_REGISTRY.items() if spec.status == "linked"]
        self.assertEqual(
            set(linked),
            {"016702", "014674", "008254", "025422", "008702", "027138", "009860", "016665"},
        )
        # Only same-currency passive single-index funds are eligible for exact excess return
        eligible = [code for code, spec in FUND_MARKET_LINKAGE_REGISTRY.items() if spec.excess_return_eligible]
        self.assertEqual(set(eligible), {"008702", "027138", "009860"})

    def test_008401_keeps_index_unknown_but_retains_usd_fx_reference(self) -> None:
        quotes = _sample_quotes_payload()
        qmap = {item["symbol"]: item for item in quotes["items"]}
        linkage = build_row_market_linkage(
            {"code": "008401", "name": "大成标普500等权重指数(QDII)C人民币", "nav_date": "2026-11-27", "is_cash_asset": False},
            qmap,
        )
        self.assertIsNotNone(linkage)
        assert linkage is not None
        self.assertEqual(linkage["status"], "unknown")
        self.assertEqual(linkage["components"], [])
        self.assertEqual(len(linkage["fx_references"]), 1)
        self.assertEqual(linkage["fx_references"][0]["pair"], "USD/CNY")
        self.assertIn("USDCNY_PARITY", linkage["filter_symbols"])
        self.assertIn("不以市值加权标普 500 代理", linkage["unknown_reason"])

    def test_004103_is_eod_only_and_excluded_from_intraday_strip(self) -> None:
        quotes = _sample_quotes_payload()
        qmap = {item["symbol"]: item for item in quotes["items"]}
        linkage = build_row_market_linkage(
            {"code": "004103", "name": "中信保诚稳悦债券C", "nav_date": "2026-11-30", "is_cash_asset": False},
            qmap,
        )
        assert linkage is not None
        self.assertEqual(linkage["status"], "eod_only")
        self.assertEqual(linkage["filter_symbols"], [])
        self.assertEqual(len(linkage["components"]), 1)
        comp = linkage["components"][0]
        self.assertEqual(comp["symbol"], "CSI_AGG_BOND")
        self.assertEqual(comp["quote_cadence"], "eod")
        self.assertFalse(comp["in_intraday_strip"])
        self.assertEqual(comp["date_alignment"]["relation"], "aligned")

    def test_gold_night_session_marks_next_day_alignment(self) -> None:
        night = datetime(2026, 12, 1, 21, 5, tzinfo=ZoneInfo("Asia/Shanghai"))
        quotes = build_market_quotes_payload(
            [
                {
                    "symbol": "AU9999",
                    "last_price": 782.0,
                    "previous_close": 779.99,
                    "change_value": 2.01,
                    "change_pct": 0.26,
                    "trade_date": "2026-12-02",
                    "quoted_at": "2026-12-01T21:00:00+08:00",
                    "source": "eastmoney_market_quote",
                }
            ],
            [],
            now=night,
        )
        qmap = {item["symbol"]: item for item in quotes["items"]}
        linkage = build_row_market_linkage(
            {"code": "008702", "name": "华夏黄金ETF联接C", "nav_date": "2026-12-01", "is_cash_asset": False},
            qmap,
        )
        assert linkage is not None
        align = linkage["components"][0]["date_alignment"]
        self.assertEqual(align["relation"], "night_session_next_day")
        self.assertIn("12-02", align["label"])

    def test_failed_old_quote_reaches_fund_and_strip_with_timestamp(self):
        gold = {"symbol": "AU9999", "last_price": 796.0, "change_pct": 0.76,
                "quoted_at": "2026-12-09T15:30:00+08:00", "trade_date": "2026-12-09"}
        quotes = build_market_quotes_payload(
            [gold], [{"job_type": "market_quote", "evidence": {"failures": {"AU9999": "timeout"}}}],
            now=datetime.fromisoformat("2026-12-13T12:00:00+08:00"),
        )
        row = {"code": "008702", "amount": 100, "is_cash_asset": False}
        linkage = build_row_market_linkage(row, {item["symbol"]: item for item in quotes["items"]})
        portfolio = build_portfolio_market_linkage([row], quotes)
        strip = next(q for q in portfolio["strip_items"] if q["symbol"] == "AU9999")
        for item in (linkage["components"][0], strip):
            self.assertEqual((item["status"], item["snapshot_status"]), ("failed", "stale"))
            self.assertEqual({key: item[key] for key in gold}, gold)

    def test_portfolio_linkage_aggregates_19_holdings_coverage_strip_and_fx(self) -> None:
        quotes = _sample_quotes_payload()
        qmap = {item["symbol"]: item for item in quotes["items"]}
        rows = []
        for code, name, amount, nav_date in SAMPLE_19_HOLDINGS:
            row = {
                "code": code,
                "name": name,
                "amount": amount,
                "nav_date": nav_date,
                "is_cash_asset": False,
            }
            rows.append(row)

        summary = build_portfolio_market_linkage(rows, quotes)
        self.assertEqual(summary["schema_version"], "market_linkage.v1")
        cov = summary["coverage"]
        self.assertEqual(cov["total_count"], 19)
        self.assertEqual(cov["total_amount"], 112563.0)
        self.assertEqual(cov["linked_count"], 8)
        self.assertEqual(cov["linked_amount"], 45227.75)
        self.assertEqual(cov["eod_only_count"], 1)
        self.assertEqual(cov["unknown_count"], 10)
        self.assertEqual(cov["unlinked_realtime_count"], 11)
        self.assertEqual(cov["unlinked_realtime_amount"], 67335.25)

        # Mobile strip defaults to 5 verified items; CSI_ALL_SHARE is background (not filterable)
        strip_by_sym = {item["symbol"]: item for item in summary["strip_items"]}
        self.assertEqual(
            [item["symbol"] for item in summary["strip_items"]],
            ["NDX", "CSI_HKC_INTERNET", "AU9999", "CSI_ALL_SHARE", "USDCNY_PARITY"],
        )
        self.assertEqual(set(strip_by_sym["NDX"]["linked_codes"]), {"016702", "008254", "016665"})
        self.assertTrue(strip_by_sym["NDX"]["filterable"])
        self.assertEqual(strip_by_sym["CSI_ALL_SHARE"]["linked_count"], 0)
        self.assertFalse(strip_by_sym["CSI_ALL_SHARE"]["filterable"])
        self.assertEqual(
            set(strip_by_sym["USDCNY_PARITY"]["linked_codes"]),
            {"016702", "008254", "016665", "008401"},
        )

        # Index groups sorted by amount descending, NDX first
        self.assertEqual(summary["index_groups"][0]["symbol"], "NDX")
        self.assertEqual(summary["index_groups"][0]["amount"], 21993.98)

        # Unverified future fund code defaults cleanly to unknown
        unlisted = build_row_market_linkage(
            {"code": "999999", "name": "未知新基金", "nav_date": "2026-12-01", "is_cash_asset": False},
            qmap,
        )
        assert unlisted is not None
        self.assertEqual(unlisted["status"], "unknown")
        self.assertEqual(unlisted["filter_symbols"], [])

    def test_spx_and_bond_yields_do_not_proxy_008401_or_021011(self) -> None:
        quotes = _sample_quotes_payload()
        symbols = [item["symbol"] for item in quotes["items"]]
        self.assertEqual(len(symbols), 17)
        for required in ("SPX", "CSI300", "CN10Y_YIELD", "CN10Y_CDB_YIELD"):
            self.assertIn(required, symbols)
        qmap = {item["symbol"]: item for item in quotes["items"]}
        for code in ("008401", "021011"):
            linkage = build_row_market_linkage(
                {"code": code, "name": code, "nav_date": "2026-12-01", "is_cash_asset": False},
                qmap,
            )
            assert linkage is not None
            self.assertEqual(linkage["status"], "unknown")
            self.assertEqual(linkage["components"], [])


if __name__ == "__main__":
    unittest.main()
