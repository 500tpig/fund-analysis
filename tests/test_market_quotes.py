from __future__ import annotations

import unittest
from unittest import mock
from datetime import datetime, time, timezone
from io import BytesIO
from zoneinfo import ZoneInfo

from fund_analysis.trading_calendar import (
    CALENDAR_HK_STOCK,
    CALENDAR_US_STOCK,
    UNVERIFIED_EARLY_CLOSES,
)

from fund_analysis.market_quotes import (
    CFETS_YIELD_CURVE_URL,
    CORE_MARKET_QUOTE_ORDER,
    EASTMONEY_MARKET_QUOTE_URL,
    MARKET_QUOTE_ORDER,
    SINGLE_SOURCE_SYMBOLS,
    EastmoneyMarketQuoteProvider,
    MarketQuoteFetchError,
    build_market_quotes_payload,
    market_session,
    parse_backup_quote,
    parse_cfets_parity_quote,
    parse_cfets_yield_curve_quote,
    parse_csindex_eod_quote,
)


VERIFIED_EASTMONEY_PAYLOADS = {
    "1.000985": {
        "rc": 0,
        "data": {"diff": [{
            "f2": 586718,
            "f12": "000985",
            "f14": "中证全指",
            "f1": 2,
            "f18": 586085,
            "f124": 1788423114,
            "f4": 633,
            "f3": 11, "f13": 1,
        }]},
    },
    "118.AU9999": {
        "rc": 0,
        "data": {"diff": [{
            "f2": 97230,
            "f12": "AU9999",
            "f14": "黄金9999",
            "f1": 2,
            "f18": 95750,
            "f124": 1788451404,
            "f4": 1480,
            "f3": 155, "f13": 118,
        }]},
    },
    "100.NDX100": {
        "rc": 0,
        "data": {"diff": [{
            "f2": 2910381,
            "f12": "NDX100",
            "f14": "纳斯达克100",
            "f1": 2,
            "f18": 2982252,
            "f124": 1792687104,
            "f4": -71871,
            "f3": -241, "f13": 100,
        }]},
    },
}


def _payload_for_params(_url: str, params: dict[str, str]) -> dict[str, object]:
    return VERIFIED_EASTMONEY_PAYLOADS[params["secids"]]


VERIFIED_SINA_GOLD_QUOTE = (
    'var hq_str_SGE_AU9999="AU9999,沪  金99,Au99.99,869.00,867.94,860.31,'
    '862.50,873.00,860.20,860.70,867.50,868.50,110.00,50.00,643198.00,'
    '558261248000.00,2026-10-28 15:30:09,0.96%";'
)


class GoldBackupQuoteTest(unittest.TestCase):
    def test_uses_previous_close_instead_of_previous_average(self):
        quote = parse_backup_quote("AU9999", VERIFIED_SINA_GOLD_QUOTE)
        self.assertEqual((quote.last_price, quote.previous_close), (869.00, 860.70))
        self.assertEqual((quote.change_value, quote.change_pct), (8.30, 0.96))
        self.assertEqual(quote.quoted_at, "2026-10-28T15:30:09+08:00")
        self.assertEqual(quote.trade_date, "2026-10-28")
        self.assertEqual(quote.source, "sina_market_quote")
        self.assertEqual(quote.payload["fields"][5], "860.31")

    def test_rejects_invalid_close_and_inconsistent_percentage(self):
        for old, new in (
            ("860.70", "0"), ("860.70", "-1"), ("860.70", ""),
            ("860.70", "nan"), ("860.70", "860.31"),
            ("0.96%", "1.01%"), ("0.96%", "-0.96%"),
            ("Au99.99", "Au99.95"),
        ):
            with self.subTest(old=old, new=new), self.assertRaises(MarketQuoteFetchError):
                parse_backup_quote("AU9999", VERIFIED_SINA_GOLD_QUOTE.replace(old, new))

    def test_primary_failure_uses_gold_backup_and_preserves_failure_evidence(self):
        def get_json(url, params):
            if params["secids"] == "118.AU9999":
                raise MarketQuoteFetchError("HTTP Error 502: Bad Gateway")
            return _payload_for_params(url, params)

        provider = EastmoneyMarketQuoteProvider(
            json_getter=get_json,
            symbols=CORE_MARKET_QUOTE_ORDER,
        )
        for raw, succeeds in (
            (VERIFIED_SINA_GOLD_QUOTE, True),
            (VERIFIED_SINA_GOLD_QUOTE.replace("0.96%", "1.01%"), False),
        ):
            with self.subTest(succeeds=succeeds), mock.patch(
                "fund_analysis.market_quotes.urlopen", return_value=BytesIO(raw.encode("gb18030"))
            ):
                batch = provider.fetch_all()
            self.assertEqual(set(batch.quotes) - {"AU9999"}, {"CSI_ALL_SHARE", "NDX"})
            if succeeds:
                self.assertFalse(batch.failures)
                quote = batch.quotes["AU9999"]
                self.assertEqual((quote.source, quote.previous_close), ("sina_market_quote", 860.70))
                self.assertEqual(quote.warnings, [{
                    "code": "primary_source_failed", "message": "HTTP Error 502: Bad Gateway",
                }])
            else:
                self.assertNotIn("AU9999", batch.quotes)
                self.assertIn("502", batch.failures["AU9999"])
                self.assertIn("inconsistent quote prices and change", batch.failures["AU9999"])


class MarketQuoteProviderTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(EastmoneyMarketQuoteProvider, "_fetch_backup", side_effect=MarketQuoteFetchError("backup down"))
        self.backup = patcher.start()
        self.addCleanup(patcher.stop)

    def test_backup_gold_and_index_preserve_source_time_and_reject_wrong_instrument(self):
        gold = 'var hq_str_SGE_AU9999="AU9999,沪 金99,Au99.99,868.60,874.16,880.30,874.50,883.98,868.60,880.30,868.60,877.90,39.00,1.00,55654.00,48650100000.00,2026-10-23 00:48:19,-1.33%";'
        fields = ["0"] * 33
        for i, value in {2: ".NDX", 3: "28974.21", 4: "29822.52", 30: "2026-10-22 12:51:39", 31: "-848.31", 32: "-2.84"}.items():
            fields[i] = value
        ndx = 'v_usNDX="' + "~".join(fields) + '";'
        g = parse_backup_quote("AU9999", gold)
        n = parse_backup_quote("NDX", ndx)
        self.assertEqual((g.last_price, g.previous_close, g.source), (868.60, 880.30, "sina_market_quote"))
        self.assertEqual(n.quoted_at, "2026-10-22T12:51:39-04:00")
        self.assertEqual(n.source, "tencent_market_quote")
        for raw in (ndx.replace(".NDX", "OTHER"), ndx.replace("28974.21", "0"), 'v_usNDX="";'):
            with self.assertRaises(MarketQuoteFetchError):
                parse_backup_quote("NDX", raw)
        fields[2], fields[3], fields[4] = "000985", "5154.03", "5283.50"
        fields[30], fields[31], fields[32] = "20261022161450", "-129.47", "-2.45"
        csi = parse_backup_quote("CSI_ALL_SHARE", 'v_sh000985="' + "~".join(fields) + '";')
        self.assertEqual(csi.quoted_at, "2026-10-22T16:14:50+08:00")
        with self.assertRaises(MarketQuoteFetchError):
            parse_backup_quote("AU9999", gold.replace("-1.33%", "1.33%"))
        self.backup.side_effect = None
        self.backup.return_value = n
        provider = EastmoneyMarketQuoteProvider(
            json_getter=lambda *_: (_ for _ in ()).throw(MarketQuoteFetchError("502")),
            symbols=CORE_MARKET_QUOTE_ORDER,
        )
        batch = provider.fetch_all()
        self.assertFalse(batch.failures)
        self.assertEqual(batch.quotes["NDX"].warnings[0]["message"], "502")

    def test_parses_verified_eastmoney_fields_for_all_symbols(self) -> None:
        calls: list[tuple[str, dict[str, str]]] = []

        def get_json(url: str, params: dict[str, str]):
            calls.append((url, dict(params)))
            return _payload_for_params(url, params)

        provider = EastmoneyMarketQuoteProvider(
            json_getter=get_json,
            symbols=CORE_MARKET_QUOTE_ORDER,
        )
        csi = provider.fetch("CSI_ALL_SHARE")
        gold = provider.fetch("AU9999")
        ndx = provider.fetch("NDX")

        self.assertEqual([item[0] for item in calls], [EASTMONEY_MARKET_QUOTE_URL] * 3)
        self.assertEqual([item[1]["secids"] for item in calls], ["1.000985", "118.AU9999", "100.NDX100"])

        self.assertEqual(csi.name, "中证全指")
        self.assertEqual(csi.last_price, 5867.18)
        self.assertEqual(csi.previous_close, 5860.85)
        self.assertEqual(csi.change_value, 6.33)
        self.assertEqual(csi.change_pct, 0.11)
        self.assertEqual(csi.trade_date, "2026-09-03")
        self.assertEqual(csi.quoted_at, "2026-09-03T16:11:54+08:00")

        self.assertEqual(gold.name, "黄金 9999")
        self.assertEqual(gold.last_price, 972.3)
        self.assertEqual(gold.previous_close, 957.5)
        self.assertEqual(gold.change_value, 14.8)
        self.assertEqual(gold.change_pct, 1.55)
        self.assertEqual(gold.trade_date, "2026-09-04")
        self.assertEqual(gold.quoted_at, "2026-09-04T00:03:24+08:00")

        self.assertEqual(ndx.name, "纳斯达克 100")
        self.assertEqual(ndx.last_price, 29103.81)
        self.assertEqual(ndx.previous_close, 29822.52)
        self.assertEqual(ndx.change_value, -718.71)
        self.assertEqual(ndx.change_pct, -2.41)
        self.assertEqual(ndx.trade_date, "2026-10-22")
        self.assertEqual(ndx.quoted_at, "2026-10-22T12:38:24-04:00")

    def test_gold_night_session_uses_next_trading_day_for_both_sources(self) -> None:
        from fund_analysis.market_quotes import _quote_trade_day

        for timestamp, trade_day in (
            ("2026-09-03T20:00:05+08:00", "2026-09-04"),
            ("2026-09-04T20:00:05+08:00", "2026-09-07"),
            ("2026-09-05T00:10:00+08:00", "2026-09-07"),
            # 夜盘 02:30 收盘瞬间的撮合推送延迟仍归属下一交易日，不落成周六非交易日。
            ("2026-09-05T02:30:05+08:00", "2026-09-07"),
            # 节假日前夕（2026-09-30 晚无夜盘）不乱推进到下一交易日。
            ("2026-09-30T20:05:00+08:00", "2026-09-30"),
        ):
            with self.subTest(timestamp=timestamp):
                data = dict(VERIFIED_EASTMONEY_PAYLOADS["118.AU9999"]["data"]["diff"][0])
                data["f124"] = int(datetime.fromisoformat(timestamp).timestamp())
                quote = EastmoneyMarketQuoteProvider(
                    json_getter=lambda _url, _params: {"data": {"diff": [data]}},
                ).fetch("AU9999")
                backup = parse_backup_quote(
                    "AU9999", VERIFIED_SINA_GOLD_QUOTE.replace(
                        "2026-10-28 15:30:09", timestamp[:19].replace("T", " "),
                    ),
                )
                self.assertEqual((quote.quoted_at, quote.trade_date), (timestamp, trade_day))
                self.assertEqual((backup.quoted_at, backup.trade_date), (timestamp, trade_day))
        # 跨年日历边界（2026-12-31 晚下一交易日在 2027 日历未覆盖时）安全退回自然日不崩溃。
        self.assertEqual(
            _quote_trade_day("AU9999", datetime.fromisoformat("2026-12-31T20:05:00+08:00")).isoformat(),
            "2026-12-31",
        )

    def test_rejects_wrong_upstream_symbol(self) -> None:
        provider = EastmoneyMarketQuoteProvider(
            json_getter=lambda _url, _params: {
                "data": {"diff": [{
                    "f13": 100,
                    "f2": 1,
                    "f12": "NDX",
                    "f1": 2,
                    "f18": 1,
                    "f124": 1788451404,
                    "f4": 0,
                    "f3": 0,
                }]}
            }
        )
        with self.assertRaisesRegex(MarketQuoteFetchError, "unexpected upstream symbol"):
            provider.fetch("NDX")

    def test_rejects_empty_numeric_fields_and_zero_timestamp(self) -> None:
        def missing_price(_url: str, _params: dict[str, str]):
            payload = {"data": {"diff": [dict(VERIFIED_EASTMONEY_PAYLOADS["1.000985"]["data"]["diff"][0])]}}
            payload["data"]["diff"][0]["f2"] = "-"
            return payload

        def zero_timestamp(_url: str, _params: dict[str, str]):
            payload = {"data": {"diff": [dict(VERIFIED_EASTMONEY_PAYLOADS["1.000985"]["data"]["diff"][0])]}}
            payload["data"]["diff"][0]["f124"] = 0
            return payload

        with self.assertRaisesRegex(MarketQuoteFetchError, "invalid numeric quote field f2"):
            EastmoneyMarketQuoteProvider(json_getter=missing_price).fetch("CSI_ALL_SHARE")
        with self.assertRaisesRegex(MarketQuoteFetchError, "invalid quote timestamp"):
            EastmoneyMarketQuoteProvider(json_getter=zero_timestamp).fetch("CSI_ALL_SHARE")

    def test_fetch_all_keeps_successes_when_one_symbol_fails(self) -> None:
        def get_json(url: str, params: dict[str, str]):
            if params["secids"] == "100.NDX100":
                raise MarketQuoteFetchError("NDX timeout")
            return _payload_for_params(url, params)

        batch = EastmoneyMarketQuoteProvider(
            json_getter=get_json,
            symbols=CORE_MARKET_QUOTE_ORDER,
        ).fetch_all()
        self.assertEqual(set(batch.quotes), {"CSI_ALL_SHARE", "AU9999"})
        self.assertEqual(batch.failures, {"NDX": "NDX timeout; backup: backup down"})

    def test_fetch_all_records_each_failure_when_all_fail(self) -> None:
        def get_json(_url: str, _params: dict[str, str]):
            raise MarketQuoteFetchError("upstream down")

        batch = EastmoneyMarketQuoteProvider(json_getter=get_json).fetch_all()
        self.assertEqual(batch.quotes, {})
        self.assertEqual(set(batch.failures), set(MARKET_QUOTE_ORDER))
        for single_sym in SINGLE_SOURCE_SYMBOLS:
            self.assertEqual(batch.failures[single_sym], "upstream down")
        self.assertTrue(
            all(
                error == "upstream down; backup: backup down"
                for symbol, error in batch.failures.items()
                if symbol not in SINGLE_SOURCE_SYMBOLS
            )
        )


class MarketQuotePayloadTest(unittest.TestCase):
    def test_failed_refresh_keeps_last_successful_snapshot(self) -> None:
        now = datetime(2026, 9, 4, 0, 5, tzinfo=ZoneInfo("Asia/Shanghai"))
        snapshots = [
            {
                "symbol": "AU9999",
                "last_price": 972.3,
                "previous_close": 957.5,
                "change_value": 14.8,
                "change_pct": 1.55,
                "trade_date": "2026-09-04",
                "quoted_at": "2026-09-04T00:03:24+08:00",
                "source": "eastmoney_market_quote",
                "source_url": "https://example.test",
                "fetched_at": "2026-09-04T00:03:25+08:00",
            }
        ]
        runs = [
            {
                "job_type": "market_quote",
                "completed_at": "2026-09-04T00:04:00+08:00",
                "evidence_json": '{"failures":{"AU9999":"upstream timeout"}}',
            }
        ]

        payload = build_market_quotes_payload(snapshots, runs, now=now)
        gold = next(item for item in payload["items"] if item["symbol"] == "AU9999")

        self.assertEqual(gold["status"], "failed")
        self.assertEqual(gold["snapshot_status"], "fresh")
        self.assertEqual(gold["last_price"], 972.3)
        self.assertEqual(gold["warning"], "upstream timeout")
        self.assertFalse(payload["refresh_eligible"])

    @mock.patch("fund_analysis.market_quotes.MARKET_QUOTE_ORDER", ("AU9999",))
    def test_failed_request_only_backfills_stale_or_missing_snapshot_after_cooldown(self):
        now = datetime.fromisoformat("2026-12-13T12:00:00+08:00")
        gold = {"symbol": "AU9999", "trade_date": "2026-12-14", "last_price": 796.0,
                "change_pct": 0.76, "quoted_at": "2026-12-11T23:42:00+08:00"}
        run = {"job_type": "market_quote", "evidence": {"failures": {"AU9999": "timeout"}}}
        for snapshot, expected in ((gold, "fresh"), ({**gold, "trade_date": "2026-12-09"}, "stale"),
                                   (None, "missing")):
            for recent in (True, False):
                with self.subTest(snapshot=expected, recent=recent):
                    run["completed_at"] = "2026-12-13T11:59:00+08:00" if recent else "2026-12-13T11:50:00+08:00"
                    data = build_market_quotes_payload([snapshot] if snapshot else [], [run], now=now)
                    item = data["items"][0]
                    self.assertEqual((item["status"], item["snapshot_status"]), ("failed", expected))
                    self.assertEqual(item["warning"], "timeout")
                    self.assertEqual(data["refresh_eligible"], not recent and expected != "fresh")
                    for field in ("last_price", "change_pct", "quoted_at"):
                        self.assertEqual(item[field], snapshot[field] if snapshot else None)

    def test_missing_quotes_are_refresh_eligible_until_a_recent_attempt(self) -> None:
        now = datetime(2026, 9, 4, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
        empty = build_market_quotes_payload([], [], now=now)
        self.assertTrue(empty["refresh_eligible"])
        self.assertEqual([item["status"] for item in empty["items"]], ["missing"] * len(MARKET_QUOTE_ORDER))

        recent = build_market_quotes_payload(
            [],
            [
                {
                    "job_type": "market_quote",
                    "completed_at": "2026-09-04T09:58:00+08:00",
                    "evidence_json": '{"failures":{"CSI_ALL_SHARE":"timeout","AU9999":"timeout","NDX":"timeout"}}',
                }
            ],
            now=now,
        )
        self.assertFalse(recent["refresh_eligible"])
        by_symbol = {item["symbol"]: item["status"] for item in recent["items"]}
        self.assertEqual(
            [by_symbol[s] for s in CORE_MARKET_QUOTE_ORDER],
            ["failed"] * 3,
        )

    def test_stale_open_market_quote_is_refresh_eligible_without_recent_attempt(self) -> None:
        now = datetime(2026, 9, 4, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
        snapshots = [
            {
                "symbol": "CSI_ALL_SHARE",
                "last_price": 5867.18,
                "previous_close": 5860.85,
                "change_value": 6.33,
                "change_pct": 0.11,
                "trade_date": "2026-09-04",
                "quoted_at": "2026-09-04T09:30:00+08:00",
                "source": "eastmoney_market_quote",
                "source_url": "https://example.test",
                "fetched_at": "2026-09-04T09:30:01+08:00",
            }
        ]
        stale = build_market_quotes_payload(snapshots, [], now=now)
        self.assertTrue(stale["refresh_eligible"])
        self.assertEqual(stale["items"][0]["status"], "stale")

        recent = build_market_quotes_payload(
            snapshots,
            [{"job_type": "market_quote", "completed_at": "2026-09-04T09:59:00+08:00", "evidence_json": "{}"}],
            now=now,
        )
        self.assertFalse(recent["refresh_eligible"])

    def test_market_sessions_use_each_market_timezone(self) -> None:
        cn_open = datetime(2026, 9, 3, 2, 0, tzinfo=timezone.utc)
        us_open = datetime(2026, 9, 3, 15, 0, tzinfo=timezone.utc)
        gold_night = datetime(2026, 9, 3, 16, 0, tzinfo=timezone.utc)

        self.assertEqual(market_session("CSI_ALL_SHARE", cn_open), ("trading", "交易中"))
        self.assertEqual(market_session("NDX", us_open), ("trading", "交易中"))
        self.assertEqual(market_session("AU9999", gold_night), ("trading", "夜盘交易中"))

    def test_old_hong_kong_close_becomes_stale_after_local_close(self) -> None:
        snapshots = [{
            "symbol": "CSI_HKC_INTERNET", "trade_date": "2026-11-30",
            "quoted_at": "2026-11-30T16:29:55+08:00", "last_price": 597.05,
        }]
        for now, expected in (
            ("2026-12-01T09:00:00+08:00", "fresh"),
            ("2026-12-01T20:00:00+08:00", "stale"),
        ):
            payload = build_market_quotes_payload(snapshots, [], now=datetime.fromisoformat(now))
            quote = next(item for item in payload["items"] if item["symbol"] == "CSI_HKC_INTERNET")
            self.assertEqual((quote["status"], quote["last_price"]), (expected, 597.05))

    def test_gold_friday_night_session_runs_until_saturday_morning(self) -> None:
        shanghai = ZoneInfo("Asia/Shanghai")
        friday_night = datetime(2026, 9, 4, 23, 4, tzinfo=shanghai)
        saturday_morning = datetime(2026, 9, 5, 1, 0, tzinfo=shanghai)
        saturday_after_close = datetime(2026, 9, 5, 2, 31, tzinfo=shanghai)
        monday_morning = datetime(2026, 9, 7, 0, 30, tzinfo=shanghai)
        before_holiday = datetime(2026, 9, 24, 20, 30, tzinfo=shanghai)

        self.assertEqual(market_session("AU9999", friday_night), ("trading", "夜盘交易中"))
        self.assertEqual(market_session("AU9999", saturday_morning), ("trading", "夜盘交易中"))
        self.assertEqual(market_session("AU9999", saturday_after_close), ("closed", "休市"))
        self.assertEqual(market_session("AU9999", monday_morning), ("closed", "已收盘"))
        self.assertEqual(market_session("AU9999", before_holiday), ("closed", "已收盘"))

    def test_ndx_regular_hours_follow_new_york_dst(self) -> None:
        winter_open = datetime(2026, 1, 15, 14, 35, tzinfo=timezone.utc)
        winter_preopen = datetime(2026, 1, 15, 14, 20, tzinfo=timezone.utc)
        summer_open = datetime(2026, 7, 15, 13, 35, tzinfo=timezone.utc)
        summer_preopen = datetime(2026, 7, 15, 13, 20, tzinfo=timezone.utc)

        self.assertEqual(market_session("NDX", winter_open), ("trading", "交易中"))
        self.assertEqual(market_session("NDX", winter_preopen), ("closed", "已收盘"))
        self.assertEqual(market_session("NDX", summer_open), ("trading", "交易中"))
        self.assertEqual(market_session("NDX", summer_preopen), ("closed", "已收盘"))

    def test_unsupported_calendar_year_returns_pending_label(self) -> None:
        future = datetime(2027, 1, 4, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
        gold_year_end = datetime(2026, 12, 31, 20, 30, tzinfo=ZoneInfo("Asia/Shanghai"))

        self.assertEqual(market_session("CSI_ALL_SHARE", future), ("unknown", "日历待更新"))
        self.assertEqual(market_session("HSI", future), ("unknown", "日历待更新"))
        self.assertEqual(market_session("NDX", future), ("unknown", "日历待更新"))
        self.assertEqual(market_session("AU9999", future), ("unknown", "日历待更新"))
        self.assertEqual(market_session("AU9999", gold_year_end), ("unknown", "日历待更新"))

    def test_parses_extended_backups_cfets_parity_and_csindex_eod(self) -> None:
        # Tencent CSI index backup (931637)
        fields = ["0"] * 33
        for idx, val in {
            1: "港股通互联网",
            2: "931637",
            3: "584.33",
            4: "597.05",
            30: "20261201161445",
            31: "-12.72",
            32: "-2.13",
        }.items():
            fields[idx] = val
        hkc = parse_backup_quote("CSI_HKC_INTERNET", 'v_cs931637="' + "~".join(fields) + '";')
        self.assertEqual((hkc.last_price, hkc.change_pct, hkc.source), (584.33, -2.13, "tencent_market_quote"))
        self.assertEqual(hkc.trade_date, "2026-12-01")

        # Sina HSI backup
        hsi_raw = (
            'var hq_str_hkHSI="HSI,恒生指数,22640.950,22902.430,22805.430,22596.770,'
            '22800.889,-101.541,-0.443,0,0,0,0,0,0,0,0,2026/12/01,16:08";'
        )
        hsi = parse_backup_quote("HSI", hsi_raw)
        self.assertEqual((hsi.last_price, hsi.previous_close, hsi.source), (22800.889, 22902.43, "sina_market_quote"))
        self.assertEqual(hsi.quoted_at, "2026-12-01T16:08:00+08:00")

        # Sina offshore FX backup
        usdcnh_raw = (
            'var hq_str_fx_susdcnh="18:28:54,6.662700,6.663300,6.652300,156,6.652200,'
            '6.665600,6.650000,6.662700,离岸人民币（香港）,0.160000,0.010400,0.002345,,6.995700,6.642700,,2026-12-01";'
        )
        usdcnh = parse_backup_quote("USDCNH", usdcnh_raw)
        self.assertEqual((usdcnh.last_price, usdcnh.previous_close, usdcnh.trade_date), (6.6627, 6.6523, "2026-12-01"))

        # CFETS official parity backup
        cfets_payload = {
            "data": {"lastDate": "2026-12-01 9:15"},
            "records": [
                {"vrtEName": "USD/CNY", "price": "6.7069", "bpDouble": -11.0},
                {"vrtEName": "HKD/CNY", "price": "0.85603", "bpDouble": -5.3},
            ],
        }
        usd_parity = parse_cfets_parity_quote("USDCNY_PARITY", cfets_payload)
        self.assertEqual((usd_parity.last_price, usd_parity.previous_close, usd_parity.source), (6.7069, 6.708, "cfets_parity_quote"))
        self.assertEqual(usd_parity.quoted_at, "2026-12-01T09:15:00+08:00")

        # CSIndex EOD bond quote
        eod_payload = {
            "code": "200",
            "data": [
                {"tradeDate": "20261127", "indexCode": "H11009", "close": 250.75, "change": -0.15, "changePct": -0.06},
                {"tradeDate": "20261130", "indexCode": "H11009", "close": 250.96, "change": 0.21, "changePct": 0.09},
            ],
        }
        bond = parse_csindex_eod_quote("CSI_AGG_BOND", eod_payload)
        self.assertEqual((bond.last_price, bond.trade_date, bond.quoted_at, bond.source), (250.96, "2026-11-30", "2026-11-30", "csindex_eod_quote"))

    def test_hk_parity_and_eod_sessions_and_staleness(self) -> None:
        shanghai = ZoneInfo("Asia/Shanghai")
        # 15:30 CN closed, HK still trading
        afternoon_hk = datetime(2026, 12, 1, 15, 30, tzinfo=shanghai)
        self.assertEqual(market_session("CSI_ALL_SHARE", afternoon_hk), ("closed", "已收盘"))
        self.assertEqual(market_session("CSI_HKC_INTERNET", afternoon_hk), ("trading", "交易中"))
        self.assertEqual(market_session("USDCNY_PARITY", afternoon_hk), ("closed", "09:15 中间价"))
        self.assertEqual(market_session("CSI_AGG_BOND", afternoon_hk), ("closed", "日终收盘"))

        # Daily fixing parity is stale after 09:30 when trade_date is previous day, fresh when today
        stale_payload = build_market_quotes_payload(
            [
                {
                    "symbol": "USDCNY_PARITY",
                    "last_price": 6.708,
                    "previous_close": 6.707,
                    "change_value": 0.001,
                    "change_pct": 0.01,
                    "trade_date": "2026-11-30",
                    "quoted_at": "2026-11-30T09:15:10+08:00",
                    "source": "eastmoney_market_quote",
                },
                {
                    "symbol": "CSI_AGG_BOND",
                    "last_price": 250.96,
                    "previous_close": 250.75,
                    "change_value": 0.21,
                    "change_pct": 0.09,
                    "trade_date": "2026-11-30",
                    "quoted_at": "2026-11-30",
                    "source": "csindex_eod_quote",
                },
            ],
            [],
            now=afternoon_hk,
        )
        by_sym = {item["symbol"]: item for item in stale_payload["items"]}
        self.assertEqual(by_sym["USDCNY_PARITY"]["status"], "stale")
        self.assertIn("09:15 中间价", by_sym["USDCNY_PARITY"]["warning"])
        # EOD bond at previous CN trading day (11-30) is fresh during 12-01 afternoon
        self.assertEqual(by_sym["CSI_AGG_BOND"]["status"], "fresh")
        self.assertFalse(by_sym["CSI_AGG_BOND"]["in_intraday_strip"])

    def test_hk_half_day_sessions_and_staleness(self) -> None:
        shanghai = ZoneInfo("Asia/Shanghai")
        # Verified HKEX half-day dates: 2026-12-24 and 2026-12-31
        for day in (24, 31):
            for symbol in ("HSI", "CSI_HKC_INTERNET"):
                with self.subTest(day=day, symbol=symbol):
                    self.assertEqual(
                        market_session(symbol, datetime(2026, 12, day, 11, 0, tzinfo=shanghai)),
                        ("trading", "交易中"),
                    )
                    self.assertEqual(
                        market_session(symbol, datetime(2026, 12, day, 12, 30, tzinfo=shanghai)),
                        ("closed", "已收盘"),
                    )
                    self.assertEqual(
                        market_session(symbol, datetime(2026, 12, day, 14, 0, tzinfo=shanghai)),
                        ("closed", "已收盘"),
                    )

            # Same-day noon close quote is NOT flagged stale at 12:30 or 14:00
            day_str = f"2026-12-{day:02d}"
            same_day_snapshots = [{
                "symbol": "HSI",
                "trade_date": day_str,
                "quoted_at": f"{day_str}T12:08:00+08:00",
                "last_price": 22800.0,
            }]
            for hour, minute in ((12, 30), (14, 0)):
                payload = build_market_quotes_payload(
                    same_day_snapshots, [], now=datetime(2026, 12, day, hour, minute, tzinfo=shanghai),
                )
                hsi = next(item for item in payload["items"] if item["symbol"] == "HSI")
                self.assertEqual(hsi["session_status"], "closed")
                self.assertEqual(hsi["session_label"], "已收盘")
                self.assertEqual(hsi["status"], "fresh")
                self.assertIsNone(hsi["warning"])

            # Previous-day quote becomes stale after early close
            prev_day_str = f"2026-12-{day - 1:02d}"
            stale_payload = build_market_quotes_payload(
                [{
                    "symbol": "HSI",
                    "trade_date": prev_day_str,
                    "quoted_at": f"{prev_day_str}T16:08:00+08:00",
                    "last_price": 22700.0,
                }],
                [],
                now=datetime(2026, 12, day, 14, 0, tzinfo=shanghai),
            )
            hsi_stale = next(item for item in stale_payload["items"] if item["symbol"] == "HSI")
            self.assertEqual(hsi_stale["status"], "stale")
            self.assertIn(day_str, hsi_stale["warning"])

        # Regular HK trading day control (2026-12-23)
        self.assertEqual(
            market_session("HSI", datetime(2026, 12, 23, 11, 0, tzinfo=shanghai)),
            ("trading", "交易中"),
        )
        self.assertEqual(
            market_session("HSI", datetime(2026, 12, 23, 12, 30, tzinfo=shanghai)),
            ("break", "午间休市"),
        )
        self.assertEqual(
            market_session("HSI", datetime(2026, 12, 23, 14, 0, tzinfo=shanghai)),
            ("trading", "交易中"),
        )
        regular_stale = build_market_quotes_payload(
            [{
                "symbol": "HSI",
                "trade_date": "2026-12-23",
                "quoted_at": "2026-12-23T12:08:00+08:00",
                "last_price": 22700.0,
            }],
            [],
            now=datetime(2026, 12, 23, 14, 0, tzinfo=shanghai),
        )
        hsi_reg = next(item for item in regular_stale["items"] if item["symbol"] == "HSI")
        self.assertEqual(hsi_reg["status"], "stale")
        self.assertEqual(hsi_reg["warning"], "行情超过 20 分钟未更新")

    def test_us_early_close_session_and_staleness(self) -> None:
        ny = ZoneInfo("America/New_York")
        # Verified NYSE early close: 2026-12-24 13:00 ET
        self.assertEqual(
            market_session("NDX", datetime(2026, 12, 24, 12, 0, tzinfo=ny)),
            ("trading", "交易中"),
        )
        self.assertEqual(
            market_session("NDX", datetime(2026, 12, 24, 14, 0, tzinfo=ny)),
            ("closed", "已收盘"),
        )
        # Same-day 13:00 ET quote is NOT stale at 14:00 ET
        payload = build_market_quotes_payload(
            [{
                "symbol": "NDX",
                "trade_date": "2026-12-24",
                "quoted_at": "2026-12-24T13:00:00-05:00",
                "last_price": 25000.0,
            }],
            [],
            now=datetime(2026, 12, 24, 14, 0, tzinfo=ny),
        )
        ndx = next(item for item in payload["items"] if item["symbol"] == "NDX")
        self.assertEqual((ndx["session_status"], ndx["session_label"]), ("closed", "已收盘"))
        self.assertEqual(ndx["status"], "fresh")
        self.assertIsNone(ndx["warning"])

        # Regular US trading day control (2026-12-23)
        self.assertEqual(
            market_session("NDX", datetime(2026, 12, 23, 12, 0, tzinfo=ny)),
            ("trading", "交易中"),
        )
        self.assertEqual(
            market_session("NDX", datetime(2026, 12, 23, 14, 0, tzinfo=ny)),
            ("trading", "交易中"),
        )
        regular_stale = build_market_quotes_payload(
            [{
                "symbol": "NDX",
                "trade_date": "2026-12-23",
                "quoted_at": "2026-12-23T13:00:00-05:00",
                "last_price": 25000.0,
            }],
            [],
            now=datetime(2026, 12, 23, 14, 0, tzinfo=ny),
        )
        ndx_reg = next(item for item in regular_stale["items"] if item["symbol"] == "NDX")
        self.assertEqual(ndx_reg["status"], "stale")
        self.assertEqual(ndx_reg["warning"], "行情超过 20 分钟未更新")

    def test_unverified_half_day_shows_pending_label_without_stale_or_trading(self) -> None:
        shanghai = ZoneInfo("Asia/Shanghai")
        ny = ZoneInfo("America/New_York")
        with mock.patch.dict(UNVERIFIED_EARLY_CLOSES[CALENDAR_HK_STOCK], {"2026-12-23": time(12, 0)}):
            self.assertEqual(
                market_session("HSI", datetime(2026, 12, 23, 11, 0, tzinfo=shanghai)),
                ("trading", "交易中"),
            )
            for hour, minute in ((12, 30), (14, 0)):
                now = datetime(2026, 12, 23, hour, minute, tzinfo=shanghai)
                self.assertEqual(market_session("HSI", now), ("unknown", "收盘时间待核实"))
                payload = build_market_quotes_payload(
                    [{
                        "symbol": "HSI",
                        "trade_date": "2026-12-23",
                        "quoted_at": "2026-12-23T11:55:00+08:00",
                        "last_price": 22750.0,
                    }],
                    [],
                    now=now,
                )
                hsi = next(item for item in payload["items"] if item["symbol"] == "HSI")
                self.assertEqual(hsi["session_status"], "unknown")
                self.assertEqual(hsi["session_label"], "收盘时间待核实")
                self.assertEqual(hsi["status"], "fresh")
                self.assertIsNone(hsi["warning"])
            # After regular close (16:00), market is definitely closed
            self.assertEqual(
                market_session("HSI", datetime(2026, 12, 23, 16, 30, tzinfo=shanghai)),
                ("closed", "已收盘"),
            )

        with mock.patch.dict(UNVERIFIED_EARLY_CLOSES[CALENDAR_US_STOCK], {"2026-12-23": time(13, 0)}):
            self.assertEqual(
                market_session("NDX", datetime(2026, 12, 23, 12, 0, tzinfo=ny)),
                ("trading", "交易中"),
            )
            now_us = datetime(2026, 12, 23, 14, 0, tzinfo=ny)
            self.assertEqual(market_session("NDX", now_us), ("unknown", "收盘时间待核实"))
            payload = build_market_quotes_payload(
                [{
                    "symbol": "NDX",
                    "trade_date": "2026-12-23",
                    "quoted_at": "2026-12-23T12:55:00-05:00",
                    "last_price": 25000.0,
                }],
                [],
                now=now_us,
            )
            ndx = next(item for item in payload["items"] if item["symbol"] == "NDX")
            self.assertEqual((ndx["session_status"], ndx["session_label"]), ("unknown", "收盘时间待核实"))
            self.assertEqual(ndx["status"], "fresh")
            self.assertIsNone(ndx["warning"])


class Stage12AdditionalQuotesTest(unittest.TestCase):
    def test_parses_spx_and_csi300_primary_and_backup_quotes(self) -> None:
        payloads = {
            "100.SPX": {
                "rc": 0,
                "data": {"diff": [{
                    "f1": 2, "f2": 725708, "f3": 48, "f4": 3454,
                    "f12": "SPX", "f13": 100, "f14": "标普500", "f18": 722254, "f124": 1796763584,
                }]},
            },
            "1.000300": {
                "rc": 0,
                "data": {"diff": [{
                    "f1": 2, "f2": 399674, "f3": -43, "f4": -1710,
                    "f12": "000300", "f13": 1, "f14": "沪深300", "f18": 401384, "f124": 1796781624,
                }]},
            },
        }
        provider = EastmoneyMarketQuoteProvider(
            json_getter=lambda _u, p: payloads[p["secids"]],
            symbols=("SPX", "CSI300"),
        )
        spx = provider.fetch("SPX")
        csi300 = provider.fetch("CSI300")
        self.assertEqual((spx.name, spx.last_price, spx.change_pct, spx.trade_date), ("标普 500", 7257.08, 0.48, "2026-12-08"))
        self.assertEqual((csi300.name, csi300.last_price, csi300.change_pct, csi300.trade_date), ("沪深 300", 3996.74, -0.43, "2026-12-09"))

        fields_us = ["0"] * 33
        for idx, val in {2: ".INX", 3: "7257.08", 4: "7222.54", 30: "2026-12-08 16:27:48", 31: "34.54", 32: "0.48"}.items():
            fields_us[idx] = val
        spx_bk = parse_backup_quote("SPX", 'v_usINX="' + "~".join(fields_us) + '";')
        self.assertEqual((spx_bk.last_price, spx_bk.change_pct, spx_bk.source), (7257.08, 0.48, "tencent_market_quote"))
        self.assertEqual(spx_bk.quoted_at, "2026-12-08T16:27:48-05:00")

        fields_cn = ["0"] * 33
        for idx, val in {2: "000300", 3: "3996.74", 4: "4013.84", 30: "20261209100024", 31: "-17.10", 32: "-0.43"}.items():
            fields_cn[idx] = val
        csi_bk = parse_backup_quote("CSI300", 'v_sh000300="' + "~".join(fields_cn) + '";')
        self.assertEqual((csi_bk.last_price, csi_bk.change_pct, csi_bk.source), (3996.74, -0.43, "tencent_market_quote"))
        self.assertEqual(csi_bk.quoted_at, "2026-12-09T10:00:24+08:00")

    def test_spx_follows_us_half_day_close(self) -> None:
        ny = ZoneInfo("America/New_York")
        self.assertEqual(market_session("SPX", datetime(2026, 12, 24, 14, 0, tzinfo=ny)), ("closed", "已收盘"))
        payload = build_market_quotes_payload(
            [{"symbol": "SPX", "trade_date": "2026-12-24", "quoted_at": "2026-12-24T13:00:00-05:00", "last_price": 7250.0}],
            [],
            now=datetime(2026, 12, 24, 14, 0, tzinfo=ny),
        )
        spx = next(item for item in payload["items"] if item["symbol"] == "SPX")
        self.assertEqual((spx["status"], spx["session_status"]), ("fresh", "closed"))

    def test_cfets_bond_yields_fetch_and_parse_10y_points(self) -> None:
        latest_gov = {
            "data": {
                "date": "2026-12-09",
                "time": "10:01",
                "data": [
                    ["", "", "", "7.0", "", "1.45", "1.44", "1.43"],
                    ["", "", "", "10.0", "", "1.5481", "1.5445", "1.541"],
                    ["", "", "", "10.0", "true", "", "", ""],
                ],
            }
        }
        prev_gov = {
            "data": {
                "date": "2026-12-08",
                "time": "16:59",
                "data": [
                    ["", "", "", "10.0", "", "1.5479", "1.5447", "1.5414"],
                ],
            }
        }
        latest_cdb = {
            "data": {
                "date": "2026-12-09",
                "time": "10:01",
                "data": [
                    ["", "", "", "10.0", "", "1.6897", "1.6882", "1.6866"],
                ],
            }
        }
        prev_cdb = {
            "data": {
                "date": "2026-12-08",
                "time": "16:59",
                "data": [
                    ["", "", "", "10.0", "", "1.6878", "1.6865", "1.6852"],
                ],
            }
        }

        calls: list[dict[str, str]] = []

        def fake_get_json(url: str, params: dict[str, str]):
            self.assertEqual(url, CFETS_YIELD_CURVE_URL)
            calls.append(dict(params))
            bt = params["bondType"]
            if bt == "100101":
                return latest_gov if not params["qttndate"] else prev_gov
            if bt == "230101":
                return latest_cdb if not params["qttndate"] else prev_cdb
            raise AssertionError(f"unexpected bondType {bt}")

        provider = EastmoneyMarketQuoteProvider(
            json_getter=fake_get_json,
            symbols=("CN10Y_YIELD", "CN10Y_CDB_YIELD"),
        )
        gov = provider.fetch("CN10Y_YIELD")
        cdb = provider.fetch("CN10Y_CDB_YIELD")

        self.assertEqual((gov.instrument_type, gov.currency, gov.source), ("bond_yield", "%", "cfets_yield_curve"))
        self.assertEqual((gov.last_price, gov.previous_close, gov.change_value), (1.5445, 1.5447, -0.0002))
        self.assertEqual(gov.payload["change_bp"], -0.02)
        self.assertEqual((gov.trade_date, gov.quoted_at), ("2026-12-09", "2026-12-09T10:01:00+08:00"))

        self.assertEqual((cdb.last_price, cdb.previous_close, cdb.change_value), (1.6882, 1.6865, 0.0017))
        self.assertEqual(cdb.payload["change_bp"], 0.17)
        # Verify prior-day lookup used 2026-12-08 16:59
        prev_calls = [c for c in calls if c["qttndate"]]
        self.assertEqual([(c["bondType"], c["qttndate"], c["qttntime"]) for c in prev_calls], [
            ("100101", "2026-12-08", "16:59"),
            ("230101", "2026-12-08", "16:59"),
        ])

        # Reject mismatched previous date or missing 10Y point
        with self.assertRaisesRegex(MarketQuoteFetchError, "unexpected CFETS previous curve point"):
            parse_cfets_yield_curve_quote(
                "CN10Y_YIELD", latest_gov, prev_gov, expected_previous_date="2026-12-07"
            )
        with self.assertRaisesRegex(MarketQuoteFetchError, "missing 10.0Y yield point"):
            parse_cfets_yield_curve_quote(
                "CN10Y_YIELD",
                {"data": {"date": "2026-12-09", "time": "10:01", "data": [["", "", "", "7.0", "", "1.4", "1.4", "1.4"]]}},
                prev_gov,
                expected_previous_date="2026-12-08",
            )

    def test_bond_yield_session_and_staleness(self) -> None:
        shanghai = ZoneInfo("Asia/Shanghai")
        self.assertEqual(market_session("CN10Y_YIELD", datetime(2026, 12, 9, 10, 0, tzinfo=shanghai)), ("trading", "交易中"))
        self.assertEqual(market_session("CN10Y_YIELD", datetime(2026, 12, 9, 17, 5, tzinfo=shanghai)), ("closed", "已收盘"))
        self.assertEqual(market_session("CN10Y_YIELD", datetime(2026, 12, 6, 10, 0, tzinfo=shanghai)), ("closed", "休市"))
        self.assertEqual(market_session("CN10Y_YIELD", datetime(2027, 1, 4, 10, 0, tzinfo=shanghai)), ("unknown", "日历待更新"))

        # At 09:40 (before 09:45 grace), prior close quote is not falsely flagged stale
        grace_payload = build_market_quotes_payload(
            [{"symbol": "CN10Y_YIELD", "trade_date": "2026-12-08", "quoted_at": "2026-12-08T16:59:00+08:00", "last_price": 1.5447}],
            [],
            now=datetime(2026, 12, 9, 9, 40, tzinfo=shanghai),
        )
        gov_grace = next(item for item in grace_payload["items"] if item["symbol"] == "CN10Y_YIELD")
        self.assertEqual(gov_grace["status"], "fresh")
        self.assertFalse(gov_grace["in_intraday_strip"])

        # At 10:30 with 09:50 quote (>30m lag), marked stale
        stale_payload = build_market_quotes_payload(
            [{"symbol": "CN10Y_YIELD", "trade_date": "2026-12-09", "quoted_at": "2026-12-09T09:50:00+08:00", "last_price": 1.5445}],
            [],
            now=datetime(2026, 12, 9, 10, 30, tzinfo=shanghai),
        )
        gov_stale = next(item for item in stale_payload["items"] if item["symbol"] == "CN10Y_YIELD")
        self.assertEqual(gov_stale["status"], "stale")
        self.assertIn("30 分钟", gov_stale["warning"])

        # After 17:00 close, prior day's quote is marked stale
        eod_stale_payload = build_market_quotes_payload(
            [{"symbol": "CN10Y_CDB_YIELD", "trade_date": "2026-12-08", "quoted_at": "2026-12-08T16:59:00+08:00", "last_price": 1.6865}],
            [],
            now=datetime(2026, 12, 9, 17, 15, tzinfo=shanghai),
        )
        cdb_stale = next(item for item in eod_stale_payload["items"] if item["symbol"] == "CN10Y_CDB_YIELD")
        self.assertEqual(cdb_stale["status"], "stale")
        self.assertIn("2026-12-09", cdb_stale["warning"])

    def test_cfets_makeup_saturday_uses_saturday_previous_close(self) -> None:
        """2026-10-10 (Saturday) is a CFETS interbank trading day; 10-12 must compare against 10-10."""
        shanghai = ZoneInfo("Asia/Shanghai")
        self.assertEqual(
            market_session("CN10Y_YIELD", datetime(2026, 10, 10, 14, 0, tzinfo=shanghai)),
            ("trading", "交易中"),
        )
        curves = {
            ("100101", ""): {"data": {"date": "2026-10-12", "time": "10:00", "data": [["", "", "", "10.0", "", "1.678", "1.6765", "1.675"]]}},
            ("100101", "2026-10-10"): {"data": {"date": "2026-10-10", "time": "16:59", "data": [["", "", "", "10.0", "", "1.683", "1.6818", "1.680"]]}},
            ("230101", ""): {"data": {"date": "2026-10-12", "time": "10:00", "data": [["", "", "", "10.0", "", "1.753", "1.7519", "1.750"]]}},
            ("230101", "2026-10-10"): {"data": {"date": "2026-10-10", "time": "16:59", "data": [["", "", "", "10.0", "", "1.757", "1.7554", "1.754"]]}},
        }
        provider = EastmoneyMarketQuoteProvider(
            json_getter=lambda _u, p: curves[(p["bondType"], p["qttndate"])],
            symbols=("CN10Y_YIELD", "CN10Y_CDB_YIELD"),
        )
        gov = provider.fetch("CN10Y_YIELD")
        cdb = provider.fetch("CN10Y_CDB_YIELD")
        self.assertEqual((gov.previous_close, gov.payload["change_bp"]), (1.6818, -0.53))
        self.assertEqual((cdb.previous_close, cdb.payload["change_bp"]), (1.7554, -0.35))

    def test_post_close_does_not_mark_stale_intraday_snapshot_as_fresh(self) -> None:
        """Same-day intraday stale snapshots remain stale after market close for bonds and equities."""
        shanghai = ZoneInfo("Asia/Shanghai")
        ny = ZoneInfo("America/New_York")

        # 1. Bond yield 10:00 snapshot stays stale at 16:59 AND after 17:00 close; 16:59 snapshot is fresh
        old_bond = [{"symbol": "CN10Y_YIELD", "trade_date": "2026-12-09", "quoted_at": "2026-12-09T10:00:00+08:00", "last_price": 1.5445}]
        at_1659 = build_market_quotes_payload(old_bond, [], now=datetime(2026, 12, 9, 16, 59, tzinfo=shanghai))
        at_1705 = build_market_quotes_payload(old_bond, [], now=datetime(2026, 12, 9, 17, 5, tzinfo=shanghai))
        self.assertEqual(next(i for i in at_1659["items"] if i["symbol"] == "CN10Y_YIELD")["status"], "stale")
        post_bond = next(i for i in at_1705["items"] if i["symbol"] == "CN10Y_YIELD")
        self.assertEqual((post_bond["status"], post_bond["warning"]), ("stale", "收盘收益率曲线尚未更新"))

        closed_bond = [{"symbol": "CN10Y_YIELD", "trade_date": "2026-12-09", "quoted_at": "2026-12-09T16:59:00+08:00", "last_price": 1.5444}]
        at_1715 = build_market_quotes_payload(closed_bond, [], now=datetime(2026, 12, 9, 17, 15, tzinfo=shanghai))
        self.assertEqual(next(i for i in at_1715["items"] if i["symbol"] == "CN10Y_YIELD")["status"], "fresh")

        # 2. US SPX Friday 15:30 ET snapshot stays stale after Friday 16:00 close and on Saturday
        old_spx = [{"symbol": "SPX", "trade_date": "2026-12-11", "quoted_at": "2026-12-11T15:30:00-05:00", "last_price": 7200.0}]
        fri_after = build_market_quotes_payload(old_spx, [], now=datetime(2026, 12, 11, 16, 30, tzinfo=ny))
        sat_check = build_market_quotes_payload(old_spx, [], now=datetime(2026, 12, 12, 10, 0, tzinfo=ny))
        for p in (fri_after, sat_check):
            spx = next(i for i in p["items"] if i["symbol"] == "SPX")
            self.assertEqual((spx["status"], spx["warning"]), ("stale", "收盘报价尚未更新"))

        # Fresh US close at 16:00 ET is fresh; half-day 2026-12-24 12:00 ET is stale after 13:00 close
        closed_spx = [{"symbol": "SPX", "trade_date": "2026-12-11", "quoted_at": "2026-12-11T16:00:00-05:00", "last_price": 7250.0}]
        sat_fresh = build_market_quotes_payload(closed_spx, [], now=datetime(2026, 12, 12, 10, 0, tzinfo=ny))
        self.assertEqual(next(i for i in sat_fresh["items"] if i["symbol"] == "SPX")["status"], "fresh")

        early_old = [{"symbol": "SPX", "trade_date": "2026-12-24", "quoted_at": "2026-12-24T12:00:00-05:00", "last_price": 7240.0}]
        early_after = build_market_quotes_payload(early_old, [], now=datetime(2026, 12, 24, 14, 0, tzinfo=ny))
        self.assertEqual(next(i for i in early_after["items"] if i["symbol"] == "SPX")["status"], "stale")

    def test_gold_stale_during_break_or_close_and_structured_session_reason(self) -> None:
        shanghai = ZoneInfo("Asia/Shanghai")
        old_gold = [{"symbol": "AU9999", "trade_date": "2026-11-27", "quoted_at": "2026-11-27T15:30:00+08:00", "last_price": 900.0}]
        lunch = build_market_quotes_payload(old_gold, [], now=datetime(2026, 12, 2, 11, 45, tzinfo=shanghai))
        gold_lunch = next(i for i in lunch["items"] if i["symbol"] == "AU9999")
        self.assertEqual(gold_lunch["status"], "stale")
        self.assertIsNone(gold_lunch["session_reason"])

        after_close = build_market_quotes_payload(
            [{"symbol": "AU9999", "trade_date": "2026-12-01", "quoted_at": "2026-12-01T15:30:00+08:00", "last_price": 900.0}],
            [],
            now=datetime(2026, 12, 2, 16, 0, tzinfo=shanghai),
        )
        self.assertEqual(next(i for i in after_close["items"] if i["symbol"] == "AU9999")["status"], "stale")

        same_day = build_market_quotes_payload(
            [{"symbol": "AU9999", "trade_date": "2026-12-02", "quoted_at": "2026-12-02T11:30:00+08:00", "last_price": 905.0}],
            [],
            now=datetime(2026, 12, 2, 11, 45, tzinfo=shanghai),
        )
        self.assertEqual(next(i for i in same_day["items"] if i["symbol"] == "AU9999")["status"], "fresh")

        # 15:30 日盘收盘后，前一夜盘或早盘旧快照不得洗白为新鲜收盘价；日盘尾盘及已进入下一交易日的夜盘报价保持新鲜。
        stale_night_after_close = build_market_quotes_payload(
            [{"symbol": "AU9999", "trade_date": "2026-12-02", "quoted_at": "2026-12-01T21:00:00+08:00", "last_price": 905.0}],
            [],
            now=datetime(2026, 12, 2, 16, 0, tzinfo=shanghai),
        )
        gold_stale_close = next(i for i in stale_night_after_close["items"] if i["symbol"] == "AU9999")
        self.assertEqual((gold_stale_close["status"], gold_stale_close["warning"]), ("stale", "收盘报价尚未更新"))

        fresh_day_close = build_market_quotes_payload(
            [{"symbol": "AU9999", "trade_date": "2026-12-02", "quoted_at": "2026-12-02T15:30:00+08:00", "last_price": 906.0}],
            [],
            now=datetime(2026, 12, 2, 16, 0, tzinfo=shanghai),
        )
        self.assertEqual(next(i for i in fresh_day_close["items"] if i["symbol"] == "AU9999")["status"], "fresh")

        fresh_friday_night_on_sat = build_market_quotes_payload(
            [{"symbol": "AU9999", "trade_date": "2026-12-07", "quoted_at": "2026-12-05T02:29:50+08:00", "last_price": 908.0}],
            [],
            now=datetime(2026, 12, 5, 10, 0, tzinfo=shanghai),
        )
        self.assertEqual(next(i for i in fresh_friday_night_on_sat["items"] if i["symbol"] == "AU9999")["status"], "fresh")

        future = build_market_quotes_payload([], [], now=datetime(2027, 1, 4, 14, 30, tzinfo=shanghai))
        ndx_future = next(i for i in future["items"] if i["symbol"] == "NDX")
        self.assertEqual((ndx_future["session_status"], ndx_future["session_reason"]), ("unknown", "calendar_unknown"))

        with mock.patch.dict(UNVERIFIED_EARLY_CLOSES[CALENDAR_HK_STOCK], {"2026-12-23": time(12)}):
            unverified = build_market_quotes_payload([], [], now=datetime(2026, 12, 23, 12, 30, tzinfo=shanghai))
        hsi_unverified = next(i for i in unverified["items"] if i["symbol"] == "HSI")
        self.assertEqual(
            (hsi_unverified["session_status"], hsi_unverified["session_reason"]),
            ("unknown", "close_time_unverified"),
        )
