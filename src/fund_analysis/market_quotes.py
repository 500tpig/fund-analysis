from __future__ import annotations

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Mapping, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from .trading_calendar import (
    CALENDAR_CN_INTERBANK,
    CALENDAR_CN_STOCK,
    CALENDAR_HK_STOCK,
    CALENDAR_US_STOCK,
    CLOSE_STATUS_UNVERIFIED,
    MarketCloseTime,
    get_latest_trading_day,
    get_market_close_time,
    get_next_trading_day,
    get_previous_trading_day,
    is_trading_day,
)


EASTMONEY_MARKET_QUOTE_SOURCE = "eastmoney_market_quote"
EASTMONEY_MARKET_QUOTE_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get"
CFETS_PARITY_URL = "https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/fx/ccpr.json"
CFETS_YIELD_CURVE_URL = "https://www.chinamoney.com.cn/ags/ms/cm-u-bk-currency/RtimeYldCurv"
CFETS_YIELD_CURVE_SOURCE = "cfets_yield_curve"
CSINDEX_PERF_URL = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
MARKET_QUOTE_FIELDS = "f12,f14,f2,f1,f18,f124,f4,f3,f13"
CORE_MARKET_QUOTE_ORDER = ("CSI_ALL_SHARE", "AU9999", "NDX")
MOBILE_STRIP_DEFAULT_ORDER = (
    "NDX",
    "CSI_HKC_INTERNET",
    "AU9999",
    "CSI_ALL_SHARE",
    "USDCNY_PARITY",
)
MARKET_QUOTE_ORDER = (
    "CSI_ALL_SHARE",
    "CSI300",
    "AU9999",
    "NDX",
    "SPX",
    "CSI_HKC_INTERNET",
    "HSI",
    "CSI_DIGITAL_ECON",
    "CSI_DIV_LOW_VOL",
    "CSI_BANKS",
    "USDCNY_PARITY",
    "USDCNH",
    "HKDCNY_PARITY",
    "HKDCNH",
    "CSI_AGG_BOND",
    "CN10Y_YIELD",
    "CN10Y_CDB_YIELD",
)
JsonGetter = Callable[[str, Mapping[str, str]], Mapping[str, Any]]

CN_EQUITY_SYMBOLS = frozenset({
    "CSI_ALL_SHARE",
    "CSI300",
    "CSI_DIGITAL_ECON",
    "CSI_DIV_LOW_VOL",
    "CSI_BANKS",
})
HK_EQUITY_SYMBOLS = frozenset({
    "CSI_HKC_INTERNET",
    "HSI",
})
US_EQUITY_SYMBOLS = frozenset({
    "NDX",
    "SPX",
})
FX_PARITY_SYMBOLS = frozenset({
    "USDCNY_PARITY",
    "HKDCNY_PARITY",
})
FX_OFFSHORE_SYMBOLS = frozenset({
    "USDCNH",
    "HKDCNH",
})
CN_BOND_YIELD_SYMBOLS = frozenset({
    "CN10Y_YIELD",
    "CN10Y_CDB_YIELD",
})
CFETS_YIELD_CURVE_BOND_TYPES: Mapping[str, tuple[str, str]] = {
    # symbol: (cfets_bond_type, tenor_years_str)
    "CN10Y_YIELD": ("100101", "10.0"),
    "CN10Y_CDB_YIELD": ("230101", "10.0"),
}
SINGLE_SOURCE_SYMBOLS = frozenset({"CSI_AGG_BOND", *CN_BOND_YIELD_SYMBOLS})
TENCENT_INDEX_BACKUP: Mapping[str, tuple[str, str, str]] = {
    # symbol: (qt_code, js_var, expected_field2)
    "CSI_ALL_SHARE": ("sh000985", "v_sh000985", "000985"),
    "CSI300": ("sh000300", "v_sh000300", "000300"),
    "NDX": ("usNDX", "v_usNDX", ".NDX"),
    "SPX": ("usINX", "v_usINX", ".INX"),
    "CSI_HKC_INTERNET": ("cs931637", "v_cs931637", "931637"),
    "CSI_DIGITAL_ECON": ("cs931582", "v_cs931582", "931582"),
    "CSI_DIV_LOW_VOL": ("csH30269", "v_csH30269", "H30269"),
    "CSI_BANKS": ("sz399986", "v_sz399986", "399986"),
}
SINA_FX_BACKUP: Mapping[str, tuple[str, str]] = {
    "USDCNH": ("fx_susdcnh", "hq_str_fx_susdcnh"),
    "HKDCNH": ("fx_shkdcnh", "hq_str_fx_shkdcnh"),
}
CFETS_PARITY_PAIR: Mapping[str, str] = {
    "USDCNY_PARITY": "USD/CNY",
    "HKDCNY_PARITY": "HKD/CNY",
}


@dataclass(frozen=True)
class MarketQuoteSpec:
    symbol: str
    secid: str
    name: str
    instrument_type: str
    market: str
    currency: str
    timezone_name: str
    short_name: str = ""
    quote_cadence: str = "intraday"  # intraday | daily_fixing | eod
    in_intraday_strip: bool = True
    decimals: int = 2

    def display_short_name(self) -> str:
        return self.short_name or self.name


MARKET_QUOTE_SPECS: dict[str, MarketQuoteSpec] = {
    "CSI_ALL_SHARE": MarketQuoteSpec(
        symbol="CSI_ALL_SHARE",
        secid="1.000985",
        name="中证全指",
        short_name="中证全指",
        instrument_type="index",
        market="中证指数",
        currency="CNY",
        timezone_name="Asia/Shanghai",
    ),
    "CSI300": MarketQuoteSpec(
        symbol="CSI300",
        secid="1.000300",
        name="沪深 300",
        short_name="沪深 300",
        instrument_type="index",
        market="中证指数",
        currency="CNY",
        timezone_name="Asia/Shanghai",
    ),
    "AU9999": MarketQuoteSpec(
        symbol="AU9999",
        secid="118.AU9999",
        name="黄金 9999",
        short_name="黄金 9999",
        instrument_type="spot",
        market="上海黄金交易所",
        currency="CNY/g",
        timezone_name="Asia/Shanghai",
    ),
    "NDX": MarketQuoteSpec(
        symbol="NDX",
        secid="100.NDX100",
        name="纳斯达克 100",
        short_name="纳指 100",
        instrument_type="index",
        market="Nasdaq",
        currency="USD",
        timezone_name="America/New_York",
    ),
    "SPX": MarketQuoteSpec(
        symbol="SPX",
        secid="100.SPX",
        name="标普 500",
        short_name="标普 500",
        instrument_type="index",
        market="标普道琼斯",
        currency="USD",
        timezone_name="America/New_York",
    ),
    "CSI_HKC_INTERNET": MarketQuoteSpec(
        symbol="CSI_HKC_INTERNET",
        secid="2.931637",
        name="港股通互联网",
        short_name="港股互联网",
        instrument_type="index",
        market="中证指数（港股通）",
        currency="HKD",
        timezone_name="Asia/Shanghai",
    ),
    "HSI": MarketQuoteSpec(
        symbol="HSI",
        secid="100.HSI",
        name="恒生指数",
        short_name="恒生指数",
        instrument_type="index",
        market="香港联交所",
        currency="HKD",
        timezone_name="Asia/Shanghai",
    ),
    "CSI_DIGITAL_ECON": MarketQuoteSpec(
        symbol="CSI_DIGITAL_ECON",
        secid="2.931582",
        name="中证数字经济",
        short_name="数字经济",
        instrument_type="index",
        market="中证指数",
        currency="CNY",
        timezone_name="Asia/Shanghai",
    ),
    "CSI_DIV_LOW_VOL": MarketQuoteSpec(
        symbol="CSI_DIV_LOW_VOL",
        secid="2.H30269",
        name="中证红利低波",
        short_name="红利低波",
        instrument_type="index",
        market="中证指数",
        currency="CNY",
        timezone_name="Asia/Shanghai",
    ),
    "CSI_BANKS": MarketQuoteSpec(
        symbol="CSI_BANKS",
        secid="0.399986",
        name="中证银行",
        short_name="中证银行",
        instrument_type="index",
        market="中证指数",
        currency="CNY",
        timezone_name="Asia/Shanghai",
    ),
    "USDCNY_PARITY": MarketQuoteSpec(
        symbol="USDCNY_PARITY",
        secid="120.USDCNYC",
        name="美元/人民币中间价",
        short_name="USD/CNY",
        instrument_type="fx",
        market="中国外汇交易中心",
        currency="CNY/USD",
        timezone_name="Asia/Shanghai",
        quote_cadence="daily_fixing",
        decimals=4,
    ),
    "USDCNH": MarketQuoteSpec(
        symbol="USDCNH",
        secid="133.USDCNH",
        name="美元/离岸人民币",
        short_name="USD/CNH",
        instrument_type="fx",
        market="离岸外汇",
        currency="CNY/USD",
        timezone_name="Asia/Shanghai",
        quote_cadence="intraday",
        decimals=4,
    ),
    "HKDCNY_PARITY": MarketQuoteSpec(
        symbol="HKDCNY_PARITY",
        secid="120.HKDCNYC",
        name="港币/人民币中间价",
        short_name="HKD/CNY",
        instrument_type="fx",
        market="中国外汇交易中心",
        currency="CNY/HKD",
        timezone_name="Asia/Shanghai",
        quote_cadence="daily_fixing",
        decimals=4,
    ),
    "HKDCNH": MarketQuoteSpec(
        symbol="HKDCNH",
        secid="133.HKDCNH",
        name="港币/离岸人民币",
        short_name="HKD/CNH",
        instrument_type="fx",
        market="离岸外汇",
        currency="CNY/HKD",
        timezone_name="Asia/Shanghai",
        quote_cadence="intraday",
        decimals=4,
    ),
    "CSI_AGG_BOND": MarketQuoteSpec(
        symbol="CSI_AGG_BOND",
        secid="",
        name="中证综合债",
        short_name="中证综合债",
        instrument_type="bond_eod",
        market="中证指数（日终）",
        currency="CNY",
        timezone_name="Asia/Shanghai",
        quote_cadence="eod",
        in_intraday_strip=False,
        decimals=2,
    ),
    "CN10Y_YIELD": MarketQuoteSpec(
        symbol="CN10Y_YIELD",
        secid="",
        name="10 年期国债收益率",
        short_name="10Y国债",
        instrument_type="bond_yield",
        market="中国货币网",
        currency="%",
        timezone_name="Asia/Shanghai",
        quote_cadence="intraday",
        in_intraday_strip=False,
        decimals=4,
    ),
    "CN10Y_CDB_YIELD": MarketQuoteSpec(
        symbol="CN10Y_CDB_YIELD",
        secid="",
        name="10 年期国开债收益率",
        short_name="10Y国开",
        instrument_type="bond_yield",
        market="中国货币网",
        currency="%",
        timezone_name="Asia/Shanghai",
        quote_cadence="intraday",
        in_intraday_strip=False,
        decimals=4,
    ),
}


class MarketQuoteFetchError(RuntimeError):
    """Raised when a market quote cannot be fetched or parsed."""


@dataclass(frozen=True)
class MarketQuote:
    symbol: str
    name: str
    instrument_type: str
    market: str
    currency: str
    last_price: float
    previous_close: float
    change_value: float
    change_pct: float
    trade_date: str
    quoted_at: str
    source: str
    source_url: str
    fetched_at: str
    payload: dict[str, Any]
    warnings: list[dict[str, str]]


@dataclass(frozen=True)
class MarketQuoteBatch:
    quotes: dict[str, MarketQuote]
    failures: dict[str, str]


class EastmoneyMarketQuoteProvider:
    name = EASTMONEY_MARKET_QUOTE_SOURCE

    def __init__(
        self,
        timeout: float = 8.0,
        json_getter: JsonGetter | None = None,
        symbols: Sequence[str] | None = None,
    ) -> None:
        self.timeout = timeout
        self._json_getter = json_getter
        self._symbols = tuple(symbols) if symbols is not None else MARKET_QUOTE_ORDER

    def fetch_all(self) -> MarketQuoteBatch:
        quotes: dict[str, MarketQuote] = {}
        failures: dict[str, str] = {}
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = pool.map(self._fetch_with_backup, self._symbols)
            for symbol, result in zip(self._symbols, results, strict=True):
                if isinstance(result, MarketQuote):
                    quotes[symbol] = result
                else:
                    failures[symbol] = result
        return MarketQuoteBatch(quotes=quotes, failures=failures)

    def _fetch_with_backup(self, symbol: str) -> MarketQuote | str:
        try:
            return self.fetch(symbol)
        except Exception as exc:
            if symbol in SINGLE_SOURCE_SYMBOLS:
                return str(exc)
            try:
                quote = self._fetch_backup(symbol)
            except Exception as backup_exc:
                return f"{exc}; backup: {backup_exc}"
            quote.warnings.append({"code": "primary_source_failed", "message": str(exc)})
            return quote

    def fetch(self, symbol: str) -> MarketQuote:
        try:
            spec = MARKET_QUOTE_SPECS[symbol]
        except KeyError as exc:
            raise ValueError(f"unsupported market quote symbol: {symbol}") from exc

        if symbol == "CSI_AGG_BOND":
            return self._fetch_csindex_eod(symbol, "H11009")
        if symbol in CFETS_YIELD_CURVE_BOND_TYPES:
            return self._fetch_cfets_yield_curve(symbol)

        params = {"secids": spec.secid, "fields": MARKET_QUOTE_FIELDS}
        payload = self._get_json(EASTMONEY_MARKET_QUOTE_URL, params)
        result = payload.get("data")
        rows = result.get("diff") if isinstance(result, Mapping) else None
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], Mapping):
            raise MarketQuoteFetchError(f"{symbol}: missing quote data")
        data = rows[0]
        if str(data.get("f13")) != spec.secid.split(".", 1)[0]:
            raise MarketQuoteFetchError(f"{symbol}: unexpected upstream market")
        upstream_symbol = str(data.get("f12") or "").strip().upper()
        expected_symbol = spec.secid.split(".", 1)[1].upper()
        if upstream_symbol != expected_symbol:
            raise MarketQuoteFetchError(
                f"{symbol}: unexpected upstream symbol {upstream_symbol or 'empty'}"
            )

        decimals = int(_number(data.get("f1"), "f1"))
        if not 0 <= decimals <= 8:
            raise MarketQuoteFetchError(f"{symbol}: unsupported price precision {decimals}")
        scale = 10**decimals
        quote_timestamp = int(_number(data.get("f124"), "f124"))
        if quote_timestamp <= 0:
            raise MarketQuoteFetchError(f"{symbol}: invalid quote timestamp {quote_timestamp}")
        quoted = datetime.fromtimestamp(quote_timestamp, timezone.utc).astimezone(
            ZoneInfo(spec.timezone_name)
        )
        source_url = f"{EASTMONEY_MARKET_QUOTE_URL}?{urlencode(params)}"
        return MarketQuote(
            symbol=spec.symbol,
            name=spec.name,
            instrument_type=spec.instrument_type,
            market=spec.market,
            currency=spec.currency,
            last_price=_number(data.get("f2"), "f2") / scale,
            previous_close=_number(data.get("f18"), "f18") / scale,
            change_value=_number(data.get("f4"), "f4") / scale,
            change_pct=_number(data.get("f3"), "f3") / 100,
            trade_date=_quote_trade_day(symbol, quoted).isoformat(),
            quoted_at=quoted.isoformat(timespec="seconds"),
            source=EASTMONEY_MARKET_QUOTE_SOURCE,
            source_url=source_url,
            fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            payload=dict(payload),
            warnings=[],
        )

    def _fetch_csindex_eod(self, symbol: str, index_code: str) -> MarketQuote:
        end = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        start = end - timedelta(days=21)
        params = {
            "indexCode": index_code,
            "startDate": start.strftime("%Y%m%d"),
            "endDate": end.strftime("%Y%m%d"),
        }
        payload = self._get_json(
            CSINDEX_PERF_URL,
            params,
            referer="https://www.csindex.com.cn/",
        )
        return parse_csindex_eod_quote(
            symbol,
            payload,
            expected_index_code=index_code,
            source_url=f"{CSINDEX_PERF_URL}?{urlencode(params)}",
        )

    def _fetch_cfets_yield_curve(self, symbol: str) -> MarketQuote:
        bond_type, tenor = CFETS_YIELD_CURVE_BOND_TYPES[symbol]
        latest_params = {"lang": "CN", "bondType": bond_type, "qttndate": "", "qttntime": ""}
        latest_payload = self._get_json(
            CFETS_YIELD_CURVE_URL,
            latest_params,
            referer="https://www.chinamoney.com.cn/",
        )
        curve_day, _curve_time, _yield_pct, _row = _extract_cfets_yield_point(
            symbol, latest_payload, tenor=tenor
        )
        try:
            previous_day = get_previous_trading_day(CALENDAR_CN_INTERBANK, curve_day)
        except ValueError as exc:
            raise MarketQuoteFetchError(f"{symbol}: trading calendar unavailable for {curve_day.isoformat()}") from exc
        previous_params = {
            "lang": "CN",
            "bondType": bond_type,
            "qttndate": previous_day.isoformat(),
            "qttntime": "16:59",
        }
        previous_payload = self._get_json(
            CFETS_YIELD_CURVE_URL,
            previous_params,
            referer="https://www.chinamoney.com.cn/",
        )
        return parse_cfets_yield_curve_quote(
            symbol,
            latest_payload,
            previous_payload,
            expected_previous_date=previous_day.isoformat(),
            source_url=f"{CFETS_YIELD_CURVE_URL}?{urlencode(latest_params)}",
        )

    def _fetch_backup(self, symbol: str) -> MarketQuote:
        if symbol in CFETS_PARITY_PAIR:
            payload = self._get_json(
                CFETS_PARITY_URL,
                {},
                referer="https://www.chinamoney.com.cn/",
            )
            return parse_cfets_parity_quote(symbol, payload)
        url = _backup_quote_url(symbol)
        request = Request(
            url,
            headers={"Referer": "https://finance.sina.com.cn/", "User-Agent": "Mozilla/5.0"},
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                text = response.read().decode("gb18030")
        except (HTTPError, URLError, TimeoutError, OSError, UnicodeError) as exc:
            raise MarketQuoteFetchError(f"failed to fetch {url}: {exc}") from exc
        return parse_backup_quote(symbol, text)

    def _get_json(
        self,
        url: str,
        params: Mapping[str, str],
        *,
        referer: str = "https://quote.eastmoney.com/",
    ) -> Mapping[str, Any]:
        if self._json_getter is not None:
            return self._json_getter(url, params)
        full_url = f"{url}?{urlencode(params)}" if params else url
        request = Request(
            full_url,
            headers={
                "Accept": "application/json",
                "Referer": referer,
                "User-Agent": "fund-valuation/0.1",
            },
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise MarketQuoteFetchError(f"failed to fetch {url}: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise MarketQuoteFetchError(f"unexpected JSON payload from {url}")
        return payload


def _backup_quote_url(symbol: str) -> str:
    if symbol == "AU9999":
        return "https://hq.sinajs.cn/list=SGE_AU9999"
    if symbol == "HSI":
        return "https://hq.sinajs.cn/list=hkHSI"
    if symbol in SINA_FX_BACKUP:
        return f"https://hq.sinajs.cn/list={SINA_FX_BACKUP[symbol][0]}"
    if symbol in TENCENT_INDEX_BACKUP:
        return f"https://qt.gtimg.cn/q={TENCENT_INDEX_BACKUP[symbol][0]}"
    raise MarketQuoteFetchError(f"{symbol}: no backup quote source configured")


def parse_cfets_parity_quote(symbol: str, payload: Mapping[str, Any]) -> MarketQuote:
    spec = MARKET_QUOTE_SPECS[symbol]
    expected_pair = CFETS_PARITY_PAIR.get(symbol)
    if not expected_pair:
        raise MarketQuoteFetchError(f"{symbol}: unsupported CFETS parity symbol")
    data = payload.get("data")
    records = payload.get("records")
    if not isinstance(data, Mapping) or not isinstance(records, list):
        raise MarketQuoteFetchError(f"{symbol}: invalid CFETS payload")
    raw_date = str(data.get("lastDate") or "").strip()
    if not raw_date:
        raise MarketQuoteFetchError(f"{symbol}: missing CFETS lastDate")
    try:
        quoted = datetime.strptime(raw_date, "%Y-%m-%d %H:%M").replace(
            tzinfo=ZoneInfo("Asia/Shanghai")
        )
    except ValueError as exc:
        raise MarketQuoteFetchError(f"{symbol}: invalid CFETS lastDate {raw_date}") from exc
    if quoted > datetime.now(timezone.utc) + timedelta(minutes=5):
        raise MarketQuoteFetchError(f"{symbol}: future CFETS timestamp")

    record = next(
        (item for item in records if isinstance(item, Mapping) and str(item.get("vrtEName") or "").strip() == expected_pair),
        None,
    )
    if record is None:
        raise MarketQuoteFetchError(f"{symbol}: missing CFETS record {expected_pair}")
    last = _number(record.get("price"), "price")
    bp_double = _number(record.get("bpDouble"), "bpDouble")
    change = round(bp_double / 10000.0, 5)
    previous = round(last - change, 5)
    if last <= 0 or previous <= 0:
        raise MarketQuoteFetchError(f"{symbol}: invalid CFETS price values")
    pct = round((last / previous - 1) * 100, 4)
    return MarketQuote(
        symbol=symbol,
        name=spec.name,
        instrument_type=spec.instrument_type,
        market=spec.market,
        currency=spec.currency,
        last_price=last,
        previous_close=previous,
        change_value=change,
        change_pct=pct,
        trade_date=quoted.date().isoformat(),
        quoted_at=quoted.isoformat(timespec="seconds"),
        source="cfets_parity_quote",
        source_url=CFETS_PARITY_URL,
        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        payload={"lastDate": raw_date, "record": dict(record)},
        warnings=[],
    )


def parse_csindex_eod_quote(
    symbol: str,
    payload: Mapping[str, Any],
    *,
    expected_index_code: str = "H11009",
    source_url: str = CSINDEX_PERF_URL,
) -> MarketQuote:
    spec = MARKET_QUOTE_SPECS[symbol]
    rows = payload.get("data")
    if not isinstance(rows, list) or not rows:
        raise MarketQuoteFetchError(f"{symbol}: missing CSIndex EOD data")
    valid_rows = [
        row
        for row in rows
        if isinstance(row, Mapping)
        and str(row.get("indexCode") or "").strip().upper() == expected_index_code.upper()
        and str(row.get("tradeDate") or "").strip()
    ]
    if not valid_rows:
        raise MarketQuoteFetchError(f"{symbol}: missing matching indexCode {expected_index_code}")
    valid_rows.sort(key=lambda item: str(item.get("tradeDate")))
    latest = valid_rows[-1]
    raw_date = str(latest.get("tradeDate") or "").strip()
    try:
        trade_day = datetime.strptime(raw_date, "%Y%m%d").date()
    except ValueError as exc:
        raise MarketQuoteFetchError(f"{symbol}: invalid CSIndex tradeDate {raw_date}") from exc
    if trade_day > datetime.now(ZoneInfo("Asia/Shanghai")).date() + timedelta(days=1):
        raise MarketQuoteFetchError(f"{symbol}: future CSIndex tradeDate {raw_date}")
    last = _number(latest.get("close"), "close")
    change = _number(latest.get("change"), "change")
    pct = _number(latest.get("changePct"), "changePct")
    previous = round(last - change, 4)
    if last <= 0 or previous <= 0:
        raise MarketQuoteFetchError(f"{symbol}: invalid CSIndex price values")
    if abs((last / previous - 1) * 100 - pct) > 0.05:
        raise MarketQuoteFetchError(f"{symbol}: inconsistent CSIndex close and changePct")
    return MarketQuote(
        symbol=symbol,
        name=spec.name,
        instrument_type=spec.instrument_type,
        market=spec.market,
        currency=spec.currency,
        last_price=last,
        previous_close=previous,
        change_value=change,
        change_pct=pct,
        trade_date=trade_day.isoformat(),
        quoted_at=trade_day.isoformat(),
        source="csindex_eod_quote",
        source_url=source_url,
        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        payload=dict(latest),
        warnings=[],
    )


def _extract_cfets_yield_point(
    symbol: str,
    payload: Mapping[str, Any],
    *,
    tenor: str = "10.0",
) -> tuple[date, str, float, list[Any]]:
    data = payload.get("data")
    if not isinstance(data, Mapping):
        raise MarketQuoteFetchError(f"{symbol}: invalid CFETS yield curve payload")
    raw_date = str(data.get("date") or "").strip()
    raw_time = str(data.get("time") or "").strip()
    if not raw_date or not raw_time:
        raise MarketQuoteFetchError(f"{symbol}: missing CFETS yield curve timestamp")
    try:
        curve_day = datetime.strptime(raw_date, "%Y-%m-%d").date()
        datetime.strptime(raw_time, "%H:%M")
    except ValueError as exc:
        raise MarketQuoteFetchError(
            f"{symbol}: invalid CFETS yield curve timestamp {raw_date} {raw_time}"
        ) from exc
    rows = data.get("data")
    if not isinstance(rows, list) or not rows:
        raise MarketQuoteFetchError(f"{symbol}: missing CFETS yield curve rows")
    allowed_tenors = {tenor, tenor.removesuffix(".0")}
    for row in rows:
        if not isinstance(row, list) or len(row) <= 6:
            continue
        if str(row[3]).strip() not in allowed_tenors:
            continue
        raw_yield = str(row[6] or "").strip()
        if not raw_yield:
            continue
        value = _number(raw_yield, "mean_yield")
        if value <= 0:
            raise MarketQuoteFetchError(f"{symbol}: non-positive CFETS yield {value}")
        return curve_day, raw_time, value, list(row)
    raise MarketQuoteFetchError(f"{symbol}: missing {tenor}Y yield point")


def parse_cfets_yield_curve_quote(
    symbol: str,
    latest_payload: Mapping[str, Any],
    previous_payload: Mapping[str, Any],
    *,
    expected_previous_date: str,
    expected_previous_time: str = "16:59",
    source_url: str = CFETS_YIELD_CURVE_URL,
) -> MarketQuote:
    spec = MARKET_QUOTE_SPECS[symbol]
    bond_meta = CFETS_YIELD_CURVE_BOND_TYPES.get(symbol)
    if bond_meta is None:
        raise MarketQuoteFetchError(f"{symbol}: unsupported CFETS yield curve symbol")
    bond_type, tenor = bond_meta
    curve_day, curve_time, latest_yield, latest_row = _extract_cfets_yield_point(
        symbol, latest_payload, tenor=tenor
    )
    quoted = datetime.strptime(f"{curve_day.isoformat()} {curve_time}", "%Y-%m-%d %H:%M").replace(
        tzinfo=ZoneInfo("Asia/Shanghai")
    )
    if quoted > datetime.now(timezone.utc) + timedelta(minutes=5):
        raise MarketQuoteFetchError(f"{symbol}: future CFETS yield curve timestamp")
    prev_day, prev_time, previous_yield, prev_row = _extract_cfets_yield_point(
        symbol, previous_payload, tenor=tenor
    )
    if prev_day.isoformat() != expected_previous_date or prev_time != expected_previous_time:
        raise MarketQuoteFetchError(
            f"{symbol}: unexpected CFETS previous curve point {prev_day.isoformat()} {prev_time}"
        )
    last = round(latest_yield, 4)
    previous = round(previous_yield, 4)
    change = round(last - previous, 4)
    pct = round((last / previous - 1) * 100, 4)
    return MarketQuote(
        symbol=symbol,
        name=spec.name,
        instrument_type=spec.instrument_type,
        market=spec.market,
        currency=spec.currency,
        last_price=last,
        previous_close=previous,
        change_value=change,
        change_pct=pct,
        trade_date=curve_day.isoformat(),
        quoted_at=quoted.isoformat(timespec="seconds"),
        source=CFETS_YIELD_CURVE_SOURCE,
        source_url=source_url,
        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        payload={
            "bondType": bond_type,
            "tenor_years": 10,
            "date": curve_day.isoformat(),
            "time": curve_time,
            "previous_date": prev_day.isoformat(),
            "previous_time": prev_time,
            "change_bp": round(change * 100, 2),
            "row": latest_row,
            "previous_row": prev_row,
        },
        warnings=[],
    )


def parse_backup_quote(symbol: str, text: str) -> MarketQuote:
    spec = MARKET_QUOTE_SPECS[symbol]
    if symbol == "AU9999":
        variable = "hq_str_SGE_AU9999"
        sep = ","
    elif symbol == "HSI":
        variable = "hq_str_hkHSI"
        sep = ","
    elif symbol in SINA_FX_BACKUP:
        variable = SINA_FX_BACKUP[symbol][1]
        sep = ","
    elif symbol in TENCENT_INDEX_BACKUP:
        variable = TENCENT_INDEX_BACKUP[symbol][1]
        sep = "~"
    else:
        raise MarketQuoteFetchError(f"{symbol}: unsupported backup quote symbol")

    match = re.search(r"(?:var\s+)?" + re.escape(variable) + r'="([^"\n]*)";?', text)
    if not match or not match[1].strip():
        raise MarketQuoteFetchError(f"{symbol}: missing backup quote")
    fields = match[1].split(sep)
    try:
        if symbol == "AU9999":
            if fields[0] != "AU9999" or fields[2] != "Au99.99":
                raise ValueError("unexpected gold instrument")
            # 新浪涨跌幅以昨收价（9）为基准，字段 5 是昨日均价。
            last, previous = _number(fields[3], "last"), _number(fields[9], "previous")
            pct = _number(fields[17].removesuffix("%"), "change_pct")
            change = round(last - previous, 2)
            quoted = datetime.strptime(fields[16], "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=ZoneInfo("Asia/Shanghai")
            )
            source = "sina_market_quote"
            change_tol = 0.02
            pct_tol = 0.02
        elif symbol == "HSI":
            if fields[0].strip().upper() != "HSI":
                raise ValueError("unexpected HSI instrument")
            last, previous = _number(fields[6], "last"), _number(fields[3], "previous")
            change, pct = _number(fields[7], "change"), _number(fields[8], "change_pct")
            quoted = datetime.strptime(
                f"{fields[17].strip()} {fields[18].strip()}", "%Y/%m/%d %H:%M"
            ).replace(tzinfo=ZoneInfo("Asia/Shanghai"))
            source = "sina_market_quote"
            change_tol = 0.05
            pct_tol = 0.03
        elif symbol in SINA_FX_BACKUP:
            last = _number(fields[8] or fields[1], "last")
            previous = _number(fields[3], "previous")
            pct = _number(fields[10], "change_pct")
            change = _number(fields[11], "change")
            quoted = datetime.strptime(
                f"{fields[17].strip()} {fields[0].strip()}", "%Y-%m-%d %H:%M:%S"
            ).replace(tzinfo=ZoneInfo("Asia/Shanghai"))
            source = "sina_market_quote"
            change_tol = 0.002
            pct_tol = 0.05
        else:
            expected_code = TENCENT_INDEX_BACKUP[symbol][2]
            if fields[2].strip().upper() != expected_code.upper():
                raise ValueError("unexpected index instrument")
            last, previous = _number(fields[3], "last"), _number(fields[4], "previous")
            change, pct = _number(fields[31], "change"), _number(fields[32], "change_pct")
            fmt = "%Y-%m-%d %H:%M:%S" if symbol in US_EQUITY_SYMBOLS else "%Y%m%d%H%M%S"
            quoted = datetime.strptime(fields[30].strip(), fmt).replace(
                tzinfo=ZoneInfo(spec.timezone_name)
            )
            source = "tencent_market_quote"
            change_tol = 0.02
            pct_tol = 0.02

        if last <= 0 or previous <= 0 or abs((last / previous - 1) * 100 - pct) > pct_tol:
            raise ValueError("inconsistent quote prices and change")
        if abs(last - previous - change) > change_tol:
            raise ValueError("inconsistent quote change")
        if quoted > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError("future quote timestamp")
    except (IndexError, ValueError) as exc:
        raise MarketQuoteFetchError(f"{symbol}: invalid backup quote: {exc}") from exc

    return MarketQuote(
        symbol=symbol,
        name=spec.name,
        instrument_type=spec.instrument_type,
        market=spec.market,
        currency=spec.currency,
        last_price=last,
        previous_close=previous,
        change_value=change,
        change_pct=pct,
        trade_date=_quote_trade_day(symbol, quoted).isoformat(),
        quoted_at=quoted.isoformat(timespec="seconds"),
        source=source,
        source_url=_backup_quote_url(symbol),
        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        payload={"fields": fields},
        warnings=[],
    )


def _quote_trade_day(symbol: str, quoted: datetime) -> date:
    if symbol != "AU9999":
        return quoted.date()
    local = quoted.astimezone(ZoneInfo("Asia/Shanghai"))
    day = local.date()
    clock = local.time()
    # SGE 夜盘 20:00-02:30（预留至 03:00 覆盖 02:30:xx 收盘撮合推送）归属下一交易日。
    if clock >= time(20):
        anchor_day = day
        has_night = (
            _calendar_open(CALENDAR_CN_STOCK, anchor_day) is True
            and (
                _calendar_open(CALENDAR_CN_STOCK, anchor_day + timedelta(days=1)) is True
                or (anchor_day + timedelta(days=1)).weekday() >= 5
            )
        )
    elif clock < time(3, 0):
        anchor_day = day - timedelta(days=1)
        has_night = (
            _calendar_open(CALENDAR_CN_STOCK, anchor_day) is True
            and (_calendar_open(CALENDAR_CN_STOCK, day) is True or day.weekday() == 5)
        )
    else:
        return day
    if not has_night:
        return day
    try:
        return get_next_trading_day(CALENDAR_CN_STOCK, anchor_day)
    except ValueError:
        return day


def _number(value: Any, field: str) -> float:
    if value is None or value == "" or isinstance(value, bool):
        raise MarketQuoteFetchError(f"missing numeric quote field {field}")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise MarketQuoteFetchError(f"invalid numeric quote field {field}") from exc
    if not math.isfinite(number):
        raise MarketQuoteFetchError(f"invalid numeric quote field {field}")
    return number


def _calendar_open(calendar: str, current_date: date) -> bool | None:
    try:
        return is_trading_day(calendar, current_date)
    except ValueError:
        return None


def _calendar_close_time(calendar: str, current_date: date) -> MarketCloseTime | None:
    try:
        return get_market_close_time(calendar, current_date)
    except ValueError:
        return None


SESSION_LABEL_CLOSE_TIME_UNVERIFIED = "收盘时间待核实"


def _equity_session(
    clock: time,
    close_info: MarketCloseTime | None,
    *,
    morning_open: time,
    morning_close: time | None = None,
    afternoon_open: time | None = None,
) -> tuple[str, str]:
    if close_info is None:
        return "unknown", "日历待更新"
    if not close_info.is_trading_day:
        return "closed", "休市"
    close_at = close_info.close_time
    if close_at is None:
        return "closed", "已收盘"
    if morning_close is not None and afternoon_open is not None:
        if close_at <= morning_close:
            if morning_open <= clock < close_at:
                return "trading", "交易中"
        else:
            if morning_open <= clock < morning_close or afternoon_open <= clock < close_at:
                return "trading", "交易中"
            if morning_close <= clock < afternoon_open:
                return "break", "午间休市"
    else:
        if morning_open <= clock < close_at:
            return "trading", "交易中"
    if close_info.status == CLOSE_STATUS_UNVERIFIED and clock >= close_at:
        if close_info.regular_close_time is None or clock < close_info.regular_close_time:
            return "unknown", SESSION_LABEL_CLOSE_TIME_UNVERIFIED
    return "closed", "已收盘"


def _gold_night_session(local: datetime) -> tuple[str, str] | None:
    """SGE night session is 20:00-02:30.

    Friday night continues to Saturday 02:30. There is no night session on the
    calendar evening before a weekday public holiday. Returns None when the
    clock is outside night hours.
    """
    clock = local.time()
    today = local.date()
    if clock >= time(20):
        today_open = _calendar_open(CALENDAR_CN_STOCK, today)
        if today_open is None:
            return "unknown", "日历待更新"
        if not today_open:
            return None
        tomorrow = today + timedelta(days=1)
        tomorrow_open = _calendar_open(CALENDAR_CN_STOCK, tomorrow)
        if tomorrow_open is None:
            return "unknown", "日历待更新"
        if tomorrow_open or tomorrow.weekday() >= 5:
            return "trading", "夜盘交易中"
        return "closed", "已收盘"
    if time(0) <= clock < time(2, 30):
        yesterday_open = _calendar_open(CALENDAR_CN_STOCK, today - timedelta(days=1))
        if yesterday_open is None:
            return "unknown", "日历待更新"
        if not yesterday_open:
            return None
        today_open = _calendar_open(CALENDAR_CN_STOCK, today)
        if today_open is None:
            return "unknown", "日历待更新"
        if today_open or today.weekday() == 5:
            return "trading", "夜盘交易中"
        return None
    return None


def market_session(symbol: str, now: datetime | None = None) -> tuple[str, str]:
    current = now or datetime.now(timezone.utc)
    if symbol in US_EQUITY_SYMBOLS:
        local = current.astimezone(ZoneInfo("America/New_York"))
        return _equity_session(
            local.time(),
            _calendar_close_time(CALENDAR_US_STOCK, local.date()),
            morning_open=time(9, 30),
        )

    local = current.astimezone(ZoneInfo("Asia/Shanghai"))
    if symbol in CN_EQUITY_SYMBOLS:
        return _equity_session(
            local.time(),
            _calendar_close_time(CALENDAR_CN_STOCK, local.date()),
            morning_open=time(9, 30),
            morning_close=time(11, 30),
            afternoon_open=time(13),
        )

    if symbol in HK_EQUITY_SYMBOLS:
        return _equity_session(
            local.time(),
            _calendar_close_time(CALENDAR_HK_STOCK, local.date()),
            morning_open=time(9, 30),
            morning_close=time(12),
            afternoon_open=time(13),
        )

    if symbol in FX_PARITY_SYMBOLS:
        open_day = _calendar_open(CALENDAR_CN_STOCK, local.date())
        if open_day is None:
            return "unknown", "日历待更新"
        if not open_day:
            return "closed", "休市"
        return ("closed", "09:15 中间价") if local.time() >= time(9, 15) else ("closed", "待09:15公布")

    if symbol in FX_OFFSHORE_SYMBOLS:
        wd = local.weekday()
        clock = local.time()
        if wd == 6 or (wd == 5 and clock >= time(5)) or (wd == 0 and clock < time(6)):
            return "closed", "周末休市"
        return "trading", "离岸交易中"

    if symbol == "CSI_AGG_BOND":
        open_day = _calendar_open(CALENDAR_CN_STOCK, local.date())
        if open_day is None:
            return "unknown", "日历待更新"
        return "closed", "日终收盘"

    if symbol in CN_BOND_YIELD_SYMBOLS:
        open_day = _calendar_open(CALENDAR_CN_INTERBANK, local.date())
        if open_day is None:
            return "unknown", "日历待更新"
        if not open_day:
            return "closed", "休市"
        if time(9, 30) <= local.time() < time(17):
            return "trading", "交易中"
        return "closed", "已收盘"

    if symbol != "AU9999":
        return "unknown", "状态未知"
    night = _gold_night_session(local)
    if night is not None:
        return night
    open_day = _calendar_open(CALENDAR_CN_STOCK, local.date())
    if open_day is None:
        return "unknown", "日历待更新"
    if open_day and (
        time(9) <= local.time() < time(11, 30)
        or time(13, 30) <= local.time() < time(15, 30)
    ):
        return "trading", "交易中"
    if open_day and time(11, 30) <= local.time() < time(13, 30):
        return "break", "午间休市"
    return "closed", "已收盘" if open_day else "休市"


def _stale_reason(
    spec: MarketQuoteSpec,
    row: Mapping[str, Any],
    session_status: str,
    current: datetime,
) -> str | None:
    if spec.quote_cadence == "daily_fixing":
        local = current.astimezone(ZoneInfo("Asia/Shanghai"))
        open_day = _calendar_open(CALENDAR_CN_STOCK, local.date())
        if open_day and local.time() >= time(9, 30):
            trade_date = str(row.get("trade_date") or "").strip()[:10]
            if not trade_date or trade_date < local.date().isoformat():
                return "今日 09:15 中间价尚未更新"
        return None
    if spec.quote_cadence == "eod":
        local = current.astimezone(ZoneInfo("Asia/Shanghai"))
        try:
            expected_prev = get_previous_trading_day(CALENDAR_CN_STOCK, local.date())
        except ValueError:
            return None
        trade_date = str(row.get("trade_date") or "").strip()[:10]
        if not trade_date or trade_date < expected_prev.isoformat():
            return f"日终收盘数据滞后于 {expected_prev.isoformat()}"
        return None
    if spec.symbol in CN_BOND_YIELD_SYMBOLS:
        local = current.astimezone(ZoneInfo("Asia/Shanghai"))
        if session_status == "trading":
            # 后台 15 分钟采集槽 + 公开曲线约 10 分钟延迟，09:45 前暂不误报延迟，盘中容差 30 分钟。
            if local.time() >= time(9, 45):
                quoted_at = _datetime_or_none(row.get("quoted_at"))
                if quoted_at is None or current.astimezone(timezone.utc) - quoted_at.astimezone(timezone.utc) > timedelta(minutes=30):
                    return "收益率曲线超过 30 分钟未更新"
            return None
        if session_status == "closed":
            try:
                expected = get_latest_trading_day(
                    CALENDAR_CN_INTERBANK,
                    local.date(),
                    include_today=local.time() >= time(17),
                )
            except ValueError:
                return None
            trade_date = str(row.get("trade_date") or "").strip()[:10]
            if not trade_date or trade_date < expected.isoformat():
                return f"报价日早于最近交易日 {expected.isoformat()}"
            # 收盘后校验报价时刻是否已推进至 17:00 尾盘附近（16:45 起），防止盘中旧快照收盘后洗白。
            quoted_at = _datetime_or_none(row.get("quoted_at"))
            quoted_local = quoted_at.astimezone(ZoneInfo("Asia/Shanghai")) if quoted_at is not None else None
            if (
                quoted_local is None
                or quoted_local.date() < expected
                or (quoted_local.date() == expected and quoted_local.time() < time(16, 45))
            ):
                return "收盘收益率曲线尚未更新"
        return None
    if session_status == "trading":
        quoted_at = _datetime_or_none(row.get("quoted_at"))
        if quoted_at is None or current.astimezone(timezone.utc) - quoted_at.astimezone(timezone.utc) > timedelta(minutes=20):
            return "行情超过 20 分钟未更新"
    if session_status in {"closed", "break"}:
        if spec.symbol == "AU9999":
            local = current.astimezone(ZoneInfo("Asia/Shanghai"))
            try:
                expected = get_latest_trading_day(
                    CALENDAR_CN_STOCK,
                    local.date(),
                    include_today=session_status == "break" or local.time() >= time(15, 30),
                )
            except ValueError:
                return None
            trade_date = str(row.get("trade_date") or "").strip()[:10]
            if not trade_date or trade_date < expected.isoformat():
                return f"报价日早于最近交易日 {expected.isoformat()}"
            # 日盘 15:30 收盘后校验快照时刻，防止前一夜盘或早盘旧快照洗白成日盘收盘价；
            # 若已收到归属下一交易日的夜盘报价（trade_date > expected），直接放行。
            if session_status == "closed" and trade_date == expected.isoformat():
                quoted_at = _datetime_or_none(row.get("quoted_at"))
                quoted_local = (
                    quoted_at.astimezone(ZoneInfo("Asia/Shanghai"))
                    if quoted_at is not None
                    else None
                )
                if (
                    quoted_local is None
                    or quoted_local.date() < expected
                    or (quoted_local.date() == expected and quoted_local.time() < time(15, 15))
                ):
                    return "收盘报价尚未更新"
            return None
        if spec.symbol in CN_EQUITY_SYMBOLS:
            calendar = CALENDAR_CN_STOCK
        elif spec.symbol in HK_EQUITY_SYMBOLS:
            calendar = CALENDAR_HK_STOCK
        elif spec.symbol in US_EQUITY_SYMBOLS:
            calendar = CALENDAR_US_STOCK
        else:
            return None
        local = current.astimezone(ZoneInfo(spec.timezone_name))
        close_info = _calendar_close_time(calendar, local.date())
        if close_info is None:
            return None
        close_at = (
            close_info.regular_close_time
            if close_info.status == CLOSE_STATUS_UNVERIFIED
            else close_info.close_time
        )
        try:
            expected = get_latest_trading_day(
                calendar, local.date(),
                include_today=session_status == "break" or (close_at is not None and local.time() >= close_at),
            )
        except ValueError:
            return None
        trade_date = str(row.get("trade_date") or "").strip()[:10]
        if trade_date < expected.isoformat():
            return f"报价日早于最近交易日 {expected.isoformat()}"
        if session_status == "closed" and trade_date == expected.isoformat():
            expected_close = _calendar_close_time(calendar, expected)
            if (
                expected_close is not None
                and expected_close.close_time is not None
                and expected_close.status != CLOSE_STATUS_UNVERIFIED
            ):
                close_cutoff = (
                    datetime.combine(expected, expected_close.close_time) - timedelta(minutes=15)
                ).time()
                quoted_at = _datetime_or_none(row.get("quoted_at"))
                quoted_local = (
                    quoted_at.astimezone(ZoneInfo(spec.timezone_name))
                    if quoted_at is not None
                    else None
                )
                if (
                    quoted_local is None
                    or quoted_local.date() < expected
                    or (quoted_local.date() == expected and quoted_local.time() < close_cutoff)
                ):
                    return "收盘报价尚未更新"
    return None


def build_market_quotes_payload(
    snapshots: Sequence[Mapping[str, Any]],
    latest_runs: Sequence[Mapping[str, Any]],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = now or datetime.now(timezone.utc)
    rows = {str(row.get("symbol") or ""): row for row in snapshots}
    latest_run = next(
        (run for run in latest_runs if str(run.get("job_type") or "") == "market_quote"),
        None,
    )
    failures = _run_failures(latest_run)
    recent_attempt = _recent_attempt(latest_run, current)
    items: list[dict[str, Any]] = []
    refresh_eligible = False
    for symbol in MARKET_QUOTE_ORDER:
        spec = MARKET_QUOTE_SPECS[symbol]
        row = rows.get(symbol)
        session_status, session_label = market_session(symbol, current)
        failure = failures.get(symbol)
        stale_msg = _stale_reason(spec, row, session_status, current) if row is not None else None
        snapshot_status = "missing" if row is None else "stale" if stale_msg else "fresh"
        if snapshot_status != "fresh" and not recent_attempt:
            refresh_eligible = True
        items.append(
            {
                "symbol": symbol,
                "name": spec.name,
                "short_name": spec.display_short_name(),
                "instrument_type": spec.instrument_type,
                "market": spec.market,
                "currency": spec.currency,
                "quote_cadence": spec.quote_cadence,
                "in_intraday_strip": spec.in_intraday_strip,
                "decimals": spec.decimals,
                "last_price": row.get("last_price") if row else None,
                "previous_close": row.get("previous_close") if row else None,
                "change_value": row.get("change_value") if row else None,
                "change_pct": row.get("change_pct") if row else None,
                "trade_date": row.get("trade_date") if row else None,
                "quoted_at": row.get("quoted_at") if row else None,
                "source": row.get("source") if row else None,
                "source_url": row.get("source_url") if row else None,
                "fetched_at": row.get("fetched_at") if row else None,
                "status": "failed" if failure else snapshot_status,
                "snapshot_status": snapshot_status,
                "session_status": session_status,
                "session_label": session_label,
                "session_reason": (
                    CLOSE_STATUS_UNVERIFIED
                    if session_label == SESSION_LABEL_CLOSE_TIME_UNVERIFIED
                    else "calendar_unknown"
                ) if session_status == "unknown" else None,
                "warning": failure or stale_msg,
            }
        )
    return {
        "schema_version": "market_quotes.v1",
        "refresh_eligible": refresh_eligible,
        "strip_symbols": list(MOBILE_STRIP_DEFAULT_ORDER),
        "items": items,
    }


def _run_failures(run: Mapping[str, Any] | None) -> dict[str, str]:
    if not run:
        return {}
    raw = run.get("evidence_json") or run.get("evidence") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    failures = raw.get("failures") if isinstance(raw, Mapping) else None
    if not isinstance(failures, Mapping):
        return {}
    return {str(symbol): str(error) for symbol, error in failures.items() if error}


def _recent_attempt(run: Mapping[str, Any] | None, now: datetime) -> bool:
    completed = _datetime_or_none(run.get("completed_at")) if run else None
    if completed is None:
        return False
    return now.astimezone(timezone.utc) - completed.astimezone(timezone.utc) <= timedelta(minutes=5)


def _datetime_or_none(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text or len(text) <= 10:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.astimezone()
