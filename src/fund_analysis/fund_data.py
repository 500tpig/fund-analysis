from __future__ import annotations

import json
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import TYPE_CHECKING, Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .trading_calendar import (
    CALENDAR_CN_STOCK,
    get_latest_trading_day,
    get_previous_trading_day,
    is_trading_day,
)


if TYPE_CHECKING:
    from .history_cache import HistoryCache


EASTMONEY_SOURCE_NAME = "eastmoney_fundmobapi"
EASTMONEY_BASIC_URL = "https://fundmobapi.eastmoney.com/FundMNewApi/FundMNNBasicInformation"
EASTMONEY_CORE_SOURCE_NAME = "eastmoney_fund_core_diy"
EASTMONEY_CORE_URL = "https://fundcomapi.eastmoney.com/mm/newCore/FundCoreDiyNew"
TIANTIAN_VALUATION_SOURCE_NAME = "tiantian_fund_valuation_last"
TIANTIAN_VALUATION_URL = (
    "https://fundcomapi.tiantianfunds.com/mm/newCore/FundValuationLast"
)
CDB_CURVE_FUND_CODE = "021011"
CDB_CURVE_ESTIMATE_SOURCE = "cfets_cdb_curve_estimate"
CDB_CURVE_URL = "https://www.chinamoney.com.cn/ags/ms/cm-u-bk-currency/RtimeYldCurv"
CDB_CURVE_ESTIMATE_ENV = "FUND_ANALYSIS_CDB_CURVE_ESTIMATE"
DOMESTIC_DATED_ESTIMATE_SOURCES = frozenset({
    EASTMONEY_CORE_SOURCE_NAME, TIANTIAN_VALUATION_SOURCE_NAME, CDB_CURVE_ESTIMATE_SOURCE,
})
EASTMONEY_VALUATION_URL = (
    "https://fundcomapi.eastmoney.com/mm/newCore/FundValuationLast"
)
SINA_ESTIMATE_SOURCE_NAME = "sina_fund_estimate"
SINA_ESTIMATE_URL = (
    "https://stock.finance.sina.com.cn/fundInfo/api/openapi.php/"
    "FdFundService.getEstimateNetworthPic"
)
SINA_ESTIMATE_WARNING = "新浪估值基于公开披露持仓计算，可能滞后于基金实际调仓，仅供参考。"
# 新浪分钟点有两组「估值净值 / 涨跌幅」：pre_nav 与 nav_pct、pre_nav2 与 nav2_pct，
# 两组都以 worth（最新官方净值）为基准且各自自洽。接口未公开字段含义，这里固定使用
# 第一组，不跨组拼接；第二组只留档。
SINA_NAV_KEY = "pre_nav"
SINA_RETURN_KEY = "nav_pct"
SINA_POINT_KEYS = (
    "symbol", "pre_nav", "nav_pct", "pre_nav2", "nav2_pct",
    "pre_date", "min_time", "growthrate", "growthrate2",
)
EASTMONEY_HISTORY_URL = "https://api.fund.eastmoney.com/f10/lsjz"
EASTMONEY_PING_URL_TEMPLATE = "https://fund.eastmoney.com/pingzhongdata/{code}.js"
EASTMONEY_INDEX_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
EASTMONEY_FUND_SEARCH_URL = (
    "https://fundsuggest.eastmoney.com/FundSearch/api/FundSearchAPI.ashx"
)
# pingzhongdata 的 Data_ACWorthTrend 时间戳是北京时间零点，不是 UTC 零点。
CHINA_TZ = timezone(timedelta(hours=8))
SINA_INDEX_KLINE_URL = (
    "https://quotes.sina.cn/cn/api/openapi.php/CN_MarketDataService.getKLineData"
)
SGE_DAILY_KLINE_URL = "https://www.sge.com.cn/graph/Dailyhq"
CSINDEX_DAILY_PERF_URL = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
TENCENT_CN_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
TENCENT_US_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/usfqkline/get"
TENCENT_HK_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/hkfqkline/get"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class PerformanceBenchmark:
    code: str
    name: str
    eastmoney_secid: str
    sina_symbol: str


PERFORMANCE_BENCHMARKS: dict[str, PerformanceBenchmark] = {
    "000300": PerformanceBenchmark("000300", "沪深300", "1.000300", "sh000300"),
    "399006": PerformanceBenchmark("399006", "创业板指", "0.399006", "sz399006"),
    "000001": PerformanceBenchmark("000001", "上证指数", "1.000001", "sh000001"),
    "399001": PerformanceBenchmark("399001", "深证成指", "0.399001", "sz399001"),
    "000012": PerformanceBenchmark("000012", "国债指数", "1.000012", "sh000012"),
    "000827": PerformanceBenchmark("000827", "中证环保", "1.000827", "sh000827"),
    "NDX": PerformanceBenchmark("NDX", "纳斯达克100", "100.NDX100", ""),
    "HSI": PerformanceBenchmark("HSI", "恒生指数", "100.HSI", ""),
    "931637": PerformanceBenchmark("931637", "港股通互联网", "2.931637", ""),
    "931582": PerformanceBenchmark("931582", "中证数字经济", "2.931582", ""),
    "H30269": PerformanceBenchmark("H30269", "中证红利低波", "2.H30269", ""),
    "399986": PerformanceBenchmark("399986", "中证银行", "0.399986", "sz399986"),
    "AU9999": PerformanceBenchmark("AU9999", "黄金9999", "118.AU9999", ""),
}
DEFAULT_PERFORMANCE_BENCHMARK = "000300"

@dataclass(frozen=True)
class MarketHistorySpec:
    code: str
    name: str
    eastmoney_secid: str = ""
    sina_symbol: str = ""
    sge_instid: str = ""
    csindex_code: str = ""
    tencent_endpoint: str = ""
    tencent_symbol: str = ""


MARKET_HISTORY_SPECS: dict[str, MarketHistorySpec] = {
    "AU9999": MarketHistorySpec("AU9999", "黄金 9999", eastmoney_secid="118.AU9999", sge_instid="Au99.99"),
    "NDX": MarketHistorySpec("NDX", "纳斯达克 100", eastmoney_secid="100.NDX100", tencent_endpoint=TENCENT_US_KLINE_URL, tencent_symbol="us.NDX"),
    "SPX": MarketHistorySpec("SPX", "标普 500", eastmoney_secid="100.SPX", tencent_endpoint=TENCENT_US_KLINE_URL, tencent_symbol="us.INX"),
    "CSI_HKC_INTERNET": MarketHistorySpec("CSI_HKC_INTERNET", "港股通互联网", eastmoney_secid="2.931637", csindex_code="931637"),
    "HSI": MarketHistorySpec("HSI", "恒生指数", eastmoney_secid="100.HSI", tencent_endpoint=TENCENT_HK_KLINE_URL, tencent_symbol="hkHSI"),
    "CSI_ALL_SHARE": MarketHistorySpec("CSI_ALL_SHARE", "中证全指", eastmoney_secid="1.000985", sina_symbol="sh000985", csindex_code="000985", tencent_endpoint=TENCENT_CN_KLINE_URL, tencent_symbol="sh000985"),
    "CSI300": MarketHistorySpec("CSI300", "沪深 300", eastmoney_secid="1.000300", sina_symbol="sh000300", csindex_code="000300", tencent_endpoint=TENCENT_CN_KLINE_URL, tencent_symbol="sh000300"),
    "CSI_DIGITAL_ECON": MarketHistorySpec("CSI_DIGITAL_ECON", "中证数字经济", eastmoney_secid="2.931582", csindex_code="931582"),
    "CSI_DIV_LOW_VOL": MarketHistorySpec("CSI_DIV_LOW_VOL", "中证红利低波", eastmoney_secid="2.H30269", csindex_code="H30269"),
    "CSI_BANKS": MarketHistorySpec("CSI_BANKS", "中证银行", eastmoney_secid="0.399986", sina_symbol="sz399986", csindex_code="399986", tencent_endpoint=TENCENT_CN_KLINE_URL, tencent_symbol="sz399986"),
    "CSI_AGG_BOND": MarketHistorySpec("CSI_AGG_BOND", "中证综合债", csindex_code="H11009"),
}

JsonGetter = Callable[[str, Mapping[str, str]], Mapping[str, Any]]
TextGetter = Callable[[str, Mapping[str, str]], str]


class FundDataFetchError(RuntimeError):
    """Raised when public fund data cannot be fetched or parsed."""


@dataclass(frozen=True)
class FundSearchHit:
    code: str
    name: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "name": self.name}


@dataclass(frozen=True)
class FundMarketData:
    code: str
    name: str | None
    nav_date: str | None
    latest_nav: float | None
    daily_return_pct: float | None
    source: str
    source_urls: list[str]
    fetched_at: str
    warnings: list[dict[str, str]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "nav_date": self.nav_date,
            "latest_nav": self.latest_nav,
            "daily_return_pct": self.daily_return_pct,
            "source": self.source,
            "source_urls": list(self.source_urls),
            "fetched_at": self.fetched_at,
            "warnings": [dict(item) for item in self.warnings],
        }


@dataclass(frozen=True)
class FundIntradayEstimate:
    code: str
    name: str | None
    previous_nav: float | None
    previous_nav_date: str | None
    estimated_nav: float
    estimated_return_pct: float
    estimated_at: str
    source: str
    source_url: str
    fetched_at: str
    status: str
    warnings: list[dict[str, str]]
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "previous_nav": self.previous_nav,
            "previous_nav_date": self.previous_nav_date,
            "estimated_nav": self.estimated_nav,
            "estimated_return_pct": self.estimated_return_pct,
            "estimated_at": self.estimated_at,
            "source": self.source,
            "source_url": self.source_url,
            "fetched_at": self.fetched_at,
            "status": self.status,
            "warnings": [dict(item) for item in self.warnings],
            "payload": dict(self.payload),
        }


@dataclass(frozen=True)
class FundEstimateBatch:
    estimates: dict[str, FundIntradayEstimate]
    failures: dict[str, str]
    evidence: dict[str, Any]


class EastmoneyFundDataProvider:
    """Fetch the latest official NAV snapshot with one lightweight request."""

    name = EASTMONEY_SOURCE_NAME

    def __init__(self, timeout: float = 8.0, json_getter: JsonGetter | None = None) -> None:
        self.timeout = timeout
        self._json_getter = json_getter

    def fetch(self, code: str) -> FundMarketData:
        return self.fetch_without_quarterly_holdings(code)

    def fetch_unit_nav_history(self, code: str, start: str, end: str) -> list[dict[str, Any]]:
        """按日期完整读取单位净值及分红证据，不使用曲线的累计净值。"""
        from .holding_nav import validate_nav_rows

        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            payload = FundCurveProvider(timeout=self.timeout, json_getter=self._json_getter)._get_json(
                EASTMONEY_HISTORY_URL,
                {"fundCode": code, "startDate": start, "endDate": end,
                 "pageIndex": str(page), "pageSize": "100"},
                "https://fundf10.eastmoney.com/",
            )
            data = payload.get("Data")
            batch = data.get("LSJZList") if isinstance(data, Mapping) else None
            if payload.get("ErrCode") != 0 or not isinstance(batch, list):
                raise FundDataFetchError(f"{code}: 无效官方历史净值响应")
            total = int(payload["TotalCount"])
            if total < 0 or (not batch and len(rows) < total):
                raise FundDataFetchError(f"{code}: 官方历史净值分页不完整")
            rows.extend(batch)
            if len(rows) >= total:
                if len(rows) != total:
                    raise FundDataFetchError(f"{code}: 官方历史净值条数冲突")
                break
            page += 1
        result = validate_nav_rows(rows)
        if any(not start <= row["FSRQ"] <= end for row in result):
            raise FundDataFetchError(f"{code}: 官方历史净值超出请求区间")
        return result

    def fetch_without_quarterly_holdings(self, code: str) -> FundMarketData:
        normalized = code.strip()
        if not normalized:
            raise FundDataFetchError("fund code must not be empty")
        payload = self._get_json(EASTMONEY_BASIC_URL, _eastmoney_basic_params(normalized))
        data = payload.get("Datas")
        if isinstance(data, list):
            data = data[0] if data else None
        if not isinstance(data, Mapping) or not data:
            raise FundDataFetchError(f"{normalized}: missing basic fund data")
        return FundMarketData(
            code=str(data.get("FCODE") or normalized),
            name=_text_or_none(data.get("SHORTNAME")),
            nav_date=_text_or_none(data.get("FSRQ")),
            latest_nav=_float_or_none(data.get("DWJZ")),
            daily_return_pct=_float_or_none(data.get("RZDF")),
            source=EASTMONEY_SOURCE_NAME,
            source_urls=[EASTMONEY_BASIC_URL],
            fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            warnings=[],
        )

    def _get_json(self, url: str, params: Mapping[str, str]) -> Mapping[str, Any]:
        if self._json_getter is not None:
            return self._json_getter(url, params)
        request = Request(
            f"{url}?{urlencode(params)}",
            headers={"User-Agent": "fund-valuation/0.1", "Accept": "application/json"},
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise FundDataFetchError(f"failed to fetch {url}: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise FundDataFetchError(f"unexpected JSON payload from {url}")
        return payload


def search_public_funds(
    keyword: str,
    limit: int = 8,
    *,
    timeout: float = 8.0,
    json_getter: JsonGetter | None = None,
) -> list[FundSearchHit]:
    """Search official fund code and name via Eastmoney FundSearchAPI."""
    key = keyword.strip()
    if not key:
        return []
    size = max(1, min(int(limit or 8), 20))
    params = {"m": "1", "key": key}
    if json_getter is not None:
        try:
            payload = json_getter(EASTMONEY_FUND_SEARCH_URL, params)
        except Exception as exc:
            raise FundDataFetchError(
                f"failed to fetch {EASTMONEY_FUND_SEARCH_URL}: {exc}"
            ) from exc
    else:
        request = Request(
            f"{EASTMONEY_FUND_SEARCH_URL}?{urlencode(params)}",
            headers={
                "User-Agent": BROWSER_USER_AGENT,
                "Accept": "application/json",
                "Referer": "https://fund.eastmoney.com/",
            },
        )
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise FundDataFetchError(
                f"failed to fetch {EASTMONEY_FUND_SEARCH_URL}: {exc}"
            ) from exc
    if not isinstance(payload, Mapping):
        raise FundDataFetchError(
            f"unexpected JSON payload from {EASTMONEY_FUND_SEARCH_URL}"
        )
    datas = payload.get("Datas")
    if not isinstance(datas, list):
        raise FundDataFetchError(
            f"unexpected fund search payload from {EASTMONEY_FUND_SEARCH_URL}"
        )
    hits: list[FundSearchHit] = []
    seen: set[str] = set()
    for row in datas:
        if not isinstance(row, Mapping):
            continue
        code = re.sub(r"\D", "", str(row.get("CODE") or "").strip())
        name = str(row.get("NAME") or "").strip()
        if len(code) != 6 or not name or code in seen:
            continue
        seen.add(code)
        hits.append(FundSearchHit(code=code, name=name))
        if len(hits) >= size:
            break
    return hits


class CompositeFundEstimateProvider:
    """Fetch current intraday estimates in one batch, then fill gaps with Sina."""

    name = "fund_intraday_composite"

    def __init__(
        self,
        batch_timeout: float = 6.0,
        sina_timeout: float = 5.0,
        json_getter: JsonGetter | None = None,
        today: date | None = None,
    ) -> None:
        self.batch_timeout = batch_timeout
        self.sina_timeout = sina_timeout
        self._json_getter = json_getter
        self._today = today

    def fetch_many(self, codes: list[str]) -> FundEstimateBatch:
        normalized_codes = list(dict.fromkeys(code.strip() for code in codes if code.strip()))
        successes = {
            EASTMONEY_CORE_SOURCE_NAME: [],
            TIANTIAN_VALUATION_SOURCE_NAME: [],
            SINA_ESTIMATE_SOURCE_NAME: [],
        }
        evidence: dict[str, Any] = {
            "primary_source": EASTMONEY_CORE_SOURCE_NAME,
            "core_hard_failed": False,
            "success_codes_by_source": successes,
            "failed_codes": [],
        }
        if not normalized_codes:
            return FundEstimateBatch({}, {}, evidence)

        today = self._today or date.today()
        estimates: dict[str, FundIntradayEstimate] = {}
        missing_reasons: dict[str, list[str]] = {code: [] for code in normalized_codes}
        params = _core_params(normalized_codes)
        try:
            core_payload = self._get_json(EASTMONEY_CORE_URL, params, self.batch_timeout)
            core_rows = _batch_rows(core_payload, "Core", require_non_empty=True)
        except FundDataFetchError as exc:
            evidence["core_hard_failed"] = True
            for code in normalized_codes:
                missing_reasons[code].append(f"Core 整体失败：{exc}")
            self._fill_from_valuation(
                normalized_codes, estimates, missing_reasons, successes, today
            )
        else:
            self._fill_from_rows(
                normalized_codes,
                core_rows,
                estimates,
                missing_reasons,
                successes[EASTMONEY_CORE_SOURCE_NAME],
                source=EASTMONEY_CORE_SOURCE_NAME,
                source_url=f"{EASTMONEY_CORE_URL}?{urlencode(params)}",
                today=today,
                previous_nav_key="DWJZ",
                previous_nav_fallback="NAV",
                previous_date_key="FSRQ",
                previous_date_fallback="JZRQ",
                code_fallback="QDCODE",
            )

        target_trade_day: date | None = None
        try:
            target_trade_day = get_latest_trading_day(CALENDAR_CN_STOCK, today, include_today=True)
        except ValueError:
            target_trade_day = None

        stale_codes: list[str] = []
        if target_trade_day is not None:
            for code in normalized_codes:
                if code in estimates:
                    est_d = _date_prefix(estimates[code].estimated_at)
                    if est_d is not None and est_d < target_trade_day:
                        stale_codes.append(code)

        missing_codes = [code for code in normalized_codes if code not in estimates]
        sina_query_codes = list(dict.fromkeys(missing_codes + stale_codes))
        if sina_query_codes:
            sina_estimates: dict[str, FundIntradayEstimate] = {}
            self._fill_from_sina(
                sina_query_codes,
                sina_estimates,
                missing_reasons,
                [],
                today,
            )
            for code in sina_query_codes:
                sina_est = sina_estimates.get(code)
                if sina_est is None:
                    continue
                if code not in estimates:
                    estimates[code] = sina_est
                    successes[SINA_ESTIMATE_SOURCE_NAME].append(code)
                else:
                    existing_est = estimates[code]
                    sina_dt = parse_estimate_datetime(sina_est.estimated_at)
                    existing_dt = parse_estimate_datetime(existing_est.estimated_at)
                    if (
                        sina_dt is not None and existing_dt is not None
                        and (sina_dt.tzinfo is None) == (existing_dt.tzinfo is None)
                        and sina_dt > existing_dt
                    ):
                        estimates[code] = sina_est
                        if code in successes.get(existing_est.source, []):
                            successes[existing_est.source].remove(code)
                        successes[SINA_ESTIMATE_SOURCE_NAME].append(code)
                    else:
                        missing_reasons[code].append(
                            f"新浪估值时间（{sina_est.estimated_at}）未更新于现有估值时间（{existing_est.estimated_at}），保留原估值"
                        )
        failures = {
            code: "; ".join(missing_reasons[code]) or "所有盘中估值来源均无可用当日数据"
            for code in normalized_codes
            if code not in estimates
        }
        evidence["failed_codes"] = list(failures)
        return FundEstimateBatch(estimates, failures, evidence)

    def _fill_from_valuation(
        self,
        codes: list[str],
        estimates: dict[str, FundIntradayEstimate],
        missing_reasons: dict[str, list[str]],
        successes: dict[str, list[str]],
        today: date,
    ) -> None:
        params = _valuation_params(codes)
        try:
            try:
                payload = self._get_json(TIANTIAN_VALUATION_URL, params, self.batch_timeout)
                source_url = TIANTIAN_VALUATION_URL
            except FundDataFetchError:
                payload = self._get_json(EASTMONEY_VALUATION_URL, params, self.batch_timeout)
                source_url = EASTMONEY_VALUATION_URL
            rows = _batch_rows(payload, "FundValuationLast")
        except FundDataFetchError as exc:
            for code in codes:
                missing_reasons[code].append(f"FundValuationLast 整体失败：{exc}")
            return
        self._fill_from_rows(
            codes,
            rows,
            estimates,
            missing_reasons,
            successes[TIANTIAN_VALUATION_SOURCE_NAME],
            source=TIANTIAN_VALUATION_SOURCE_NAME,
            source_url=f"{source_url}?{urlencode(params)}",
            today=today,
            previous_nav_key="NAV",
            previous_date_key="PDATE",
        )

    @staticmethod
    def _fill_from_rows(
        codes: list[str],
        rows: list[Any],
        estimates: dict[str, FundIntradayEstimate],
        missing_reasons: dict[str, list[str]],
        success_codes: list[str],
        *,
        source: str,
        source_url: str,
        today: date,
        previous_nav_key: str,
        previous_date_key: str,
        previous_nav_fallback: str | None = None,
        previous_date_fallback: str | None = None,
        code_fallback: str | None = None,
    ) -> None:
        rows_by_code: dict[str, Mapping[str, Any]] = {}
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            code = _text_or_none(row.get("FCODE"))
            if code is None and code_fallback:
                code = _text_or_none(row.get(code_fallback))
            if code in codes:
                rows_by_code[code] = row
        for code in codes:
            if code in estimates:
                continue
            row = rows_by_code.get(code)
            if row is None:
                missing_reasons[code].append(f"{source} 未返回该基金")
                continue
            estimated_nav = _float_or_none(row.get("GSZ"))
            estimated_return_pct = _float_or_none(row.get("GSZZL"))
            estimated_at = _text_or_none(row.get("GZTIME"))
            if estimated_nav is None or estimated_return_pct is None or estimated_at is None:
                missing_reasons[code].append(f"{source} 缺少完整估值字段")
                continue
            estimate_date = _date_prefix(estimated_at)
            if estimate_date is None:
                missing_reasons[code].append(f"{source} 估值日期无效")
                continue
            if estimate_date > today:
                missing_reasons[code].append(f"{source} 估值日期异常（未来日期）")
                continue
            previous_nav = _float_or_none(row.get(previous_nav_key))
            if previous_nav is None and previous_nav_fallback:
                previous_nav = _float_or_none(row.get(previous_nav_fallback))
            previous_date = _text_or_none(row.get(previous_date_key))
            if previous_date is None and previous_date_fallback:
                previous_date = _text_or_none(row.get(previous_date_fallback))
            selected_payload = {
                key: row.get(key)
                for key in (
                    "FCODE", "QDCODE", "SHORTNAME", previous_nav_key,
                    previous_nav_fallback, previous_date_key, previous_date_fallback,
                    "GSZ", "GSZZL", "GZTIME", "PTYPE", "RZDF",
                )
                if key and key in row
            }
            status = "available" if estimate_date == today else "stale"
            estimates[code] = FundIntradayEstimate(
                code=code,
                name=_text_or_none(row.get("SHORTNAME")),
                previous_nav=previous_nav,
                previous_nav_date=previous_date,
                estimated_nav=estimated_nav,
                estimated_return_pct=estimated_return_pct,
                estimated_at=estimated_at,
                source=source,
                source_url=source_url,
                fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                status=status,
                warnings=_estimate_basis_warnings(
                    previous_nav=previous_nav,
                    previous_nav_date=previous_date,
                    estimated_nav=estimated_nav,
                    estimated_return_pct=estimated_return_pct,
                    estimated_at=estimated_at,
                    source=source,
                ),
                payload=selected_payload,
            )
            success_codes.append(code)

    def _fill_from_sina(
        self,
        codes: list[str],
        estimates: dict[str, FundIntradayEstimate],
        missing_reasons: dict[str, list[str]],
        success_codes: list[str],
        today: date,
    ) -> None:
        def fetch(code: str) -> tuple[str, FundIntradayEstimate | None, str | None]:
            params = {"symbol": code}
            try:
                payload = self._get_json(SINA_ESTIMATE_URL, params, self.sina_timeout)
                item = _parse_sina_estimate(
                    code,
                    payload,
                    f"{SINA_ESTIMATE_URL}?{urlencode(params)}",
                    today=today,
                )
                return code, item, None
            except FundDataFetchError as exc:
                return code, None, str(exc)

        with ThreadPoolExecutor(max_workers=min(4, len(codes))) as executor:
            for code, item, error in executor.map(fetch, codes):
                if item is not None:
                    estimates[code] = item
                    success_codes.append(code)
                else:
                    missing_reasons[code].append(f"新浪估值失败：{error}")

    def _get_json(
        self,
        url: str,
        params: Mapping[str, str],
        timeout: float,
    ) -> Mapping[str, Any]:
        if self._json_getter is not None:
            try:
                payload = self._json_getter(url, params)
            except Exception as exc:
                raise FundDataFetchError(f"failed to fetch {url}: {exc}") from exc
        else:
            request = Request(
                f"{url}?{urlencode(params)}",
                headers={
                    "User-Agent": "fund-valuation/0.1",
                    "Accept": "application/json",
                    "Referer": "https://fund.eastmoney.com/",
                },
            )
            try:
                with urlopen(request, timeout=timeout) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                raise FundDataFetchError(f"failed to fetch {url}: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise FundDataFetchError(f"unexpected JSON payload from {url}")
        return payload


def cdb_curve_estimate_enabled() -> bool:
    # 021011 曲线估算与报零过滤尚未确认上线；未设为 1 时保持常规估值源原样。
    return os.environ.get(CDB_CURVE_ESTIMATE_ENV, "").strip() == "1"


def is_cdb_carry_forward(code: str, quote: Mapping[str, Any]) -> bool:
    # 东财和天天基金的 021011 前值报零样本见 valuation-sampling-20261202。
    return (
        code == CDB_CURVE_FUND_CODE
        and quote.get("source") in (EASTMONEY_CORE_SOURCE_NAME, TIANTIAN_VALUATION_SOURCE_NAME)
        and quote.get("estimated_return_pct") == 0
        and quote.get("estimated_nav") is not None
        and (
            quote.get("estimated_nav") == quote.get("previous_nav")
            or (
                (quote_date := _date_prefix(str(quote.get("estimated_at") or ""))) is not None
                and quote_date == _date_prefix(str(quote.get("previous_nav_date") or ""))
            )
        )
    )


def cdb_curve_is_current(estimated_at: str, as_of: datetime) -> bool:
    stamp = parse_estimate_datetime(estimated_at)
    if stamp is None or stamp.tzinfo is None:
        return False
    stamp, now = stamp.astimezone(CHINA_TZ), as_of.astimezone(CHINA_TZ)
    last_release = datetime.combine(now.date(), time(17, 10), CHINA_TZ)
    # 公开行情实测晚约 10 分钟。再容许两次 5 分钟采集，收盘后保留尾盘点。
    return (
        stamp.date() == now.date()
        and time(9, 30) <= stamp.time() <= time(17)
        and stamp <= now
        and min(now, last_release) - stamp <= timedelta(minutes=20)
    )


def _fetch_cdb_7y(day: str, clock: str, *, timeout: float) -> tuple[str, str, float]:
    params = {"lang": "CN", "bondType": "230101", "qttndate": day, "qttntime": clock}
    url = f"{CDB_CURVE_URL}?{urlencode(params)}"
    try:
        with urlopen(Request(url, headers={"Accept": "application/json"}), timeout=timeout) as response:
            data = json.load(response)["data"]
        # 页面曲线数组的第 4 列为标准期限，第 7 列为插值后的均值收益率（%）。
        yield_pct = next(
            value for row in data["data"]
            if isinstance(row, list) and len(row) > 6 and str(row[3]) in {"7", "7.0"}
            and (value := _float_or_none(row[6])) is not None
        )
        return str(data["date"]), str(data["time"]), yield_pct
    except (OSError, ValueError, TypeError, KeyError, StopIteration) as exc:
        raise FundDataFetchError("中国货币网未返回可用的 7 年期国开债收益率") from exc


def fetch_cdb_curve_estimate(
    official: FundMarketData, *, as_of: datetime, timeout: float = 6.0,
) -> FundIntradayEstimate | None:
    now = as_of.astimezone(CHINA_TZ)
    today = now.date()
    try:
        if not is_trading_day(CALENDAR_CN_STOCK, today) or now.time() < time(9, 30):
            return None
        previous_day = get_previous_trading_day(CALENDAR_CN_STOCK, today).isoformat()
    except ValueError:
        return None
    nav = official.latest_nav
    if official.code != CDB_CURVE_FUND_CODE or official.nav_date != previous_day or nav is None or nav <= 0:
        return None

    curve_day, curve_time, yield_pct = _fetch_cdb_7y("", "", timeout=timeout)
    estimated_at = f"{curve_day}T{curve_time}+08:00"
    if not cdb_curve_is_current(estimated_at, now):
        return None
    baseline_time = "16:59"
    base_day, base_time, previous_yield_pct = _fetch_cdb_7y(previous_day, baseline_time, timeout=timeout)
    if (base_day, base_time) != (previous_day, baseline_time):
        return None

    duration = 6
    rate_pct = round(duration * (previous_yield_pct - yield_pct), 4)
    return FundIntradayEstimate(
        code=official.code, name=official.name, previous_nav=nav, previous_nav_date=previous_day,
        estimated_nav=round(nav * (1 + rate_pct / 100), 8), estimated_return_pct=rate_pct,
        estimated_at=estimated_at, source=CDB_CURVE_ESTIMATE_SOURCE, source_url=CDB_CURVE_URL,
        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), status="available",
        warnings=[], payload={
            "tenor_years": 7, "assumed_duration_years": duration, "yield_pct": yield_pct,
            "previous_yield_pct": previous_yield_pct, "previous_curve_time": base_time,
        },
    )


@dataclass
class DailySeries:
    points: list[tuple[str, float]]
    source: str
    basis: str = "close"
    warnings: list[str] = field(default_factory=list)


class FundCurveProvider:
    """Only public daily series can use the optional cache."""

    _PERIOD_DAYS = {"1m": 31, "3m": 93, "6m": 186, "1y": 366, "3y": 1096}

    def __init__(
        self,
        timeout: float = 8.0,
        json_getter: JsonGetter | None = None,
        text_getter: TextGetter | None = None,
        today: date | None = None,
        cache: HistoryCache | None = None,
    ) -> None:
        self.timeout = timeout
        self._json_getter = json_getter
        self._text_getter = text_getter
        self._today = today
        self._cache = cache

    def _daily(
        self, key: str, start: date, end: date, fetch: Callable[[date, date], DailySeries],
    ) -> DailySeries:
        if self._cache is not None:
            return self._cache.load(key, start, end, fetch)
        series = fetch(start, end)
        if not series.points:
            raise FundDataFetchError(f"{key}: missing historical data")
        return series

    def _fund_series(self, code: str, start: date, end: date) -> DailySeries:
        try:
            points = self._fetch_ping_history(code, start, end)
            return DailySeries(points, "eastmoney_pingzhongdata", "accumulated_nav")
        except FundDataFetchError as exc:
            points, basis, warnings = self._fetch_lsjz(code, start, end)
            return DailySeries(points, "eastmoney_lsjz", basis,
                               [f"页面走势数据不可用，已使用官方净值表：{exc}", *warnings])

    def _benchmark_series(self, spec: PerformanceBenchmark, start: date, end: date) -> DailySeries:
        try:
            return DailySeries(self._fetch_index_kline(spec, start, end), "eastmoney_index_kline")
        except FundDataFetchError as eastmoney_error:
            try:
                return DailySeries(self._fetch_sina_index(spec, start, end), "sina_index_kline")
            except FundDataFetchError as sina_error:
                raise FundDataFetchError(f"{eastmoney_error}; {sina_error}") from sina_error

    def _market_series(self, spec: MarketHistorySpec, start: date, end: date) -> DailySeries:
        return self._daily(
            "index:" + (spec.eastmoney_secid or spec.code), start, end,
            lambda first, last: DailySeries(*self._fetch_market_series(spec, first, last)),
        )

    def fetch_performance(
        self,
        code: str,
        period: str,
        benchmark: str = "",
    ) -> dict[str, Any]:
        normalized = code.strip()
        if not normalized:
            raise ValueError("fund code must not be empty")
        if period not in self._PERIOD_DAYS:
            raise ValueError(f"unsupported performance range: {period}")
        benchmark_key = (benchmark or "").strip()
        spec = None
        if benchmark_key:
            spec = PERFORMANCE_BENCHMARKS.get(benchmark_key)
            if spec is None:
                raise ValueError(f"unsupported performance benchmark: {benchmark}")
        end_date = self._today or datetime.now(CHINA_TZ).date()
        start_date = end_date - timedelta(days=self._PERIOD_DAYS[period])
        series = self._daily(
            "fund:" + normalized, start_date, end_date,
            lambda start, end: self._fund_series(normalized, start, end),
        )
        history, source, nav_basis = series.points, series.source, series.basis
        warnings = list(series.warnings)
        benchmark_payload: dict[str, Any] | None = None
        if spec is not None:
            try:
                benchmark_series = self._daily(
                    "index:" + spec.eastmoney_secid, start_date, end_date,
                    lambda start, end: self._benchmark_series(spec, start, end),
                )
                benchmark_history, benchmark_source = benchmark_series.points, benchmark_series.source
                warnings.extend(f"{spec.name}基准{message}" for message in benchmark_series.warnings)
            except FundDataFetchError as exc:
                warnings.append(f"{spec.name}基准暂不可用：{exc}")
                benchmark_history = []
            if benchmark_history:
                # 只对齐区间首尾。区间内各市场的休市日不补点，也不删另一条线的观测。
                index_by_date = dict(benchmark_history)
                common_dates = [day for day, _ in history if day in index_by_date]
                if len(common_dates) >= 2:
                    first, last = common_dates[0], common_dates[-1]
                    history = [point for point in history if first <= point[0] <= last]
                    benchmark_points = sorted(
                        (day, value) for day, value in index_by_date.items() if first <= day <= last
                    )
                    benchmark_payload = {
                        "code": spec.code,
                        "name": spec.name,
                        "source": benchmark_source,
                        "points": _normalized_curve(benchmark_points),
                    }
                else:
                    warnings.append(f"与{spec.name}的共同交易日不足两个，无法比较区间收益")
        return {
            "code": normalized,
            "range": period,
            "source": source,
            "nav_basis": nav_basis,
            "start_date": history[0][0],
            "end_date": history[-1][0],
            "points": _normalized_curve(history),
            "benchmark": benchmark_payload,
            "warnings": warnings,
        }

    def fetch_market_history(
        self,
        symbol: str,
        period: str,
        compare: str = "",
    ) -> dict[str, Any]:
        symbol_key = (symbol or "").strip().upper()
        spec = MARKET_HISTORY_SPECS.get(symbol_key)
        if spec is None:
            raise ValueError(f"unsupported market history symbol: {symbol}")
        if period not in self._PERIOD_DAYS:
            raise ValueError(f"unsupported market history range: {period}")

        compare_key = (compare or "").strip().upper()
        compare_spec = None
        if compare_key and compare_key != symbol_key:
            compare_spec = MARKET_HISTORY_SPECS.get(compare_key)
            if compare_spec is None:
                raise ValueError(f"unsupported market history compare symbol: {compare}")

        end_date = self._today or datetime.now(CHINA_TZ).date()
        start_date = end_date - timedelta(days=self._PERIOD_DAYS[period])
        series = self._market_series(spec, start_date, end_date)
        history, source = series.points, series.source
        warnings = list(series.warnings)

        compare_payload: dict[str, Any] | None = None
        if compare_spec is not None:
            try:
                compared = self._market_series(compare_spec, start_date, end_date)
                compare_history, compare_source = compared.points, compared.source
                warnings.extend(f"{compare_spec.name}对比{message}" for message in compared.warnings)
            except FundDataFetchError as exc:
                warnings.append(f"{compare_spec.name}对比曲线暂不可用：{exc}")
                compare_history = []
                compare_source = ""
            if compare_history:
                compare_by_date = dict(compare_history)
                common_dates = [day for day, _ in history if day in compare_by_date]
                if len(common_dates) >= 2:
                    first, last = common_dates[0], common_dates[-1]
                    history = [point for point in history if first <= point[0] <= last]
                    aligned_compare = sorted(
                        (day, value) for day, value in compare_by_date.items() if first <= day <= last
                    )
                    compare_curve = _normalized_curve(aligned_compare)
                    compare_payload = {
                        "symbol": compare_spec.code,
                        "name": compare_spec.name,
                        "source": compare_source,
                        "latest_close": aligned_compare[-1][1],
                        "period_return_pct": compare_curve[-1]["return_pct"] if compare_curve else None,
                        "points": compare_curve,
                    }
                else:
                    warnings.append(f"与{compare_spec.name}的共同交易日不足两个，无法叠加对比")

        curve = _normalized_curve(history)
        closes = [value for _, value in history]
        return {
            "symbol": spec.code,
            "name": spec.name,
            "range": period,
            "source": source,
            "start_date": history[0][0],
            "end_date": history[-1][0],
            "latest_close": closes[-1],
            "period_return_pct": curve[-1]["return_pct"] if curve else None,
            "period_high": max(closes),
            "period_low": min(closes),
            "max_drawdown_pct": _max_drawdown_pct(closes),
            "points": curve,
            "compare": compare_payload,
            "warnings": warnings,
        }

    def _fetch_market_series(
        self,
        spec: MarketHistorySpec,
        start_date: date,
        end_date: date,
    ) -> tuple[list[tuple[str, float]], str]:
        errors: list[str] = []
        if spec.sge_instid:
            try:
                points = self._fetch_sge_daily(spec, start_date, end_date)
                return sorted(dict(points).items()), "sge_daily_kline"
            except FundDataFetchError as exc:
                errors.append(str(exc))
        if spec.csindex_code:
            try:
                points = self._fetch_csindex_daily(spec, start_date, end_date)
                return sorted(dict(points).items()), "csindex_daily_kline"
            except FundDataFetchError as exc:
                errors.append(str(exc))
        if spec.tencent_endpoint and spec.tencent_symbol:
            try:
                points = self._fetch_tencent_daily(spec, start_date, end_date)
                return sorted(dict(points).items()), "tencent_index_kline"
            except FundDataFetchError as exc:
                errors.append(str(exc))
        if spec.eastmoney_secid:
            bench = PerformanceBenchmark(spec.code, spec.name, spec.eastmoney_secid, spec.sina_symbol)
            try:
                points = self._fetch_index_kline(bench, start_date, end_date)
                return sorted(dict(points).items()), "eastmoney_index_kline"
            except FundDataFetchError as exc:
                errors.append(str(exc))
        if spec.sina_symbol:
            bench = PerformanceBenchmark(spec.code, spec.name, spec.eastmoney_secid, spec.sina_symbol)
            try:
                points = self._fetch_sina_index(bench, start_date, end_date)
                return sorted(dict(points).items()), "sina_index_kline"
            except FundDataFetchError as exc:
                errors.append(str(exc))
        raise FundDataFetchError(f"{spec.name}历史走势暂不可用：{'; '.join(errors) or '无可用数据源'}")

    def _fetch_sge_daily(
        self,
        spec: MarketHistorySpec,
        start_date: date,
        end_date: date,
    ) -> list[tuple[str, float]]:
        payload = self._get_json(
            SGE_DAILY_KLINE_URL,
            {"instid": spec.sge_instid},
            "https://www.sge.com.cn/",
        )
        rows = payload.get("time")
        if not isinstance(rows, list) or not rows:
            raise FundDataFetchError(f"missing SGE {spec.name} history")
        start_s, end_s = start_date.isoformat(), end_date.isoformat()
        points: list[tuple[str, float]] = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 3:
                continue
            point_date = _normalized_date(row[0])
            close_val = _float_or_none(row[2])
            if point_date and start_s <= point_date <= end_s and close_val is not None:
                points.append((point_date, close_val))
        if not points:
            raise FundDataFetchError(f"SGE {spec.name} history is outside requested range")
        return points

    def _fetch_csindex_daily(
        self,
        spec: MarketHistorySpec,
        start_date: date,
        end_date: date,
    ) -> list[tuple[str, float]]:
        payload = self._get_json(
            CSINDEX_DAILY_PERF_URL,
            {
                "indexCode": spec.csindex_code,
                "startDate": start_date.strftime("%Y%m%d"),
                "endDate": end_date.strftime("%Y%m%d"),
            },
            "https://www.csindex.com.cn/",
        )
        rows = payload.get("data")
        if not isinstance(rows, list) or not rows:
            raise FundDataFetchError(f"missing CSIndex {spec.name} history")
        start_s, end_s = start_date.isoformat(), end_date.isoformat()
        points: list[tuple[str, float]] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            point_date = _normalized_date(row.get("tradeDate"))
            close_val = _float_or_none(row.get("close"))
            if point_date and start_s <= point_date <= end_s and close_val is not None:
                points.append((point_date, close_val))
        if not points:
            raise FundDataFetchError(f"CSIndex {spec.name} history is outside requested range")
        return points

    def _fetch_tencent_daily(
        self,
        spec: MarketHistorySpec,
        start_date: date,
        end_date: date,
    ) -> list[tuple[str, float]]:
        # 腾讯按最近 N 根返回，前补历史时需覆盖起日至今，不能按缺段长度计算。
        today = self._today or datetime.now(CHINA_TZ).date()
        bars = min(max((today - start_date).days + 60, 120), 900)
        payload = self._get_json(
            spec.tencent_endpoint,
            {"param": f"{spec.tencent_symbol},day,,,{bars},qfq"},
            "https://gu.qq.com/",
        )
        data = payload.get("data")
        bucket = data.get(spec.tencent_symbol) if isinstance(data, Mapping) else None
        rows = None
        if isinstance(bucket, Mapping):
            rows = bucket.get("day") or bucket.get("qfqday")
        if not isinstance(rows, list) or not rows:
            raise FundDataFetchError(f"missing Tencent {spec.name} history")
        start_s, end_s = start_date.isoformat(), end_date.isoformat()
        points: list[tuple[str, float]] = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 3:
                continue
            point_date = _normalized_date(row[0])
            close_val = _float_or_none(row[2])
            if point_date and start_s <= point_date <= end_s and close_val is not None:
                points.append((point_date, close_val))
        if not points:
            raise FundDataFetchError(f"Tencent {spec.name} history is outside requested range")
        return points

    def fetch_intraday(self, code: str) -> dict[str, Any]:
        normalized = code.strip()
        if not normalized:
            raise ValueError("fund code must not be empty")
        params = {"symbol": normalized}
        payload = self._get_json(SINA_ESTIMATE_URL, params, "https://finance.sina.com.cn/")
        return _parse_sina_curve(normalized, payload, today=self._today or date.today())

    def _fetch_lsjz(
        self,
        code: str,
        start_date: date,
        end_date: date,
    ) -> tuple[list[tuple[str, float]], str, list[str]]:
        ljjz_points: list[tuple[str, float]] = []
        dwjz_points: list[tuple[str, float]] = []
        page_index = 1
        while True:
            payload = self._get_json(
                EASTMONEY_HISTORY_URL,
                {
                    "fundCode": code,
                    "pageIndex": str(page_index),
                    "pageSize": "20",
                    "startDate": start_date.isoformat(),
                    "endDate": end_date.isoformat(),
                },
                "https://fundf10.eastmoney.com/",
            )
            if payload.get("ErrCode") != 0:
                raise FundDataFetchError(
                    f"{code}: Eastmoney history returned {payload.get('ErrCode')}"
                )
            data = payload.get("Data")
            rows = data.get("LSJZList") if isinstance(data, Mapping) else None
            if not isinstance(rows, list):
                raise FundDataFetchError(f"{code}: invalid historical NAV data")
            for row in rows:
                if not isinstance(row, Mapping):
                    continue
                point_date = _normalized_date(row.get("FSRQ"))
                if not point_date:
                    continue
                ljjz = _float_or_none(row.get("LJJZ"))
                dwjz = _float_or_none(row.get("DWJZ"))
                if ljjz is not None:
                    ljjz_points.append((point_date, ljjz))
                if dwjz is not None:
                    dwjz_points.append((point_date, dwjz))
            total_count = int(payload.get("TotalCount") or len(rows))
            if not rows or page_index * 20 >= total_count:
                break
            page_index += 1
        ordered_ljjz = sorted(dict(ljjz_points).items())
        ordered_dwjz = sorted(dict(dwjz_points).items())
        # 严禁在同一条曲线中混拼累计净值与单位净值。
        if ordered_ljjz and (len(ordered_ljjz) >= 2 or len(ordered_dwjz) < 2):
            lsjz_warnings: list[str] = []
            skipped = len(ordered_dwjz) - len(ordered_ljjz)
            if skipped > 0:
                lsjz_warnings.append(f"官方净值表中有 {skipped} 个交易日缺少累计净值，已跳过以保持口径一致")
            return ordered_ljjz, "accumulated_nav", lsjz_warnings
        if ordered_dwjz:
            return ordered_dwjz, "unit_nav", ["累计净值缺失，历史走势改用单位净值（未计入分红）"]
        return [], "accumulated_nav", []

    def _fetch_ping_history(
        self,
        code: str,
        start_date: date,
        end_date: date,
    ) -> list[tuple[str, float]]:
        url = EASTMONEY_PING_URL_TEMPLATE.format(code=code)
        text = self._get_text(url, {})
        accumulated = _parse_js_variable(text, "Data_ACWorthTrend")
        points: list[tuple[str, float]] = []
        if isinstance(accumulated, list):
            for row in accumulated:
                if not isinstance(row, list) or len(row) < 2:
                    continue
                point_date = _eastmoney_trend_date(row[0])
                if point_date is None:
                    continue
                value = _float_or_none(row[1])
                if start_date <= point_date <= end_date and value is not None:
                    points.append((point_date.isoformat(), value))
        return sorted(dict(points).items())

    def _fetch_index_kline(
        self,
        spec: PerformanceBenchmark,
        start_date: date,
        end_date: date,
    ) -> list[tuple[str, float]]:
        payload = self._get_json(
            EASTMONEY_INDEX_KLINE_URL,
            {
                "secid": spec.eastmoney_secid,
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
                "klt": "101",
                "fqt": "1",
                "beg": start_date.strftime("%Y%m%d"),
                "end": end_date.strftime("%Y%m%d"),
            },
            "https://quote.eastmoney.com/",
        )
        data = payload.get("data")
        rows = data.get("klines") if isinstance(data, Mapping) else None
        if not isinstance(rows, list) or not rows:
            raise FundDataFetchError(f"missing {spec.name} history")
        points: list[tuple[str, float]] = []
        for row in rows:
            parts = str(row).split(",")
            value = _float_or_none(parts[2] if len(parts) > 2 else None)
            point_date = _normalized_date(parts[0] if parts else None)
            if point_date and value is not None:
                points.append((point_date, value))
        return points

    def _fetch_sina_index(
        self,
        spec: PerformanceBenchmark,
        start_date: date,
        end_date: date,
    ) -> list[tuple[str, float]]:
        if not spec.sina_symbol:
            raise FundDataFetchError(f"Sina benchmark fallback unavailable for {spec.name}")
        payload = self._get_json(
            SINA_INDEX_KLINE_URL,
            {"symbol": spec.sina_symbol, "scale": "240", "ma": "no", "datalen": "1023"},
            "https://finance.sina.com.cn/",
        )
        result = payload.get("result")
        rows = result.get("data") if isinstance(result, Mapping) else None
        if not isinstance(rows, list) or not rows:
            raise FundDataFetchError(f"missing Sina {spec.name} history")
        points: list[tuple[str, float]] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            point_date = _normalized_date(row.get("day"))
            value = _float_or_none(row.get("close"))
            if point_date and start_date.isoformat() <= point_date <= end_date.isoformat() and value is not None:
                points.append((point_date, value))
        if not points:
            raise FundDataFetchError(f"Sina {spec.name} history is outside requested range")
        return points

    def _get_json(
        self,
        url: str,
        params: Mapping[str, str],
        referer: str,
    ) -> Mapping[str, Any]:
        if self._json_getter is not None:
            try:
                payload = self._json_getter(url, params)
            except Exception as exc:
                raise FundDataFetchError(f"failed to fetch {url}: {exc}") from exc
        else:
            request = Request(
                f"{url}?{urlencode(params)}",
                headers={
                    "User-Agent": BROWSER_USER_AGENT,
                    "Accept": "application/json",
                    "Referer": referer,
                },
            )
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                raise FundDataFetchError(f"failed to fetch {url}: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise FundDataFetchError(f"unexpected JSON payload from {url}")
        return payload

    def _get_text(self, url: str, params: Mapping[str, str]) -> str:
        if self._text_getter is not None:
            try:
                return self._text_getter(url, params)
            except Exception as exc:
                raise FundDataFetchError(f"failed to fetch {url}: {exc}") from exc
        request = Request(
            f"{url}?{urlencode(params)}" if params else url,
            headers={"User-Agent": BROWSER_USER_AGENT, "Referer": "https://fund.eastmoney.com/"},
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return response.read().decode("utf-8")
        except (HTTPError, URLError, TimeoutError, OSError, UnicodeDecodeError) as exc:
            raise FundDataFetchError(f"failed to fetch {url}: {exc}") from exc


def _parse_sina_curve(
    code: str,
    payload: Mapping[str, Any],
    *,
    today: date,
) -> dict[str, Any]:
    result = payload.get("result")
    if not isinstance(result, Mapping):
        raise FundDataFetchError(f"{code}: invalid Sina result")
    status = result.get("status")
    data = result.get("data")
    if not isinstance(status, Mapping) or str(status.get("code")) != "0":
        raise FundDataFetchError(f"{code}: Sina status is not successful")
    if not isinstance(data, Mapping):
        raise FundDataFetchError(f"{code}: missing Sina data")
    rows = data.get("networth")
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        raise FundDataFetchError(f"{code}: invalid Sina networth")
    time_ranges = _time_ranges(data.get("time_range"))
    serialized_time_ranges = _serialize_time_ranges(time_ranges)
    is_overnight = _is_cross_midnight_ranges(time_ranges)

    candidates_by_time: dict[tuple[date, tuple[int, int, int]], tuple[float, float]] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        raw_date = _normalized_date(row.get("pre_date"))
        point_time = _normalized_time(row.get("min_time"))
        nav = _float_or_none(row.get(SINA_NAV_KEY))
        return_pct = _float_or_none(row.get(SINA_RETURN_KEY))
        if None in (raw_date, point_time, nav, return_pct):
            continue
        if not _in_time_ranges(point_time, time_ranges):
            continue
        p_date = date.fromisoformat(raw_date)
        candidates_by_time[(p_date, point_time)] = (nav, return_pct)

    valid_candidates = [
        (k[0], k[1], v[0], v[1])
        for k, v in candidates_by_time.items()
        if k[0] <= today
    ]
    if not valid_candidates:
        return {
            "code": code,
            "date": today.isoformat(),
            "source": SINA_ESTIMATE_SOURCE_NAME,
            "availability": "no_minute_data",
            "time_ranges": serialized_time_ranges,
            "points": [],
            "warning": SINA_ESTIMATE_WARNING,
        }

    latest_date, latest_time, _, _ = max(valid_candidates, key=lambda x: (x[0], x[1]))

    # 取最近一个已结束会话：非交易日与盘前回退到最近交易日数据，
    # 由前端按点上的真实日期标注，不因「不是今天」而丢弃。
    if not is_overnight:
        open_date = latest_date
        selected = [
            item for item in valid_candidates
            if item[0] == open_date and (item[0], item[1]) <= (latest_date, latest_time)
        ]
    else:
        if latest_time >= (12, 0, 0):
            open_date = latest_date
        else:
            open_date = latest_date - timedelta(days=1)

        close_date = open_date + timedelta(days=1)

        selected = []
        for item in valid_candidates:
            p_date, p_time = item[0], item[1]
            if (p_date, p_time) > (latest_date, latest_time):
                continue
            if p_time >= (12, 0, 0):
                if p_date == open_date:
                    selected.append(item)
            else:
                if p_date == close_date:
                    selected.append(item)

    selected.sort(key=lambda x: (x[0], x[1]))
    ordered_points = [
        {
            "time": f"{p_time[0]:02d}:{p_time[1]:02d}:{p_time[2]:02d}",
            "datetime": f"{p_date.isoformat()} {p_time[0]:02d}:{p_time[1]:02d}:{p_time[2]:02d}",
            "date": p_date.isoformat(),
            "estimated_nav": nav,
            "estimated_return_pct": round(return_pct, 4),
        }
        for (p_date, p_time, nav, return_pct) in selected
    ]

    return {
        "code": code,
        "date": today.isoformat(),
        "source": SINA_ESTIMATE_SOURCE_NAME,
        "availability": "available" if ordered_points else "no_minute_data",
        "time_ranges": serialized_time_ranges,
        "points": ordered_points,
        "warning": SINA_ESTIMATE_WARNING,
    }


def _normalized_curve(points: list[tuple[str, float]]) -> list[dict[str, Any]]:
    if not points:
        return []
    base = points[0][1]
    if base == 0:
        raise FundDataFetchError("curve base value must not be zero")
    return [
        {
            "date": point_date,
            "raw_value": round(value, 6),
            "return_pct": round((value / base - 1) * 100, 4),
        }
        for point_date, value in points
    ]


def _max_drawdown_pct(values: list[float]) -> float | None:
    if not values:
        return None
    peak = values[0]
    max_dd = 0.0
    for value in values:
        if value > peak:
            peak = value
        elif peak > 0:
            dd = (value / peak - 1.0) * 100.0
            if dd < max_dd:
                max_dd = dd
    return round(max_dd, 2)


def _parse_js_variable(text: str, name: str) -> Any:
    match = re.search(rf"\bvar\s+{re.escape(name)}\s*=\s*", text)
    if match is None:
        raise FundDataFetchError(f"missing JavaScript variable {name}")
    try:
        value, _end = json.JSONDecoder().raw_decode(text[match.end():].lstrip())
    except json.JSONDecodeError as exc:
        raise FundDataFetchError(f"invalid JavaScript variable {name}") from exc
    return value


def _batch_rows(
    payload: Mapping[str, Any],
    label: str,
    *,
    require_non_empty: bool = False,
) -> list[Any]:
    if payload.get("success") is False:
        raise FundDataFetchError(f"{label}: upstream returned success=false")
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise FundDataFetchError(f"{label}: data is not an array")
    if require_non_empty and not rows:
        raise FundDataFetchError(f"{label}: empty data array")
    return rows


def _parse_sina_estimate(
    code: str,
    payload: Mapping[str, Any],
    source_url: str,
    *,
    today: date,
) -> FundIntradayEstimate:
    result = payload.get("result")
    if not isinstance(result, Mapping):
        raise FundDataFetchError(f"{code}: invalid Sina result")
    status = result.get("status")
    data = result.get("data")
    if not isinstance(status, Mapping) or str(status.get("code")) != "0":
        raise FundDataFetchError(f"{code}: Sina status is not successful")
    if not isinstance(data, Mapping):
        raise FundDataFetchError(f"{code}: missing Sina data")
    points = data.get("networth")
    if not isinstance(points, list) or not points:
        raise FundDataFetchError(f"{code}: missing Sina networth")
    time_ranges = _time_ranges(data.get("time_range"))
    candidates: list[tuple[date, tuple[int, int, int], Mapping[str, Any]]] = []
    for point in points:
        if not isinstance(point, Mapping):
            continue
        estimated_nav = _float_or_none(point.get(SINA_NAV_KEY))
        estimated_return_pct = _float_or_none(point.get(SINA_RETURN_KEY))
        point_date_str = _normalized_date(point.get("pre_date"))
        point_time = _normalized_time(point.get("min_time"))
        if None in (estimated_nav, estimated_return_pct, point_date_str, point_time):
            continue
        try:
            point_d = date.fromisoformat(point_date_str)
        except ValueError:
            continue
        if point_d > today:
            continue
        if not _in_time_ranges(point_time, time_ranges):
            continue
        candidates.append((point_d, point_time, point))
    if not candidates:
        raise FundDataFetchError(f"{code}: no complete Sina estimate point")
    point_d, point_time, latest = max(candidates, key=lambda item: (item[0], item[1]))
    point_date = point_d.isoformat()
    estimated_at = f"{point_date} {point_time[0]:02d}:{point_time[1]:02d}:{point_time[2]:02d}"
    selected_point = {key: latest[key] for key in SINA_POINT_KEYS if key in latest}
    previous_nav = _float_or_none(data.get("worth"))
    previous_nav_date = _text_or_none(data.get("worth_date"))
    estimated_nav = float(_float_or_none(latest.get(SINA_NAV_KEY)))
    estimated_return_pct = float(_float_or_none(latest.get(SINA_RETURN_KEY)))
    status = "available" if point_d == today else "stale"
    return FundIntradayEstimate(
        code=code,
        name=None,
        previous_nav=previous_nav,
        previous_nav_date=previous_nav_date,
        estimated_nav=estimated_nav,
        estimated_return_pct=estimated_return_pct,
        estimated_at=estimated_at,
        source=SINA_ESTIMATE_SOURCE_NAME,
        source_url=source_url,
        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        status=status,
        warnings=[
            {"stage": "intraday_estimate", "message": SINA_ESTIMATE_WARNING},
            *_estimate_basis_warnings(
                previous_nav=previous_nav,
                previous_nav_date=previous_nav_date,
                estimated_nav=estimated_nav,
                estimated_return_pct=estimated_return_pct,
                estimated_at=estimated_at,
                source=SINA_ESTIMATE_SOURCE_NAME,
            ),
        ],
        payload={
            "selected_point": selected_point,
            "field_pair": f"{SINA_NAV_KEY}/{SINA_RETURN_KEY}",
            "worth": data.get("worth"),
            "worth_date": data.get("worth_date"),
            "worth_rate": data.get("worth_rate"),
            "time_range": data.get("time_range"),
            "detail_page_type": data.get("detail_page_type"),
            "zx_page_type": data.get("zx_page_type"),
            "heavy_stock_us_flag": data.get("heavy_stock_us_flag"),
            "desc": data.get("desc"),
            "note": "仅保存选中的完整分钟点；另一组 pre_nav2/nav2_pct 只留档，不参与计算。",
        },
    )


def _eastmoney_basic_params(code: str) -> dict[str, str]:
    return {
        "FCODE": code,
        "deviceid": "valuation-mvp",
        "plat": "Iphone",
        "product": "EFund",
        "version": "6.3.8",
    }


def _core_params(codes: list[str]) -> dict[str, str]:
    return {
        "FCODES": ",".join(codes),
        "FIELDS": "SHORTNAME,RZDF,DWJZ,JZRQ,FSRQ,NAV,GSZZL,GZTIME,GSZ,FCODE,QDCODE,PTYPE",
        "deviceid": "1234567.py.service",
        "version": "6.5.5",
        "product": "EFund",
        "plat": "web",
    }


def _valuation_params(codes: list[str]) -> dict[str, str]:
    return {
        "FCODES": ",".join(codes),
        "FIELDS": "FCODE,SHORTNAME,GSZZL,GZTIME,GSZ,NAV,PDATE",
    }


def _text_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _float_or_none(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(str(value).replace("%", "").replace(",", ""))
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _estimate_basis_warnings(
    *,
    previous_nav: float | None,
    previous_nav_date: str | None,
    estimated_nav: float | None,
    estimated_return_pct: float | None,
    estimated_at: str | None,
    source: str | None,
) -> list[dict[str, str]]:
    warnings: list[dict[str, str]] = []
    estimate_date = _date_prefix(estimated_at or "")
    previous_iso = _normalized_date(previous_nav_date)
    if estimate_date is not None and previous_iso == estimate_date.isoformat():
        warnings.append(
            {
                "stage": "estimate_basis",
                "message": "涨跌基准净值与估值日相同，不能作为涨跌前净值",
            }
        )
    elif (
        previous_nav not in (None, 0)
        and estimated_nav is not None
        and estimated_return_pct is not None
        and previous_iso
        and estimate_date is not None
        and previous_iso != estimate_date.isoformat()
    ):
        implied = (estimated_nav / previous_nav - 1) * 100
        if abs(implied - estimated_return_pct) > 0.05:
            warnings.append(
                {
                    "stage": "estimate_basis",
                    "message": "净值比与来源涨跌幅不一致，仍按净值比估算",
                }
            )
    if source and "sina" in source:
        warnings.append(
            {
                "stage": "estimate_basis",
                "message": "估值点日期不作为海外收益的归属日",
            }
        )
    return warnings


def _date_prefix(value: str) -> date | None:
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def parse_estimate_datetime(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _eastmoney_trend_date(value: Any) -> date | None:
    """把 pingzhongdata 毫秒时间戳转成中国市场日历日。

    按 UTC 解析会把北京时间零点错成前一天，最新官方净值因此从曲线上消失。
    """
    try:
        return datetime.fromtimestamp(float(value) / 1000, CHINA_TZ).date()
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _normalized_date(value: Any) -> str | None:
    text = str(value or "").strip()
    for date_format in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text[:10], date_format).date().isoformat()
        except ValueError:
            continue
    return None


def _normalized_time(value: Any) -> tuple[int, int, int] | None:
    text = str(value or "").strip()
    match = re.search(r"(?<!\d)(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
    if match is None:
        return None
    hour, minute, second = (int(part or 0) for part in match.groups())
    if hour > 23 or minute > 59 or second > 59:
        return None
    return hour, minute, second


def _time_ranges(value: Any) -> list[tuple[tuple[int, int, int], tuple[int, int, int]]]:
    """解析新浪 time_range，兼容 [["21:30", "00:30"], ...] 与 ["09:30-11:30", ...]。"""
    if value is None:
        return []
    items = value if isinstance(value, list) else [value]
    ranges: list[tuple[tuple[int, int, int], tuple[int, int, int]]] = []
    for item in items:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            parts = [str(item[0]), str(item[1])]
        else:
            parts = re.findall(r"(?<!\d)\d{1,2}:\d{2}(?::\d{2})?", str(item))
        if len(parts) != 2:
            continue
        start, end = _normalized_time(parts[0]), _normalized_time(parts[1])
        if start is not None and end is not None:
            ranges.append((start, end))
    return ranges


def _in_time_ranges(
    point_time: tuple[int, int, int],
    ranges: list[tuple[tuple[int, int, int], tuple[int, int, int]]],
) -> bool:
    """分钟点是否落在交易时段内；跨午夜时段（如 21:30-00:30）按环绕处理。"""
    if not ranges:
        return True
    for start, end in ranges:
        if start <= end:
            if start <= point_time <= end:
                return True
        elif point_time >= start or point_time <= end:
            return True
    return False


def _serialize_time_ranges(
    ranges: list[tuple[tuple[int, int, int], tuple[int, int, int]]],
) -> list[list[str]]:
    """合并首尾相接的无休市连续段（如 21:30-00:30 与 00:30-04:00），输出 HH:MM 区间列表。"""
    if not ranges:
        return []
    merged: list[list[tuple[int, int, int]]] = [[ranges[0][0], ranges[0][1]]]
    for start, end in ranges[1:]:
        if merged[-1][1] == start:
            merged[-1][1] = end
        else:
            merged.append([start, end])
    return [
        [f"{start[0]:02d}:{start[1]:02d}", f"{end[0]:02d}:{end[1]:02d}"]
        for start, end in merged
    ]


def _is_cross_midnight_ranges(
    ranges: list[tuple[tuple[int, int, int], tuple[int, int, int]]],
) -> bool:
    """判定交易时段是否跨越午夜（如 21:30-04:00 或 [["21:30", "00:30"], ["00:30", "04:00"]]）。"""
    if not ranges:
        return False
    for start, end in ranges:
        if start > end:
            return True
    if len(ranges) >= 2:
        for i in range(len(ranges) - 1):
            if ranges[i][0] > ranges[i + 1][0]:
                return True
    return False

