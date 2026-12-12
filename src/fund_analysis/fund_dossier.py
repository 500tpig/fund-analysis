"""Public fund dossier fetching, deterministic metrics, overlap, peer comparison,
and isolated SQLite caching for Stage 14 (基金档案与查基金).

Privacy & isolation invariants:
- `fund_dossiers.db` stores ONLY public fund product facts (filings, fees,
  historical NAV metrics, managers, provenance). It NEVER stores user holdings,
  amounts, shares, costs, or cash balances.
- Portfolio overlap and same-direction comparisons against user holdings are
  computed on demand in memory using read-only holding snapshots and are never
  written back to `fund_dossiers.db` or sent to external services.
"""

from __future__ import annotations

import contextlib
import html as html_lib
import json
import math
import os
import re
import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from .fund_data import (
    BROWSER_USER_AGENT,
    CHINA_TZ,
    EASTMONEY_BASIC_URL,
    EASTMONEY_HISTORY_URL,
    EASTMONEY_PING_URL_TEMPLATE,
    FundDataFetchError,
    FundSearchHit,
    JsonGetter,
    TextGetter,
    search_public_funds,
)
from .fund_metadata import INITIAL_FUND_METADATA
from .market_linkage import FUND_MARKET_LINKAGE_REGISTRY, build_row_market_linkage
from .portfolio_advisor.public_catalog import DEFAULT_PUBLIC_CATALOG
from .portfolio_advisor.service import resolve_portfolio_db_path
from .simulation.store import DEFAULT_SIMULATION_DB_PATH, SIMULATION_DB_ENV
from .today_profit import beijing_now

DOSSIER_DB_ENV = "FUND_ANALYSIS_DOSSIER_DB_PATH"
DEFAULT_DOSSIER_DB_NAME = "fund_dossiers.db"
DOSSIER_SCHEMA_VERSION = "fund_dossier.v1"
DEFAULT_CACHE_TTL_HOURS = 24

EASTMONEY_DETAIL_URL = "https://fundmobapi.eastmoney.com/FundMNewApi/FundMNDetailInformation"
EASTMONEY_POSITION_URL = "https://fundmobapi.eastmoney.com/FundMNewApi/FundMNInverstPosition"
EASTMONEY_ASSET_URL = "https://fundmobapi.eastmoney.com/FundMNewApi/FundMNAssetAllocationNew"
EASTMONEY_MANAGER_URL = "https://fundmobapi.eastmoney.com/FundMNewApi/FundMNMangerList"
EASTMONEY_HYPZ_URL = "https://api.fund.eastmoney.com/f10/HYPZ/"
EASTMONEY_JJFL_URL_TEMPLATE = "https://fundf10.eastmoney.com/jjfl_{code}.html"
EASTMONEY_FUND_PAGE_TEMPLATE = "https://fund.eastmoney.com/{code}.html"
EASTMONEY_ZCPZ_PAGE_TEMPLATE = "https://fundf10.eastmoney.com/zcpz_{code}.html"
EASTMONEY_CCMX_PAGE_TEMPLATE = "https://fundf10.eastmoney.com/ccmx_{code}.html"
F10_FEES_SOURCE = "东方财富 / 天天基金 F10 费率页与基础档案"

ALIPAY_FEE_LIMIT_NOTICE = (
    "支付宝实际申赎费率、折扣与单日限额以下单页为准；"
    "定期报告与费率细则请以基金公司或监管披露原文核对。"
)
THIRD_PARTY_SOURCE_RISK_NOTE = (
    "公开资料来自第三方基金档案接口汇总（沿用阶段 4 条款风险说明），"
    "仅作研究参考，不构成交易报价或投资建议。"
)

PERIOD_SPECS: tuple[tuple[str, str, int], ...] = (
    ("1m", "近1月", 30),
    ("3m", "近3月", 91),
    ("6m", "近6月", 182),
    ("1y", "近1年", 365),
    ("3y", "近3年", 1095),
)

HOLDING_HORIZON_DAYS: tuple[tuple[int, str], ...] = (
    (7, "7天"),
    (30, "1个月"),
    (90, "3个月"),
    (180, "6个月"),
    (365, "1年"),
    (730, "2年"),
    (1095, "3年"),
)

DOSSIER_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS fund_dossiers (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    fund_category TEXT NOT NULL,
    report_period TEXT,
    payload_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fund_dossiers_updated ON fund_dossiers(updated_at DESC);
"""


def _safe_url(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(str(url).strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username:
        return None
    return str(url).strip()


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in {"--", "null", "None", "N/A", "-"}:
        return None
    return text


def _float_or_none(value: Any) -> float | None:
    text = _clean_text(value)
    if text is None:
        return None
    cleaned = text.replace(",", "").replace("%", "").strip()
    try:
        num = float(cleaned)
    except ValueError:
        return None
    return num if math.isfinite(num) else None


def _decimal_or_none(value: Any) -> Decimal | None:
    text = _clean_text(value)
    if text is None:
        return None
    cleaned = text.replace(",", "").replace("%", "").strip()
    try:
        num = Decimal(cleaned)
    except InvalidOperation:
        return None
    return num if num.is_finite() else None


def _round_dec(value: Decimal, places: str = "0.01") -> str:
    return str(value.quantize(Decimal(places), rounding=ROUND_HALF_UP))


def _eastmoney_mobile_params(code: str) -> dict[str, str]:
    return {
        "deviceid": "Wap",
        "plat": "Wap",
        "product": "EFund",
        "version": "2.0.0",
        "FCODE": code,
    }


def _provenance(
    *,
    source: str,
    source_url: str | None,
    data_date: str | None,
    fetched_at: str,
    note: str | None = None,
) -> dict[str, Any]:
    return {
        "source": source,
        "source_url": _safe_url(source_url),
        "data_date": data_date,
        "fetched_at": fetched_at,
        "note": note,
    }


def _strip_html(text: str) -> str:
    unescaped = html_lib.unescape(text)
    cleaned = re.sub(r"<[^>]+>", " ", unescaped)
    return re.sub(r"\s+", " ", cleaned).strip()


def _parse_pct_from_text(text: str | None) -> Decimal | None:
    if not text:
        return None
    match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*%", text)
    if not match:
        return None
    return _decimal_or_none(match.group(1))


def _parse_rate_token(text: str) -> dict[str, Any]:
    cleaned = _clean_text(text) or ""
    if "免费" in cleaned or cleaned in {"0", "0%", "0.00%"}:
        return {"raw": cleaned or "0.00%", "rate_pct": "0.00", "fixed_yuan": None}
    m_fixed = re.search(r"每笔\s*([0-9,]+(?:\.[0-9]+)?)\s*元", cleaned)
    if m_fixed:
        return {
            "raw": cleaned,
            "rate_pct": None,
            "fixed_yuan": m_fixed.group(1).replace(",", ""),
        }
    pct = _parse_pct_from_text(cleaned)
    if pct is not None:
        return {"raw": cleaned, "rate_pct": _round_dec(pct, "0.0001").rstrip("0").rstrip(".") or "0", "fixed_yuan": None}
    return {"raw": cleaned, "rate_pct": None, "fixed_yuan": None}


def _parse_holding_days_bounds(condition: str) -> tuple[int | None, int | None]:
    """Parse Chinese holding period condition like '小于7天', '大于等于7天，小于1年' into [min_days, max_days)."""
    text = condition.replace(" ", "").replace("（", "(").replace("）", ")")
    if not text:
        return (None, None)

    def _to_days(num_text: str, unit: str) -> int:
        val = float(num_text)
        if unit == "年":
            return int(round(val * 365))
        if unit in {"月", "个月"}:
            return int(round(val * 30))
        return int(round(val))

    min_days: int | None = None
    max_days: int | None = None

    m_ge = re.search(r"(?:大于等于|满|不少于|≥|>=)\s*([0-9]+(?:\.[0-9]+)?)\s*(个?月|年|天|日)", text)
    if m_ge:
        min_days = _to_days(m_ge.group(1), m_ge.group(2))
    else:
        m_gt = re.search(r"(?:大于|超过|>)\s*([0-9]+(?:\.[0-9]+)?)\s*(个?月|年|天|日)", text)
        if m_gt:
            min_days = _to_days(m_gt.group(1), m_gt.group(2)) + 1

    m_lt = re.search(r"(?:小于|不足|少于|<)\s*([0-9]+(?:\.[0-9]+)?)\s*(个?月|年|天|日)", text)
    if m_lt:
        max_days = _to_days(m_lt.group(1), m_lt.group(2))
    else:
        m_le = re.search(r"(?:小于等于|不超过|≤|<=)\s*([0-9]+(?:\.[0-9]+)?)\s*(个?月|年|天|日)", text)
        if m_le:
            max_days = _to_days(m_le.group(1), m_le.group(2)) + 1

    if min_days is None and max_days is not None:
        min_days = 0
    return (min_days, max_days)


def parse_jjfl_html(html_text: str) -> dict[str, Any]:
    """Parse fee tables and trade confirmation rules from Eastmoney F10 jjfl HTML."""
    result: dict[str, Any] = {
        "trade_status": {},
        "amounts": {},
        "confirm_rules": {},
        "operating_fees": {},
        "purchase_tiers": [],
        "redemption_tiers": [],
    }
    if not html_text:
        return result

    blocks = re.split(r"(<h4[^>]*>.*?</h4>)", html_text, flags=re.S | re.I)
    for idx in range(1, len(blocks), 2):
        heading = _strip_html(blocks[idx])
        body = blocks[idx + 1] if idx + 1 < len(blocks) else ""
        tables = re.findall(r"<table[^>]*>.*?</table>", body, flags=re.S | re.I)
        if not tables:
            continue
        rows_html = re.findall(r"<tr[^>]*>(.*?)(?:</tr>|</tbody>)", tables[0], flags=re.S | re.I)
        parsed_rows: list[list[str]] = []
        for row_html in rows_html:
            cells = [
                _strip_html(cell)
                for cell in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row_html, flags=re.S | re.I)
            ]
            if cells:
                parsed_rows.append(cells)

        if "交易状态" in heading:
            for row in parsed_rows:
                for i in range(0, len(row) - 1, 2):
                    if row[i] and row[i + 1]:
                        result["trade_status"][row[i]] = row[i + 1]
        elif "申购与赎回金额" in heading:
            for row in parsed_rows:
                for i in range(0, len(row) - 1, 2):
                    if row[i] and row[i + 1]:
                        result["amounts"][row[i]] = row[i + 1]
        elif "交易确认日" in heading:
            for row in parsed_rows:
                for i in range(0, len(row) - 1, 2):
                    if row[i] and row[i + 1]:
                        result["confirm_rules"][row[i]] = row[i + 1]
        elif "运作费用" in heading:
            if len(tables) > 1:
                capped = re.fullmatch(
                    r"适用期限 销售服务费率 小于等于(\d+)天 (\d+(?:\.\d+)?)% 大于\1天 0(?:\.0+)?%",
                    _strip_html(tables[1]),
                )
                if capped:
                    result["operating_fees"]["sales_service_days"] = int(capped[1])
                    result["operating_fees"]["sales_service_fee_pct"] = float(capped[2])
            for row in parsed_rows:
                for i in range(0, len(row) - 1, 2):
                    key, val = row[i], row[i + 1]
                    pct = _parse_pct_from_text(val)
                    if "管理费" in key and pct is not None:
                        result["operating_fees"]["management_fee_pct"] = float(pct)
                    elif "托管费" in key and pct is not None:
                        result["operating_fees"]["custody_fee_pct"] = float(pct)
                    elif "销售服务费" in key and pct is not None:
                        result["operating_fees"]["sales_service_fee_pct"] = float(pct)
        elif "申购费率" in heading and "认购" not in heading:
            for row in parsed_rows[1:]:
                if len(row) < 2:
                    continue
                condition = row[0]
                rate_cell = row[-1]
                parts = [p.strip() for p in rate_cell.split("|") if p.strip()]
                if len(parts) >= 2:
                    orig = _parse_rate_token(parts[0])
                    disc = _parse_rate_token(parts[-1])
                elif parts:
                    orig = _parse_rate_token(parts[0])
                    disc = None
                else:
                    continue
                result["purchase_tiers"].append(
                    {
                        "condition": condition,
                        "original_raw": orig["raw"],
                        "original_rate_pct": orig["rate_pct"],
                        "original_fixed_yuan": orig["fixed_yuan"],
                        "discount_ref_raw": disc["raw"] if disc else None,
                        "discount_ref_rate_pct": disc["rate_pct"] if disc else None,
                    }
                )
        elif "赎回费率" in heading:
            for row in parsed_rows[1:]:
                if len(row) < 2:
                    continue
                condition = row[0]
                parsed_rate = _parse_rate_token(row[-1])
                min_days, max_days = _parse_holding_days_bounds(condition)
                result["redemption_tiers"].append(
                    {
                        "condition": condition,
                        "rate_raw": parsed_rate["raw"],
                        "rate_pct": parsed_rate["rate_pct"],
                        "min_days": min_days,
                        "max_days": max_days,
                    }
                )

    return result


def _parse_cash_dividend_per_unit(text: str, *, fhfcz: Any = None, fhfcbz: Any = None) -> float | None:
    """Parse per-unit cash dividend from pingzhongdata unitMoney or lsjz FHSP/FHFCZ."""
    # lsjz provides exact per-unit cash dividend in FHFCZ when FHFCBZ == "0"
    if str(fhfcbz or "").strip() == "0":
        val = _float_or_none(fhfcz)
        if val is not None and val > 0:
            return val
    cleaned = str(text or "").strip()
    if not cleaned:
        return None
    m10 = re.search(r"每\s*10\s*份.*?派现金\s*([0-9]+(?:\.[0-9]+)?)\s*元", cleaned)
    if m10:
        return float(m10.group(1)) / 10.0
    m1 = re.search(r"每份.*?派现金\s*([0-9]+(?:\.[0-9]+)?)\s*元", cleaned)
    if m1:
        return float(m1.group(1))
    return None


def build_adjusted_nav_series_from_ping(
    net_worth_rows: Sequence[Mapping[str, Any]],
) -> list[tuple[date, float, float]]:
    """Build exact dividend-reinvested adjusted NAV series from pingzhongdata Data_netWorthTrend.

    Returns sorted list of ``(nav_date, adjusted_nav, unit_nav)``.
    Using unit NAV ratio on normal days avoids rounding drift from 2-decimal equityReturn,
    while reinvesting declared cash dividends (``unitMoney``) preserves exact return and drawdown.
    """
    parsed: list[tuple[date, float, str, float | None]] = []
    for row in net_worth_rows:
        if not isinstance(row, Mapping):
            continue
        ts = row.get("x")
        unit_nav = _float_or_none(row.get("y"))
        if ts is None or unit_nav is None or unit_nav <= 0:
            continue
        try:
            nav_day = datetime.fromtimestamp(float(ts) / 1000.0, tz=CHINA_TZ).date()
        except (TypeError, ValueError, OSError, OverflowError):
            continue
        unit_money = str(row.get("unitMoney") or "").strip()
        eq_ret = _float_or_none(row.get("equityReturn"))
        parsed.append((nav_day, unit_nav, unit_money, eq_ret))

    # Deduplicate by date preserving latest entry, then sort ascending.
    deduped = sorted({item[0]: item for item in parsed}.values(), key=lambda item: item[0])
    series: list[tuple[date, float, float]] = []
    adj = 1.0
    prev_unit: float | None = None
    for nav_day, unit_nav, unit_money, eq_ret in deduped:
        if prev_unit is None or prev_unit <= 0:
            adj = unit_nav
        else:
            dividend = _parse_cash_dividend_per_unit(unit_money)
            if dividend is not None:
                adj = adj * ((unit_nav + dividend) / prev_unit)
            elif unit_money and eq_ret is not None:
                adj = adj * (1.0 + eq_ret / 100.0)
            else:
                adj = adj * (unit_nav / prev_unit)
        prev_unit = unit_nav
        series.append((nav_day, adj, unit_nav))
    return series


def build_adjusted_nav_series_from_lsjz(
    lsjz_rows: Sequence[Mapping[str, Any]],
) -> list[tuple[date, float, float]]:
    """Build exact dividend-reinvested adjusted NAV series from official Eastmoney lsjz rows."""
    parsed: list[tuple[date, float, str, float | None, Any, Any]] = []
    for row in lsjz_rows:
        if not isinstance(row, Mapping):
            continue
        day_text = _clean_text(row.get("FSRQ"))
        unit_nav = _float_or_none(row.get("DWJZ"))
        if not day_text or unit_nav is None or unit_nav <= 0:
            continue
        try:
            nav_day = date.fromisoformat(day_text[:10])
        except ValueError:
            continue
        fhsp = str(row.get("FHSP") or "").strip()
        jzzzl = _float_or_none(row.get("JZZZL"))
        parsed.append((nav_day, unit_nav, fhsp, jzzzl, row.get("FHFCZ"), row.get("FHFCBZ")))

    deduped = sorted({item[0]: item for item in parsed}.values(), key=lambda item: item[0])
    series: list[tuple[date, float, float]] = []
    adj = 1.0
    prev_unit: float | None = None
    for nav_day, unit_nav, fhsp, jzzzl, fhfcz, fhfcbz in deduped:
        if prev_unit is None or prev_unit <= 0:
            adj = unit_nav
        else:
            dividend = _parse_cash_dividend_per_unit(fhsp, fhfcz=fhfcz, fhfcbz=fhfcbz)
            if dividend is not None:
                adj = adj * ((unit_nav + dividend) / prev_unit)
            elif fhsp and jzzzl is not None:
                adj = adj * (1.0 + jzzzl / 100.0)
            else:
                adj = adj * (unit_nav / prev_unit)
        prev_unit = unit_nav
        series.append((nav_day, adj, unit_nav))
    return series


def compute_period_metrics(
    series: Sequence[tuple[date, float, float]],
    *,
    estab_date: str | None = None,
) -> list[dict[str, Any]]:
    """Compute return, exact max drawdown (with peak/trough/recovery dates), and volatility
    over 1m / 3m / 6m / 1y / 3y windows from an adjusted official NAV series.
    """
    if not series:
        return [
            {
                "key": key,
                "label": label,
                "status": "unavailable",
                "reason": "缺少官方历史净值数据",
                "start_date": None,
                "end_date": None,
                "sample_count": 0,
                "return_pct": None,
                "max_drawdown_pct": None,
                "peak_date": None,
                "trough_date": None,
                "recovered_date": None,
                "annualized_volatility_pct": None,
            }
            for key, label, _ in PERIOD_SPECS
        ]

    ordered = sorted(series, key=lambda item: item[0])
    first_day = ordered[0][0]
    end_day = ordered[-1][0]
    results: list[dict[str, Any]] = []

    for key, label, lookback_days in PERIOD_SPECS:
        target_start = end_day - timedelta(days=lookback_days)
        # Allow up to 14 calendar days slack (e.g. long holiday or inception right around target).
        if first_day > target_start + timedelta(days=14):
            estab_note = f"基金成立于 {estab_date}" if estab_date else f"净值始于 {first_day.isoformat()}"
            results.append(
                {
                    "key": key,
                    "label": label,
                    "status": "insufficient_history",
                    "reason": f"历史不足 {label}（{estab_note}）",
                    "start_date": first_day.isoformat(),
                    "end_date": end_day.isoformat(),
                    "sample_count": len(ordered),
                    "return_pct": None,
                    "max_drawdown_pct": None,
                    "peak_date": None,
                    "trough_date": None,
                    "recovered_date": None,
                    "annualized_volatility_pct": None,
                }
            )
            continue

        anchor_candidates = [pt for pt in ordered if pt[0] <= target_start]
        if anchor_candidates:
            anchor = anchor_candidates[-1]
            window = [anchor] + [pt for pt in ordered if pt[0] > target_start]
        else:
            window = [pt for pt in ordered if pt[0] >= first_day]

        if len(window) < 2 or window[0][1] <= 0:
            results.append(
                {
                    "key": key,
                    "label": label,
                    "status": "insufficient_history",
                    "reason": "区间有效净值点数不足",
                    "start_date": window[0][0].isoformat() if window else None,
                    "end_date": window[-1][0].isoformat() if window else None,
                    "sample_count": len(window),
                    "return_pct": None,
                    "max_drawdown_pct": None,
                    "peak_date": None,
                    "trough_date": None,
                    "recovered_date": None,
                    "annualized_volatility_pct": None,
                }
            )
            continue

        ret_pct = round((window[-1][1] / window[0][1] - 1.0) * 100.0, 2)

        peak_val = window[0][1]
        peak_day = window[0][0]
        max_dd = 0.0
        dd_peak_day = window[0][0]
        dd_trough_day = window[0][0]
        dd_peak_val = window[0][1]
        dd_trough_idx = 0

        for idx, (pt_day, pt_val, _) in enumerate(window):
            if pt_val > peak_val:
                peak_val = pt_val
                peak_day = pt_day
            if peak_val > 0:
                dd = (peak_val - pt_val) / peak_val * 100.0
                if dd > max_dd:
                    max_dd = dd
                    dd_peak_day = peak_day
                    dd_trough_day = pt_day
                    dd_peak_val = peak_val
                    dd_trough_idx = idx

        recovered_date: str | None = None
        if max_dd > 0:
            for pt_day, pt_val, _ in window[dd_trough_idx + 1 :]:
                if pt_val >= dd_peak_val:
                    recovered_date = pt_day.isoformat()
                    break

        daily_returns: list[float] = []
        for idx in range(1, len(window)):
            prev_v = window[idx - 1][1]
            curr_v = window[idx][1]
            if prev_v > 0:
                daily_returns.append(curr_v / prev_v - 1.0)

        ann_vol: float | None = None
        if len(daily_returns) >= 15:
            mean_r = sum(daily_returns) / len(daily_returns)
            variance = sum((r - mean_r) ** 2 for r in daily_returns) / (len(daily_returns) - 1)
            ann_vol = round(math.sqrt(variance) * math.sqrt(252.0) * 100.0, 2)

        results.append(
            {
                "key": key,
                "label": label,
                "status": "ok",
                "reason": None,
                "start_date": window[0][0].isoformat(),
                "end_date": window[-1][0].isoformat(),
                "sample_count": len(window),
                "return_pct": ret_pct,
                "max_drawdown_pct": round(max_dd, 2),
                "peak_date": dd_peak_day.isoformat() if max_dd > 0 else None,
                "trough_date": dd_trough_day.isoformat() if max_dd > 0 else None,
                "recovered_date": recovered_date,
                "annualized_volatility_pct": ann_vol,
            }
        )

    return results


def infer_share_class(name: str | None) -> str:
    text = (name or "").strip()
    if not text:
        return "未知"
    # Match trailing or before-currency class tokens like 'C人民币', '(QDII)C', '混合A'
    m = re.search(r"([A-Za-z])(?:类|份额|人民币|美元(?:现汇|现钞)?|港元)?$", text)
    if m and m.group(1).upper() in {"A", "C", "E", "D", "I", "Y", "H"}:
        return f"{m.group(1).upper()}类"
    if re.search(r"C类", text):
        return "C类"
    if re.search(r"A类", text):
        return "A类"
    return "单份额/未标明"


def infer_currency_label(name: str | None) -> str:
    text = (name or "").strip()
    if "美元" in text:
        return "USD"
    if "港元" in text or "港币" in text:
        return "HKD"
    return "CNY"


def _stock_market_label(code: str, texch: str | None, newtexch: str | None, *, is_qdii: bool) -> str:
    nt = (newtexch or "").strip()
    tx = (texch or "").strip()
    if nt in {"105", "106", "107"} or tx == "7":
        return "美股"
    if nt in {"116", "128"} or tx == "5":
        return "港股"
    if nt in {"0", "1", "2"} or tx in {"1", "2"}:
        return "A股"
    if code.startswith("JP"):
        return "日本"
    if code.startswith(("DE", "FR", "NL", "CH", "GB", "EU")):
        return "欧洲"
    if not is_qdii and code.isdigit() and len(code) == 6:
        return "A股"
    if code.isdigit() and len(code) == 5:
        return "港股"
    if re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,6}", code):
        return "海外/美股"
    return "其他"


def classify_fund_profile(
    *,
    code: str,
    name: str,
    ftype: str | None,
    benchmark_name: str | None,
    index_code: str | None,
    index_name: str | None,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Normalize fund category, QDII flag, share class, and direction bucket."""
    name_t = name or ""
    ftype_t = ftype or ""
    bench_t = benchmark_name or ""
    idx_t = f"{index_code or ''} {index_name or ''}"
    meta_type = str((metadata or {}).get("fund_type") or "")
    combined = f"{name_t} {ftype_t} {bench_t} {idx_t}"

    is_qdii = (
        "QDII" in name_t.upper()
        or "QDII" in ftype_t.upper()
        or "海外" in ftype_t
        or meta_type.startswith("qdii_")
    )
    is_gold = (
        ("黄金" in name_t and "珠宝" not in name_t and "股" not in name_t and "矿" not in name_t)
        or "AU9999" in combined.upper()
        or "黄金现货" in bench_t
        or meta_type == "domestic_commodity"
    )
    is_bond = (
        "债" in ftype_t
        or "固收" in ftype_t
        or meta_type == "domestic_bond"
        or ("债" in name_t and "可转债" not in name_t and "股票" not in ftype_t and "偏股" not in ftype_t)
    )
    is_index = (
        "指数" in ftype_t
        or "ETF" in name_t.upper()
        or "联接" in name_t
        or "指数" in name_t
        or bool(index_code)
        or meta_type in {"domestic_index", "qdii_index", "hk_connect"}
    )

    if "货币" in ftype_t:
        category = "other"
        category_label = ftype_t
    elif is_gold:
        category = "gold"
        category_label = "黄金基金"
    elif is_bond:
        category = "bond"
        category_label = "指数债券基金" if is_index else "债券基金"
    elif is_index:
        category = "index"
        category_label = "QDII 指数基金" if is_qdii else "指数基金"
    elif any(k in ftype_t for k in ("混合", "股票", "QDII")) or meta_type in {
        "domestic_hybrid",
        "domestic_equity",
        "qdii_hybrid",
        "qdii_equity",
    }:
        category = "active"
        category_label = "QDII 主动权益" if is_qdii else "主动权益基金"
    else:
        category = "other"
        category_label = ftype_t or "其他基金"

    # Direction bucket for same-direction comparison (加仓原有 vs 换一只)
    if category == "other":
        direction_key, direction_label = "other", "方向待核对"
    elif is_gold:
        direction_key, direction_label = "gold_spot", "黄金现货"
    elif is_bond:
        if any(k in combined for k in ("短债", "超短债", "1年以下", "中短债")):
            direction_key, direction_label = "cn_short_bond", "境内短债"
        else:
            direction_key, direction_label = "cn_rate_bond", "境内中长期债券"
    elif any(k in combined for k in ("港股通互联网", "恒生科技", "恒生互联网", "香港互联网")):
        direction_key, direction_label = "hk_internet", "港股科技与互联网"
    elif any(k in combined for k in ("标普500", "S&P 500", "SP500", "SPX")):
        direction_key, direction_label = "us_sp500", "美股标普500宽基"
    elif any(k in combined for k in ("纳斯达克", "纳指", "NDX", "NASDAQ")):
        direction_key, direction_label = "us_nasdaq_tech", "美股纳指/海外科技"
    elif is_qdii:
        if any(k in combined for k in ("新兴市场", "亚太", "印度", "越南")):
            direction_key, direction_label = "global_em_qdii", "海外新兴市场 QDII"
        else:
            direction_key, direction_label = "global_qdii_equity", "全球主动科技/制造 QDII"
    elif any(k in combined for k in ("红利低波", "中证红利", "高股息")):
        direction_key, direction_label = "cn_dividend", "A股红利低波"
    elif "银行" in combined and ("指数" in combined or "ETF" in combined.upper()):
        direction_key, direction_label = "cn_bank", "A股银行板块"
    elif any(k in combined for k in ("沪深300", "中证A500", "中证500", "上证50")):
        direction_key, direction_label = "cn_broad_index", "A股宽基指数"
    elif any(k in combined for k in ("半导体", "芯片", "集成电路", "数字经济", "科技", "TMT", "人工智能")):
        direction_key, direction_label = "cn_tech_equity", "A股科技成长"
    elif any(k in combined for k in ("黄金", "珠宝", "贵金属", "有色")):
        direction_key, direction_label = "cn_precious_metal_equity", "贵金属与周期权益"
    elif category == "active":
        direction_key, direction_label = "cn_active_equity", "A 股主动权益"
    else:
        direction_key, direction_label = "other", "方向待核对"

    # Override from public catalog peer_group if exact code exists for consistency
    catalog_spec = next((c for c in DEFAULT_PUBLIC_CATALOG.candidates if c.code == code), None)

    return {
        "fund_category": category,
        "fund_category_label": category_label,
        "is_qdii": is_qdii,
        "is_index": is_index,
        "is_bond": is_bond,
        "is_gold": is_gold,
        "share_class": infer_share_class(name_t),
        "currency": infer_currency_label(name_t),
        "direction_key": direction_key,
        "direction_label": direction_label,
        "catalog_peer_group": catalog_spec.peer_group if catalog_spec else None,
    }


def _match_redemption_rate(tiers: Sequence[Mapping[str, Any]], holding_days: int) -> Decimal | None:
    if not tiers:
        return None
    for tier in tiers:
        min_d = tier.get("min_days")
        max_d = tier.get("max_days")
        rate = _decimal_or_none(tier.get("rate_pct"))
        if rate is None:
            continue
        ge_ok = min_d is None or holding_days >= int(min_d)
        lt_ok = max_d is None or holding_days < int(max_d)
        if ge_ok and lt_ok:
            return rate
    return None


def _small_order_purchase_rates(tiers: Sequence[Mapping[str, Any]]) -> tuple[Decimal | None, Decimal | None]:
    """Return (original_pct, discount_ref_pct) for typical retail tier (< 100w)."""
    if not tiers:
        return (None, None)
    first = tiers[0]
    orig = _decimal_or_none(first.get("original_rate_pct"))
    disc = _decimal_or_none(first.get("discount_ref_rate_pct"))
    if orig is None and first.get("original_fixed_yuan") is None:
        return (None, None)
    if disc is None and orig is not None:
        disc = (orig * Decimal("0.1")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if orig > 0 else Decimal("0")
    return (orig, disc)


def compute_share_class_comparison(
    *,
    current_code: str,
    current_name: str,
    current_share_class: str,
    current_fees: Mapping[str, Any],
    sibling: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Compare A-class vs C-class estimated total fee rate across holding horizons using Decimal."""
    cur_class = current_share_class
    if cur_class not in {"A类", "C类"}:
        return {
            "status": "not_applicable",
            "reason": f"当前基金份额类别为「{cur_class}」，不适用 A/C 份额对比。",
            "current_code": current_code,
            "current_share_class": cur_class,
            "sibling": None,
            "horizons": [],
            "breakeven_days_discount": None,
            "breakeven_days_original": None,
            "notice": ALIPAY_FEE_LIMIT_NOTICE,
        }

    if sibling is None:
        return {
            "status": "sibling_not_found",
            "reason": "暂未匹配到同基金的对应 A/C 份额（或为单份额基金），请核对基金招募说明书。",
            "current_code": current_code,
            "current_share_class": cur_class,
            "sibling": None,
            "horizons": [],
            "breakeven_days_discount": None,
            "breakeven_days_original": None,
            "notice": ALIPAY_FEE_LIMIT_NOTICE,
        }

    if cur_class == "A类":
        a_info = {"code": current_code, "name": current_name, "fees": current_fees}
        c_info = {"code": sibling["code"], "name": sibling["name"], "fees": sibling["fees"]}
    else:
        c_info = {"code": current_code, "name": current_name, "fees": current_fees}
        a_info = {"code": sibling["code"], "name": sibling["name"], "fees": sibling["fees"]}

    a_annual = _decimal_or_none(a_info["fees"].get("total_annual_fee_pct"))
    c_annual = _decimal_or_none(c_info["fees"].get("total_annual_fee_pct"))
    a_buy_orig, a_buy_disc = _small_order_purchase_rates(a_info["fees"].get("purchase_tiers") or [])
    c_buy_orig, c_buy_disc = _small_order_purchase_rates(c_info["fees"].get("purchase_tiers") or [])
    a_red_tiers = a_info["fees"].get("redemption_tiers") or []
    c_red_tiers = c_info["fees"].get("redemption_tiers") or []
    incomplete_reason = "A 类或 C 类的运作费、申购费或赎回分档资料不足，暂无法试算。"

    if any(rate is None for rate in (a_annual, c_annual, a_buy_orig, c_buy_orig)) or not (a_red_tiers and c_red_tiers):
        return {
            "status": "fee_incomplete",
            "reason": incomplete_reason,
            "current_code": current_code,
            "current_share_class": cur_class,
            "sibling": {
                "code": sibling["code"],
                "name": sibling["name"],
                "share_class": sibling["share_class"],
            },
            "horizons": [],
            "breakeven_days_discount": None,
            "breakeven_days_original": None,
            "notice": ALIPAY_FEE_LIMIT_NOTICE,
        }

    days_per_year = Decimal("365")
    service_days = c_info["fees"].get("_sales_service_days")
    service_rate = _decimal_or_none(c_info["fees"].get("sales_service_fee_pct"))

    def c_holding_fee(days: int) -> Decimal:
        fee = c_annual * days
        if service_days is not None and service_rate is not None and days > service_days:
            fee -= service_rate * (days - service_days)
        return fee / days_per_year

    horizons: list[dict[str, Any]] = []
    for days, label in HOLDING_HORIZON_DAYS:
        d_dec = Decimal(str(days))
        a_red = _match_redemption_rate(a_red_tiers, days)
        c_red = _match_redemption_rate(c_red_tiers, days)
        if a_red is None or c_red is None:
            continue
        a_hold_fee = (a_annual * d_dec / days_per_year)
        c_hold_fee = c_holding_fee(days)
        a_total_disc = a_buy_disc + a_hold_fee + a_red
        a_total_orig = a_buy_orig + a_hold_fee + a_red
        c_total = c_buy_disc + c_hold_fee + c_red

        diff_disc = a_total_disc - c_total
        if abs(diff_disc) < Decimal("0.005"):
            favored = "tie"
        elif diff_disc < 0:
            favored = "A类"
        else:
            favored = "C类"

        horizons.append(
            {
                "days": days,
                "label": label,
                "a_total_discount_pct": float(Decimal(_round_dec(a_total_disc, "0.01"))),
                "a_total_original_pct": float(Decimal(_round_dec(a_total_orig, "0.01"))),
                "c_total_pct": float(Decimal(_round_dec(c_total, "0.01"))),
                "a_redemption_pct": float(a_red),
                "c_redemption_pct": float(c_red),
                "favored_discount": favored,
            }
        )

    def _find_breakeven(a_buy: Decimal, c_buy: Decimal) -> int | None:
        # Start at the end because a later redemption tier can reverse an earlier crossing.
        for d in range(1825, 6, -1):
            a_red = _match_redemption_rate(a_red_tiers, d)
            c_red = _match_redemption_rate(c_red_tiers, d)
            if a_red is None or c_red is None:
                return None
            d_dec = Decimal(str(d))
            a_cost = a_buy + a_annual * d_dec / days_per_year + a_red
            c_cost = c_buy + c_holding_fee(d) + c_red
            if a_cost > c_cost:
                return d + 1 if d < 1825 else None
        return 7

    breakeven_disc = _find_breakeven(a_buy_disc, c_buy_disc)
    breakeven_orig = _find_breakeven(a_buy_orig, c_buy_orig)

    if breakeven_disc is not None:
        summary = f"按参考折扣估算，持有 {breakeven_disc} 天至 5 年期间，A 类总费均不高于 C 类。"
    else:
        summary = "费率随赎回分档变化，可按预计持有期查看试算结果。"
    if service_days is not None:
        summary = f"C 类销售服务费仅计前 {service_days} 天。" + summary

    return {
        "status": "ok" if horizons else "fee_incomplete",
        "reason": None if horizons else incomplete_reason,
        "summary": summary if horizons else None,
        "current_code": current_code,
        "current_share_class": cur_class,
        "a_class": {
            "code": a_info["code"],
            "name": a_info["name"],
            "annual_fee_pct": float(a_annual),
            "purchase_original_pct": float(a_buy_orig),
            "purchase_discount_ref_pct": float(a_buy_disc),
        },
        "c_class": {
            "code": c_info["code"],
            "name": c_info["name"],
            "annual_fee_pct": float(c_annual),
            "sales_service_fee_pct": c_info["fees"].get("sales_service_fee_pct"),
            "purchase_original_pct": float(c_buy_orig),
        },
        "sibling": {
            "code": sibling["code"],
            "name": sibling["name"],
            "share_class": sibling["share_class"],
        },
        "horizons": horizons,
        "breakeven_days_discount": breakeven_disc,
        "breakeven_days_original": breakeven_orig,
        "notice": ALIPAY_FEE_LIMIT_NOTICE,
    }


def _bond_risk_clues(
    *,
    name: str,
    benchmark_name: str | None,
    top_bonds: Sequence[Mapping[str, Any]],
    asset_allocation: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Extract objective duration & credit risk clues from disclosed benchmark, bond holdings, and leverage."""
    text_pool = " ".join(
        [name, benchmark_name or ""] + [str(b.get("name") or "") for b in top_bonds]
    )
    if any(k in text_pool for k in ("超长", "30年", "20-30年")):
        duration_clue = "偏长久期线索（涉及超长特别国债／超长期利率债，利率上行时净值回撤较大）"
    elif any(k in text_pool for k in ("7-10年", "5-10年", "10年", "长债")):
        duration_clue = "中长久期线索（基准或重仓涉及 5–10 年利率债）"
    elif any(k in text_pool for k in ("3-5年", "1-5年", "中债-总", "中证综合债")):
        duration_clue = "中久期线索（综合债或中期限利率债，实际久期可能随季报调整）"
    elif any(k in text_pool for k in ("短债", "超短债", "1年以下", "0-3年")):
        duration_clue = "偏短久期线索（短债／1 年以下口径，利率敏感度相对低）"
    else:
        duration_clue = "暂无法从简称与前五大重仓判断久期区间"

    rate_bond_keywords = ("国债", "国开", "农发", "进出", "贴现国债", "特别国债", "央行票据")
    top_total = 0.0
    rate_total = 0.0
    broken_count = 0
    for bond in top_bonds:
        w = _float_or_none(bond.get("weight_pct")) or 0.0
        top_total += w
        bname = str(bond.get("name") or "")
        if any(k in bname for k in rate_bond_keywords):
            rate_total += w
        if _clean_text(bond.get("is_broken")) not in {None, "否", "0"}:
            broken_count += 1

    bond_pct = _float_or_none((asset_allocation or {}).get("bond_pct"))
    leverage_note = (
        f"债券占净值比 {bond_pct:.2f}%（含正回购杠杆）"
        if bond_pct is not None and bond_pct > 100.5
        else (f"债券占净值比 {bond_pct:.2f}%" if bond_pct is not None else "债券占比待补齐")
    )

    if top_bonds and rate_total >= top_total * 0.8 and top_total >= 30.0:
        credit_clue = f"前五大重仓债合计 {top_total:.2f}%，以利率债为主（{rate_total:.2f}%），信用违约风险相对低；{leverage_note}"
    elif top_bonds and top_total < 15.0:
        credit_clue = f"前五大重仓债仅占 {top_total:.2f}%（分散持债，可能含信用债／短融中票，需结合季报债券品种表核查信用利差）；{leverage_note}"
    elif top_bonds:
        credit_clue = f"前五大重仓债合计 {top_total:.2f}%，其中利率债约 {rate_total:.2f}%；{leverage_note}"
    else:
        credit_clue = f"暂无前五大债券持仓明细；{leverage_note}"

    if broken_count > 0:
        credit_clue += f"；注意：重仓债存在违约/异常标记（{broken_count} 只）"

    return {
        "duration_clue": duration_clue,
        "duration_boundary_note": "公开接口未披露精确组合久期（年），请以基金最新季报／年报利率敏感度附注核对。",
        "credit_risk_clue": credit_clue,
        "bond_leverage_pct": bond_pct,
        "top5_bond_weight_pct": round(top_total, 2) if top_bonds else None,
        "top5_rate_bond_weight_pct": round(rate_total, 2) if top_bonds else None,
    }


def _active_style_drift_assessment(
    industry_quarters: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Assess industry style stability across recent quarterly filings."""
    valid = [q for q in industry_quarters if q.get("report_period") and q.get("items")]
    if len(valid) < 2:
        return {
            "status": "insufficient_data",
            "label": "季度行业样本不足，暂无法判断风格是否漂移",
            "quarters_compared": len(valid),
            "details": None,
        }

    top_weights = [
        {str(item["name"]): float(item["weight_pct"]) for item in q["items"][:3] if item.get("weight_pct") is not None}
        for q in valid
    ]
    sectors = set().union(*top_weights)
    common_sectors = set(top_weights[0]).intersection(*top_weights[1:])
    max_shift = max(
        (max(q.get(name, 0.0) for q in top_weights) - min(q.get(name, 0.0) for q in top_weights) for name in sectors),
        default=0.0,
    )
    leaders = [q["items"][0]["name"] for q in valid]
    lead_same = len(set(leaders)) == 1

    if lead_same and len(common_sectors) >= 2 and max_shift <= 15.0:
        status = "stable"
        label = f"近 {len(valid)} 期季报主行业保持稳定（第一大行业均为「{leaders[0]}」）"
    elif not lead_same:
        status = "shifted"
        label = f"近 {len(valid)} 期季报的第一大行业有变化（{' → '.join(reversed(leaders))}）"
    elif max_shift >= 25.0:
        status = "shifted"
        label = f"近 {len(valid)} 期季报行业配置变化较大（单行业最大变动约 {max_shift:.1f} 个百分点）"
    else:
        status = "moderate_change"
        label = f"近 {len(valid)} 期季报主行业有阶段性轮动（单行业最大变动约 {max_shift:.1f} 个百分点）"

    return {
        "status": status,
        "label": label,
        "quarters_compared": len(valid),
        "latest_period": valid[0]["report_period"],
        "oldest_period": valid[-1]["report_period"],
        "details": " → ".join(
            f"{q['report_period']} {q['items'][0]['name']}（{q['items'][0]['weight_pct']}%）"
            for q in reversed(valid)
        ),
    }


def _normalize_stock_key(code: str, name: str) -> str:
    clean_code = re.sub(r"\s+", "", (code or "").upper())
    if clean_code and clean_code not in {"--", "NONE"}:
        # Strip leading exchange prefixes if any, keep ticker/digits
        if clean_code.isdigit():
            return clean_code.zfill(5) if len(clean_code) <= 5 else clean_code
        return clean_code
    return re.sub(r"\s+", "", (name or "").upper())


def _normalize_benchmark_signature(text: str | None) -> str:
    # Keep every component, weight and currency in a composite benchmark.
    return re.sub(r"\s+", "", (text or "").translate(str.maketrans("＋×（）％", "+*()%"))).casefold()


def compute_portfolio_overlap(
    *,
    target_dossier: Mapping[str, Any],
    holding_rows: Sequence[Mapping[str, Any]],
    holding_dossiers: Mapping[str, Mapping[str, Any]],
    metadata_by_code: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Check overlap between target fund and current real holdings across index, benchmark, and top holdings."""
    target_code = str(target_dossier.get("code") or "")
    t_basic = target_dossier.get("basic") or {}
    t_disc = target_dossier.get("holdings_disclosure") or {}
    t_index_code = _clean_text(t_basic.get("index_code"))
    t_bench_sig = _normalize_benchmark_signature(t_basic.get("benchmark_name"))
    t_linkage_spec = FUND_MARKET_LINKAGE_REGISTRY.get(target_code)
    t_components = t_linkage_spec.components if t_linkage_spec else ()
    t_tracked_symbols = {c.quote_symbol for c in t_components if c.tracking_kind == "passive_track"}
    t_link_symbols = {c.quote_symbol for c in t_components}
    t_report_period = t_disc.get("report_period")
    t_stocks = t_disc.get("top_stocks") or []
    t_bonds = t_disc.get("top_bonds") or []
    t_stock_map = {
        _normalize_stock_key(str(s.get("code") or ""), str(s.get("name") or "")): s
        for s in t_stocks
    }
    t_bond_map = {
        _normalize_stock_key(str(b.get("code") or ""), str(b.get("name") or "")): b
        for b in t_bonds
    }

    matches: list[dict[str, Any]] = []
    missing_dossier_codes: list[str] = []

    for row in holding_rows:
        h_code = str(row.get("code") or "").strip()
        if not h_code or h_code == target_code or row.get("is_cash_asset"):
            continue
        h_name = str(row.get("name") or h_code)
        h_dossier = holding_dossiers.get(h_code)
        h_meta = (metadata_by_code or {}).get(h_code) or INITIAL_FUND_METADATA.get(h_code)
        h_meta_bench = (
            h_meta.benchmark_name if hasattr(h_meta, "benchmark_name")
            else (h_meta.get("benchmark_name") if isinstance(h_meta, Mapping) else None)
        )
        h_basic = (h_dossier or {}).get("basic") or {}
        h_disc = (h_dossier or {}).get("holdings_disclosure") or {}
        h_index_code = _clean_text(h_basic.get("index_code"))
        h_bench_name = _clean_text(h_basic.get("benchmark_name")) or _clean_text(h_meta_bench)
        h_bench_sig = _normalize_benchmark_signature(h_bench_name)
        h_linkage_spec = FUND_MARKET_LINKAGE_REGISTRY.get(h_code)
        h_components = h_linkage_spec.components if h_linkage_spec else ()
        h_tracked_symbols = {c.quote_symbol for c in h_components if c.tracking_kind == "passive_track"}
        h_link_symbols = {c.quote_symbol for c in h_components}

        if h_dossier is None:
            missing_dossier_codes.append(h_code)

        same_index = (
            t_index_code.casefold() == h_index_code.casefold()
            if t_index_code and h_index_code
            else bool(t_tracked_symbols & h_tracked_symbols)
        )
        same_benchmark = bool(t_bench_sig and t_bench_sig == h_bench_sig)

        # Top stocks overlap
        h_stocks = h_disc.get("top_stocks") or []
        h_stock_map = {
            _normalize_stock_key(str(s.get("code") or ""), str(s.get("name") or "")): s
            for s in h_stocks
        }
        shared_stocks: list[dict[str, Any]] = []
        overlap_weight_min_sum = 0.0
        for key in sorted(set(t_stock_map) & set(h_stock_map)):
            ts = t_stock_map[key]
            hs = h_stock_map[key]
            tw = _float_or_none(ts.get("weight_pct"))
            hw = _float_or_none(hs.get("weight_pct"))
            if tw is not None and hw is not None:
                overlap_weight_min_sum += min(tw, hw)
            shared_stocks.append(
                {
                    "code": ts.get("code") or hs.get("code"),
                    "name": ts.get("name") or hs.get("name"),
                    "target_weight_pct": tw,
                    "holding_weight_pct": hw,
                }
            )
        shared_stocks.sort(
            key=lambda x: -(min(x["target_weight_pct"] or 0.0, x["holding_weight_pct"] or 0.0))
        )

        # Top bonds overlap
        h_bonds = h_disc.get("top_bonds") or []
        h_bond_map = {
            _normalize_stock_key(str(b.get("code") or ""), str(b.get("name") or "")): b
            for b in h_bonds
        }
        shared_bonds: list[dict[str, Any]] = []
        for key in sorted(set(t_bond_map) & set(h_bond_map)):
            tb = t_bond_map[key]
            hb = h_bond_map[key]
            shared_bonds.append(
                {
                    "code": tb.get("code") or hb.get("code"),
                    "name": tb.get("name") or hb.get("name"),
                    "target_weight_pct": _float_or_none(tb.get("weight_pct")),
                    "holding_weight_pct": _float_or_none(hb.get("weight_pct")),
                }
            )

        if not (same_index or same_benchmark or shared_stocks or shared_bonds):
            continue

        reasons: list[str] = []
        if same_index:
            reasons.append("跟踪同一指数")
        elif same_benchmark:
            reasons.append("采用同一业绩比较基准")
        elif t_link_symbols & h_link_symbols:
            reasons.append("共享部分行情参考")
        if shared_stocks:
            reasons.append(f"季报前十大重仓股重合 {len(shared_stocks)} 只")
        if shared_bonds:
            reasons.append(f"季报前五大重仓债重合 {len(shared_bonds)} 只")

        if same_index or len(shared_stocks) >= 4 or overlap_weight_min_sum >= 15.0 or len(shared_bonds) >= 3:
            level = "high"
            level_label = "高度重叠"
        elif same_benchmark or len(shared_stocks) >= 2 or overlap_weight_min_sum >= 5.0 or shared_bonds:
            level = "medium"
            level_label = "部分重叠"
        else:
            level = "low"
            level_label = "轻度重叠"

        h_report_period = h_disc.get("report_period")
        period_mismatch = bool(t_report_period and h_report_period and t_report_period != h_report_period)
        matches.append(
            {
                "code": h_code,
                "name": h_name,
                "level": level,
                "level_label": level_label,
                "same_index": same_index,
                "same_benchmark": same_benchmark,
                "reasons": reasons,
                "shared_stock_count": len(shared_stocks),
                "shared_stocks": shared_stocks,
                "shared_stock_weight_est_pct": round(overlap_weight_min_sum, 2) if shared_stocks else None,
                "shared_bonds": shared_bonds,
                "target_report_period": t_report_period,
                "holding_report_period": h_report_period,
                "report_period_mismatch": period_mismatch,
            }
        )

    level_rank = {"high": 0, "medium": 1, "low": 2}
    matches.sort(
        key=lambda m: (
            level_rank.get(m["level"], 9),
            -m["shared_stock_count"],
            -(m["shared_stock_weight_est_pct"] or 0.0),
            m["code"],
        )
    )

    if any(m["level"] == "high" for m in matches):
        overall_level = "high"
        overall_label = "与已有持仓存在高度重叠"
    elif any(m["level"] == "medium" for m in matches):
        overall_level = "medium"
        overall_label = "与已有持仓存在部分重叠"
    elif matches:
        overall_level = "low"
        overall_label = "与已有持仓仅轻度重合"
    elif missing_dossier_codes and not holding_dossiers:
        overall_level = "unknown"
        overall_label = "持仓档案尚未补齐，暂仅核对基础基准"
    else:
        overall_level = "none"
        overall_label = "与当前已核对持仓未发现明显重叠"

    return {
        "overall_level": overall_level,
        "overall_label": overall_label,
        "checked_holding_count": len([r for r in holding_rows if not r.get("is_cash_asset") and str(r.get("code") or "") != target_code]),
        "missing_dossier_count": len(missing_dossier_codes),
        "missing_dossier_codes": missing_dossier_codes,
        "matches": matches,
        "basis_note": "按跟踪指数、业绩基准与最新季报前十大重仓股／前五大重仓债核对；季报存在滞后，仅供参考。",
    }


def _dossier_comparison_row(
    dossier: Mapping[str, Any],
    *,
    is_held: bool,
    is_target: bool = False,
) -> dict[str, Any]:
    basic = dossier.get("basic") or {}
    fees = dossier.get("fees") or {}
    perf = {item["key"]: item for item in (dossier.get("performance_metrics") or [])}
    managers = dossier.get("managers") or []
    lead_mgr = managers[0] if managers else None
    type_eval = dossier.get("type_evaluation") or {}
    return {
        "code": dossier.get("code"),
        "name": basic.get("name") or dossier.get("code"),
        "share_class": basic.get("share_class"),
        "fund_category": basic.get("fund_category"),
        "fund_category_label": basic.get("fund_category_label"),
        "is_qdii": bool(basic.get("is_qdii")),
        "is_held": is_held,
        "is_target": is_target,
        "direction_key": basic.get("direction_key"),
        "direction_label": basic.get("direction_label"),
        "benchmark_name": basic.get("benchmark_name"),
        "fund_size_billion": basic.get("fund_size_billion"),
        "fund_size_date": basic.get("fund_size_date"),
        "total_annual_fee_pct": fees.get("total_annual_fee_pct"),
        "management_fee_pct": fees.get("management_fee_pct"),
        "custody_fee_pct": fees.get("custody_fee_pct"),
        "sales_service_fee_pct": fees.get("sales_service_fee_pct"),
        "tracking_error_pct": basic.get("tracking_error_pct"),
        "purchase_status": basic.get("purchase_status"),
        "daily_limit_text": basic.get("daily_limit_text"),
        "return_1m_pct": (perf.get("1m") or {}).get("return_pct"),
        "return_3m_pct": (perf.get("3m") or {}).get("return_pct"),
        "return_1y_pct": (perf.get("1y") or {}).get("return_pct"),
        "return_3y_pct": (perf.get("3y") or {}).get("return_pct"),
        "max_drawdown_1y_pct": (perf.get("1y") or {}).get("max_drawdown_pct"),
        "max_drawdown_3y_pct": (perf.get("3y") or {}).get("max_drawdown_pct"),
        "manager_name": lead_mgr.get("name") if lead_mgr else None,
        "manager_tenure_years": lead_mgr.get("tenure_years") if lead_mgr else None,
        "duration_clue": (type_eval.get("bond") or {}).get("duration_clue"),
        "credit_risk_clue": (type_eval.get("bond") or {}).get("credit_risk_clue"),
        "style_drift_label": (type_eval.get("active") or {}).get("style_drift", {}).get("label"),
        "report_period": (dossier.get("holdings_disclosure") or {}).get("report_period"),
        "fetched_at": dossier.get("fetched_at"),
    }


def build_peer_comparison(
    *,
    target_dossier: Mapping[str, Any],
    holding_codes: set[str],
    available_dossiers: Mapping[str, Mapping[str, Any]],
    extra_codes: Sequence[str] = (),
) -> dict[str, Any]:
    """Compare target fund against same-direction held funds and public peers (加仓原有 vs 换一只)."""
    t_code = str(target_dossier.get("code") or "")
    t_basic = target_dossier.get("basic") or {}
    t_dir = t_basic.get("direction_key")
    t_dir_label = t_basic.get("direction_label") or "同类方向"
    t_cat = t_basic.get("fund_category") or "other"
    t_is_qdii = bool(t_basic.get("is_qdii"))

    metric_focus: list[str] = []
    if t_cat == "index":
        metric_focus = ["年化运作费", "跟踪误差", "基金规模", "近1年收益与最大回撤"]
    elif t_cat == "active":
        metric_focus = ["基金经理任职年限", "风格是否漂移", "近1年/3年收益与最大回撤", "年化运作费"]
    elif t_cat == "bond":
        metric_focus = ["久期线索", "信用与杠杆风险", "近1年/3年最大回撤", "年化运作费"]
    elif t_cat == "gold":
        metric_focus = ["对黄金现货跟踪误差", "年化运作费", "基金规模", "近1年收益与最大回撤"]
    else:
        metric_focus = ["年化运作费", "基金规模", "近1年收益与最大回撤"]
    if t_is_qdii:
        metric_focus.append("汇率折算与单日限购")

    items: list[dict[str, Any]] = [
        _dossier_comparison_row(target_dossier, is_held=t_code in holding_codes, is_target=True)
    ]
    seen = {t_code}
    same_direction_codes = {
        code
        for code, dossier in available_dossiers.items()
        if t_dir and t_dir != "other" and t_cat != "other"
        and (dossier.get("basic") or {}).get("direction_key") == t_dir
        and (dossier.get("basic") or {}).get("fund_category") != "other"
    }

    # Priority 1: explicit extra codes
    for code in extra_codes:
        c = str(code).strip()
        if c and c not in seen and c in available_dossiers:
            items.append(_dossier_comparison_row(available_dossiers[c], is_held=c in holding_codes))
            seen.add(c)

    # Priority 2: same-direction held funds
    held_peers = [
        (code, dos)
        for code, dos in available_dossiers.items()
        if code not in seen
        and code in holding_codes
        and code in same_direction_codes
    ]
    held_peers.sort(key=lambda pair: pair[0])
    for code, dos in held_peers[:3]:
        items.append(_dossier_comparison_row(dos, is_held=True))
        seen.add(code)

    # Priority 3: same-direction non-held cached / catalog peers (including A/C sibling)
    other_peers = [
        (code, dos)
        for code, dos in available_dossiers.items()
        if code not in seen
        and code not in holding_codes
        and code in same_direction_codes
    ]
    other_peers.sort(key=lambda pair: pair[0])
    for code, dos in other_peers[:3]:
        if len(items) >= 6:
            break
        items.append(_dossier_comparison_row(dos, is_held=False))
        seen.add(code)

    # Build concise objective takeaway comparing existing holding vs switching/adding
    held_in_group = [item for item in items if item["is_held"] and item["code"] in same_direction_codes]
    non_held_in_group = [item for item in items if not item["is_held"] and item["code"] in same_direction_codes]
    notes: list[str] = []
    if len(items) >= 2:
        priced = [item for item in items if item.get("total_annual_fee_pct") is not None]
        if len(priced) >= 2:
            cheapest = min(priced, key=lambda x: float(x["total_annual_fee_pct"]))
            priciest = max(priced, key=lambda x: float(x["total_annual_fee_pct"]))
            if cheapest["code"] != priciest["code"]:
                diff_bp = round((float(priciest["total_annual_fee_pct"]) - float(cheapest["total_annual_fee_pct"])) * 100)
                if diff_bp > 0:
                    notes.append(
                        f"运作费差异：{cheapest['code']} 年化 {cheapest['total_annual_fee_pct']:.2f}% 最低，"
                        f"较 {priciest['code']}（{priciest['total_annual_fee_pct']:.2f}%）低约 {diff_bp} bp。"
                    )
        if t_code not in holding_codes and held_in_group:
            held_names = "、".join(f"{h['code']}({h['name']})" for h in held_in_group[:2])
            notes.append(
                f"当前已持有同方向基金 {held_names}；换新基金前建议先核对上方重叠度、限购额与 A/C 持有期费率差异。"
            )
        elif t_code in holding_codes and non_held_in_group:
            peer_names = "、".join(f"{p['code']}({p['name']})" for p in non_held_in_group[:2])
            notes.append(
                f"已列入同方向备选 {peer_names}，可对照费率、跟踪误差、规模与回撤权衡加仓原基金或切换。"
            )
    elif t_dir and t_dir != "other" and t_cat != "other":
        notes.append("当前档案缓存中暂无其他同方向基金，可搜索另一只基金加入对比或先同步持仓与候选档案。")

    return {
        "direction_key": t_dir,
        "direction_label": t_dir_label,
        "fund_category": t_cat,
        "is_qdii": t_is_qdii,
        "metric_focus": metric_focus,
        "items": items,
        "takeaways": notes,
        "notice": ALIPAY_FEE_LIMIT_NOTICE,
    }


def _build_type_evaluation(
    *,
    basic: Mapping[str, Any],
    fees: Mapping[str, Any],
    perf_metrics: Sequence[Mapping[str, Any]],
    managers: Sequence[Mapping[str, Any]],
    holdings_disclosure: Mapping[str, Any],
    industry_quarters: Sequence[Mapping[str, Any]],
    linkage: Mapping[str, Any] | None,
) -> dict[str, Any]:
    cat = str(basic.get("fund_category") or "other")
    is_qdii = bool(basic.get("is_qdii"))
    perf_map = {item["key"]: item for item in perf_metrics}
    y1 = perf_map.get("1y") or {}
    y3 = perf_map.get("3y") or {}

    evaluation: dict[str, Any] = {
        "primary_category": cat,
        "primary_category_label": basic.get("fund_category_label"),
        "is_qdii": is_qdii,
    }

    if cat == "index":
        evaluation["index"] = {
            "total_annual_fee_pct": fees.get("total_annual_fee_pct"),
            "tracking_error_pct": basic.get("tracking_error_pct"),
            "tracking_error_note": (
                f"公开披露跟踪误差 {basic['tracking_error_pct']:.4f}%"
                if basic.get("tracking_error_pct") is not None
                else "新发基金或公开接口未披露跟踪误差，保留未知"
            ),
            "fund_size_billion": basic.get("fund_size_billion"),
            "fund_size_date": basic.get("fund_size_date"),
            "index_code": basic.get("index_code"),
            "index_name": basic.get("index_name"),
            "target_etf": holdings_disclosure.get("etf_penetration"),
        }
    elif cat == "active":
        lead = managers[0] if managers else None
        style_drift = _active_style_drift_assessment(industry_quarters)
        excess_note = (
            linkage.get("excess_return_note")
            if isinstance(linkage, Mapping) and linkage.get("excess_return_note")
            else "复合基准或外币基准未做汇率/权重折算，如需精确超额请对照基金定期报告「净值增长率与业绩比较基准对比」表。"
        )
        evaluation["active"] = {
            "lead_manager_name": lead.get("name") if lead else None,
            "lead_manager_start_date": lead.get("start_date") if lead else None,
            "lead_manager_tenure_years": lead.get("tenure_years") if lead else None,
            "lead_manager_return_pct": lead.get("tenure_return_pct") if lead else None,
            "manager_count": len(managers),
            "return_1y_pct": y1.get("return_pct"),
            "return_3y_pct": y3.get("return_pct"),
            "max_drawdown_1y_pct": y1.get("max_drawdown_pct"),
            "excess_return_note": excess_note,
            "style_drift": style_drift,
        }
    elif cat == "bond":
        clues = _bond_risk_clues(
            name=str(basic.get("name") or ""),
            benchmark_name=basic.get("benchmark_name"),
            top_bonds=holdings_disclosure.get("top_bonds") or [],
            asset_allocation=holdings_disclosure.get("asset_allocation"),
        )
        evaluation["bond"] = {
            **clues,
            "max_drawdown_1m_pct": (perf_map.get("1m") or {}).get("max_drawdown_pct"),
            "max_drawdown_1y_pct": y1.get("max_drawdown_pct"),
            "max_drawdown_3y_pct": y3.get("max_drawdown_pct"),
            "annualized_volatility_1y_pct": y1.get("annualized_volatility_pct"),
        }
    elif cat == "gold":
        evaluation["gold"] = {
            "spot_benchmark": basic.get("benchmark_name") or "上金所 Au9999 黄金现货",
            "tracking_error_pct": basic.get("tracking_error_pct"),
            "total_annual_fee_pct": fees.get("total_annual_fee_pct"),
            "fund_size_billion": basic.get("fund_size_billion"),
            "target_etf": holdings_disclosure.get("etf_penetration"),
            "spot_tracking_note": "黄金 ETF 联接通过目标 ETF 跟踪境内人民币黄金现货（Au9999），区别于黄金股票基金，夜盘波动于次日净值体现。",
        }

    if is_qdii:
        fx_pairs = [fx.get("pair") for fx in ((linkage or {}).get("fx_references") or []) if fx.get("pair")]
        if not fx_pairs:
            bench_text = str(basic.get("benchmark_name") or "")
            if any(k in bench_text for k in ("标普", "纳斯达克", "美国", "美元")):
                fx_pairs = ["USD/CNY"]
            elif any(k in bench_text for k in ("恒生", "港股", "香港")):
                fx_pairs = ["HKD/CNY"]
            else:
                fx_pairs = ["多币种/USD 等外币折算"]
        evaluation["qdii"] = {
            "fx_exposure": fx_pairs,
            "fx_note": "QDII 人民币份额承担外币资产涨跌与汇率折算双重波动，外币指数涨跌与汇率变动不可直接相加。",
            "purchase_status": basic.get("purchase_status"),
            "redemption_status": basic.get("redemption_status"),
            "daily_limit_text": basic.get("daily_limit_text"),
            "buy_confirm": basic.get("buy_confirm"),
            "sell_confirm": basic.get("sell_confirm"),
            "limit_notice": ALIPAY_FEE_LIMIT_NOTICE,
        }

    return evaluation


class FundDossierFetcher:
    """Fetch public fund dossier facts from Eastmoney public endpoints with strict provenance."""

    def __init__(
        self,
        *,
        timeout: float = 8.0,
        json_getter: JsonGetter | None = None,
        text_getter: TextGetter | None = None,
        fund_searcher: Callable[..., list[FundSearchHit]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.timeout = timeout
        self._json_getter = json_getter
        self._text_getter = text_getter
        self._fund_searcher = fund_searcher or search_public_funds
        self._clock = clock or (lambda: datetime.now(CHINA_TZ))

    def _get_json(self, url: str, params: Mapping[str, str], referer: str = "https://fund.eastmoney.com/") -> Mapping[str, Any]:
        if self._json_getter is not None:
            try:
                payload = self._json_getter(url, params)
            except Exception as exc:
                raise FundDataFetchError(f"failed to fetch {url}: {exc}") from exc
        else:
            full_url = f"{url}?{urlencode(params)}" if params else url
            req = Request(
                full_url,
                headers={
                    "User-Agent": BROWSER_USER_AGENT,
                    "Accept": "application/json",
                    "Referer": referer,
                },
            )
            try:
                with urlopen(req, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
            except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                raise FundDataFetchError(f"failed to fetch {url}: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise FundDataFetchError(f"unexpected JSON payload from {url}")
        return payload

    def _get_text(self, url: str, params: Mapping[str, str] | None = None, referer: str = "https://fundf10.eastmoney.com/") -> str:
        params = params or {}
        if self._text_getter is not None:
            try:
                return self._text_getter(url, params)
            except Exception as exc:
                raise FundDataFetchError(f"failed to fetch {url}: {exc}") from exc
        full_url = f"{url}?{urlencode(params)}" if params else url
        req = Request(
            full_url,
            headers={
                "User-Agent": BROWSER_USER_AGENT,
                "Accept": "text/html,application/javascript,*/*",
                "Referer": referer,
            },
        )
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            raise FundDataFetchError(f"failed to fetch {url}: {exc}") from exc

    def _fetch_basic_and_detail(self, code: str) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
        warnings: list[str] = []
        basic_data: dict[str, Any] = {}
        detail_data: dict[str, Any] = {}
        try:
            res = self._get_json(EASTMONEY_BASIC_URL, _eastmoney_mobile_params(code))
            raw = res.get("Datas")
            if isinstance(raw, list):
                raw = raw[0] if raw else None
            if isinstance(raw, Mapping):
                basic_data = dict(raw)
        except FundDataFetchError as exc:
            warnings.append(f"基础快照接口不可用：{exc}")
        try:
            res = self._get_json(EASTMONEY_DETAIL_URL, _eastmoney_mobile_params(code))
            raw = res.get("Datas")
            if isinstance(raw, Mapping):
                detail_data = dict(raw)
        except FundDataFetchError as exc:
            warnings.append(f"基金详情接口不可用：{exc}")
        if not basic_data and not detail_data:
            raise FundDataFetchError(f"{code}: 无法获取公开基金基础档案")
        return basic_data, detail_data, warnings

    def _fetch_fees(self, code: str, detail_data: Mapping[str, Any], fetched_at: str) -> tuple[dict[str, Any], list[str]]:
        warnings: list[str] = []
        jjfl_url = EASTMONEY_JJFL_URL_TEMPLATE.format(code=code)
        parsed_jjfl: dict[str, Any] = {
            "trade_status": {},
            "amounts": {},
            "confirm_rules": {},
            "operating_fees": {},
            "purchase_tiers": [],
            "redemption_tiers": [],
        }
        try:
            html_text = self._get_text(jjfl_url)
            parsed_jjfl = parse_jjfl_html(html_text)
        except FundDataFetchError as exc:
            warnings.append(f"费率分档页暂不可用：{exc}")

        op = parsed_jjfl["operating_fees"]
        mgmt = _float_or_none(detail_data.get("MGREXP"))
        if mgmt is None:
            mgmt = op.get("management_fee_pct")
        custody = _float_or_none(detail_data.get("TRUSTEXP"))
        if custody is None:
            custody = op.get("custody_fee_pct")
        sales = _float_or_none(detail_data.get("SALESEXP"))
        if sales is None:
            sales = op.get("sales_service_fee_pct")

        total_annual: float | None = None
        if mgmt is not None and custody is not None and sales is not None:
            total_dec = Decimal(str(mgmt)) + Decimal(str(custody)) + Decimal(str(sales))
            total_annual = float(Decimal(_round_dec(total_dec, "0.01")))

        fees_payload = {
            "management_fee_pct": mgmt,
            "custody_fee_pct": custody,
            "sales_service_fee_pct": sales,
            "total_annual_fee_pct": total_annual,
            "purchase_tiers": parsed_jjfl["purchase_tiers"],
            "redemption_tiers": parsed_jjfl["redemption_tiers"],
            "confirm_rules": parsed_jjfl["confirm_rules"],
            "trade_amounts": parsed_jjfl["amounts"],
            "notice": ALIPAY_FEE_LIMIT_NOTICE,
            "provenance": _provenance(
                source=F10_FEES_SOURCE,
                source_url=jjfl_url,
                data_date=None,
                fetched_at=fetched_at,
                note="分档费率按公开费率页解析；具体折扣与支付宝限额以下单页为准。",
            ),
        }
        if "sales_service_days" in op:
            fees_payload["_sales_service_days"] = op["sales_service_days"]
        return fees_payload, warnings

    def _fetch_holdings_and_allocation(
        self,
        code: str,
        *,
        is_qdii: bool,
        benchmark_name: str | None,
        fetched_at: str,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
        warnings: list[str] = []
        asset_alloc: dict[str, Any] | None = None
        asset_period: str | None = None
        try:
            res = self._get_json(EASTMONEY_ASSET_URL, _eastmoney_mobile_params(code))
            rows = res.get("Datas")
            if isinstance(rows, list) and rows and isinstance(rows[0], Mapping):
                row0 = rows[0]
                asset_period = _clean_text(row0.get("FSRQ")) or _clean_text(res.get("Expansion"))
                asset_alloc = {
                    "report_period": asset_period,
                    "stock_pct": _float_or_none(row0.get("GP")),
                    "bond_pct": _float_or_none(row0.get("ZQ")),
                    "cash_pct": _float_or_none(row0.get("HB")),
                    "fund_pct": _float_or_none(row0.get("JJ")),
                    "other_pct": _float_or_none(row0.get("QT")),
                    "net_asset_billion": _float_or_none(row0.get("JZC")),
                }
        except FundDataFetchError as exc:
            warnings.append(f"资产配置接口暂不可用：{exc}")

        top_stocks: list[dict[str, Any]] = []
        top_bonds: list[dict[str, Any]] = []
        position_period: str | None = None
        etf_penetration: dict[str, Any] | None = None

        def _parse_positions(pos_payload: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None, str | None, str | None]:
            d = pos_payload.get("Datas") if isinstance(pos_payload.get("Datas"), Mapping) else {}
            period = _clean_text(pos_payload.get("Expansion"))
            stocks_out: list[dict[str, Any]] = []
            for s in (d.get("fundStocks") or [])[:10]:
                if not isinstance(s, Mapping):
                    continue
                s_code = _clean_text(s.get("GPDM")) or ""
                s_name = _clean_text(s.get("GPJC")) or s_code
                if not s_name:
                    continue
                stocks_out.append(
                    {
                        "code": s_code,
                        "name": s_name,
                        "weight_pct": _float_or_none(s.get("JZBL")),
                        "market": _stock_market_label(
                            s_code, _clean_text(s.get("TEXCH")), _clean_text(s.get("NEWTEXCH")), is_qdii=is_qdii
                        ),
                        "change_type": _clean_text(s.get("PCTNVCHGTYPE")),
                        "change_pct": _float_or_none(s.get("PCTNVCHG")),
                    }
                )
            bonds_out: list[dict[str, Any]] = []
            for b in (d.get("fundboods") or [])[:5]:
                if not isinstance(b, Mapping):
                    continue
                b_code = _clean_text(b.get("ZQDM")) or ""
                b_name = _clean_text(b.get("ZQMC")) or b_code
                if not b_name:
                    continue
                bonds_out.append(
                    {
                        "code": b_code,
                        "name": b_name,
                        "weight_pct": _float_or_none(b.get("ZJZBL")),
                        "is_broken": _clean_text(b.get("ISBROKEN")),
                    }
                )
            return stocks_out, bonds_out, period, _clean_text(d.get("ETFCODE")), _clean_text(d.get("ETFSHORTNAME"))

        try:
            pos_res = self._get_json(EASTMONEY_POSITION_URL, _eastmoney_mobile_params(code))
            top_stocks, top_bonds, position_period, etf_code, etf_name = _parse_positions(pos_res)
            if etf_code:
                etf_penetration = {
                    "code": etf_code,
                    "name": etf_name or etf_code,
                    "report_period": position_period,
                    "penetrated": False,
                }
                if len(top_stocks) < 5:
                    try:
                        etf_res = self._get_json(EASTMONEY_POSITION_URL, _eastmoney_mobile_params(etf_code))
                        etf_stocks, etf_bonds, etf_period, _, _ = _parse_positions(etf_res)
                        if etf_stocks:
                            top_stocks = etf_stocks
                            etf_penetration["report_period"] = etf_period or position_period
                            etf_penetration["penetrated"] = True
                            if not position_period:
                                position_period = etf_period
                        elif etf_bonds and not top_bonds:
                            top_bonds = etf_bonds
                            etf_penetration["report_period"] = etf_period or position_period
                            etf_penetration["penetrated"] = True
                    except FundDataFetchError as exc:
                        warnings.append(f"目标 ETF({etf_code}) 持仓穿透失败：{exc}")
        except FundDataFetchError as exc:
            warnings.append(f"季报重仓接口暂不可用：{exc}")

        # Industry allocation (multi-quarter for active style drift check)
        industry_quarters: list[dict[str, Any]] = []
        now_year = self._clock().year
        for year in (now_year, now_year - 1):
            try:
                hypz = self._get_json(
                    EASTMONEY_HYPZ_URL,
                    {"fundCode": code, "year": str(year)},
                    referer="https://fundf10.eastmoney.com/",
                )
                qinfos = ((hypz.get("Data") or {}).get("QuarterInfos") or []) if isinstance(hypz.get("Data"), Mapping) else []
                for q in qinfos:
                    if not isinstance(q, Mapping):
                        continue
                    q_date = _clean_text(q.get("JZRQ"))
                    items: list[dict[str, Any]] = []
                    for item in (q.get("HYPZInfo") or []):
                        if not isinstance(item, Mapping):
                            continue
                        hymc = _clean_text(item.get("HYMC"))
                        pct = _float_or_none(item.get("ZJZBL"))
                        if hymc and pct is not None:
                            items.append({"name": hymc, "weight_pct": pct})
                    if q_date and items:
                        industry_quarters.append({"report_period": q_date, "items": items[:6]})
                if len(industry_quarters) >= 4:
                    break
            except FundDataFetchError:
                continue
        industry_quarters = sorted(
            {q["report_period"]: q for q in industry_quarters}.values(),
            key=lambda q: q["report_period"],
            reverse=True,
        )[:4]

        # Region allocation summary (strictly factual: never fabricate full-portfolio country % if undisclosed)
        report_period = position_period or asset_period or (industry_quarters[0]["report_period"] if industry_quarters else None)
        catalog_spec = next((c for c in DEFAULT_PUBLIC_CATALOG.candidates if c.code == code), None)
        top_stock_markets: dict[str, float] = {}
        for s in top_stocks:
            mkt = str(s.get("market") or "其他")
            w = _float_or_none(s.get("weight_pct")) or 0.0
            top_stock_markets[mkt] = round(top_stock_markets.get(mkt, 0.0) + w, 2)
        region_breakdown = [
            {"region": k, "top10_weight_pct": v}
            for k, v in sorted(top_stock_markets.items(), key=lambda pair: (-pair[1], pair[0]))
        ]
        if is_qdii:
            region_scope = "top10_listing_markets_only"
            region_note = (
                (catalog_spec.disclosed_region_note + "；") if (catalog_spec and catalog_spec.disclosed_region_note) else ""
            ) + "公开接口未提供完整国家／地区占比表，下方仅为前十大重仓股上市地汇总，完整地区配置请核对最新季报原文。"
        elif any(k in (benchmark_name or "") for k in ("港股", "恒生")):
            region_scope = "hk_connect"
            region_note = "港股通／香港市场标的；如含 A 股或现金仓位请结合季报原文核对。"
        else:
            region_scope = "domestic_cn"
            region_note = "中国内地境内市场口径（若重仓股含港股通标的已在下方列出前十大上市地分布）。"

        payload = {
            "report_period": report_period,
            "asset_allocation": asset_alloc,
            "top_stocks": top_stocks,
            "top_stocks_weight_sum_pct": round(sum((_float_or_none(s.get("weight_pct")) or 0.0) for s in top_stocks), 2) if top_stocks else None,
            "top_bonds": top_bonds,
            "etf_penetration": etf_penetration,
            "top_industries": industry_quarters[0]["items"] if industry_quarters else [],
            "industry_report_period": industry_quarters[0]["report_period"] if industry_quarters else None,
            "region_allocation": {
                "report_period": report_period,
                "scope": region_scope,
                "note": region_note,
                "top10_market_breakdown": region_breakdown,
            },
            "provenance": _provenance(
                source="东方财富 F10 季报持仓与资产配置",
                source_url=EASTMONEY_CCMX_PAGE_TEMPLATE.format(code=code),
                data_date=report_period,
                fetched_at=fetched_at,
                note=(
                    f"联接基金已穿透目标 ETF（{etf_penetration['code']} {etf_penetration['name']}）季报持仓。"
                    if (etf_penetration and etf_penetration.get("penetrated"))
                    else "持仓与资产配置取自最新公开季报；定期报告存在滞后，以基金公司公告原文为准。"
                ),
            ),
        }
        return payload, industry_quarters, warnings

    def _fetch_managers(self, code: str, fetched_at: str) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
        warnings: list[str] = []
        managers: list[dict[str, Any]] = []
        latest_start: str | None = None
        try:
            res = self._get_json(EASTMONEY_MANAGER_URL, _eastmoney_mobile_params(code))
            # Datas 按团队变动分段，Expansion 才是每位现任经理的连续任期。
            individuals = res.get("Expansion")
            rows = individuals if isinstance(individuals, list) and individuals else res.get("Datas") or []
            for row in rows:
                if not isinstance(row, Mapping):
                    continue
                end_d = _clean_text(row.get("LEMPDATE"))
                if end_d is not None:
                    continue  # Historical manager; keep current in-office managers
                days = _float_or_none(row.get("DAYS"))
                start_d = _clean_text(row.get("FEMPDATE"))
                if start_d and (latest_start is None or start_d > latest_start):
                    latest_start = start_d
                managers.append(
                    {
                        "name": _clean_text(row.get("MGRNAME")) or "未知",
                        "start_date": start_d,
                        "tenure_days": int(days) if days is not None else None,
                        "tenure_years": round(days / 365.0, 2) if days is not None else None,
                        "tenure_return_pct": _float_or_none(row.get("PENAVGROWTH")),
                    }
                )
        except FundDataFetchError as exc:
            warnings.append(f"基金经理列表暂不可用：{exc}")
        prov = _provenance(
            source="东方财富 F10 基金经理任职记录",
            source_url=f"https://fundf10.eastmoney.com/jjjl_{code}.html",
            data_date=latest_start or fetched_at[:10],
            fetched_at=fetched_at,
        )
        return managers, prov, warnings

    def _fetch_performance_metrics(
        self,
        code: str,
        *,
        estab_date: str | None,
        fetched_at: str,
    ) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
        warnings: list[str] = []
        series: list[tuple[date, float, float]] = []
        source_label = "东方财富官方净值序列（分红再投资复权复算）"
        source_url = EASTMONEY_PING_URL_TEMPLATE.format(code=code)

        try:
            js_text = self._get_text(source_url, {}, referer="https://fund.eastmoney.com/")
            m_nw = re.search(r"var\s+Data_netWorthTrend\s*=\s*(\[.*?\]);", js_text, flags=re.S)
            if m_nw:
                nw_rows = json.loads(m_nw.group(1))
                series = build_adjusted_nav_series_from_ping(nw_rows)
        except (FundDataFetchError, json.JSONDecodeError) as exc:
            warnings.append(f"净值趋势接口降级：{exc}")

        if not series:
            # Fallback to Eastmoney lsjz over past 3 years
            end_d = self._clock().date()
            start_d = end_d - timedelta(days=1120)
            lsjz_rows: list[Mapping[str, Any]] = []
            page = 1
            try:
                while page <= 20:
                    payload = self._get_json(
                        EASTMONEY_HISTORY_URL,
                        {
                            "fundCode": code,
                            "startDate": start_d.isoformat(),
                            "endDate": end_d.isoformat(),
                            "pageIndex": str(page),
                            "pageSize": "100",
                        },
                        referer="https://fundf10.eastmoney.com/",
                    )
                    batch = ((payload.get("Data") or {}).get("LSJZList") or []) if isinstance(payload.get("Data"), Mapping) else []
                    if not isinstance(batch, list) or not batch:
                        break
                    lsjz_rows.extend(batch)
                    total = int(payload.get("TotalCount") or len(lsjz_rows))
                    if len(lsjz_rows) >= total:
                        break
                    page += 1
                series = build_adjusted_nav_series_from_lsjz(lsjz_rows)
                source_label = "东方财富官方历史净值表 lsjz（分红再投资复权复算）"
                source_url = f"https://fundf10.eastmoney.com/jjjz_{code}.html"
            except FundDataFetchError as exc:
                warnings.append(f"官方历史净值表暂不可用：{exc}")

        metrics = compute_period_metrics(series, estab_date=estab_date)
        latest_nav_date = series[-1][0].isoformat() if series else None
        prov = _provenance(
            source=source_label,
            source_url=source_url,
            data_date=latest_nav_date,
            fetched_at=fetched_at,
            note="按官方单位净值及公告现金分红再投资口径复算区间收益率与最大回撤，可直接用 lsjz 复核。",
        )
        return metrics, prov, warnings

    def _find_sibling_share_class(
        self,
        *,
        code: str,
        name: str,
        full_name: str | None,
        share_class: str,
        currency: str,
        fetched_at: str,
    ) -> dict[str, Any] | None:
        if share_class not in {"A类", "C类"}:
            return None
        target_class = "A类" if share_class == "C类" else "C类"
        # Strip trailing class suffix from short name as search keyword
        keyword = re.sub(r"[A-Za-z](?:类|份额|人民币|美元|港元)?$", "", name).strip()
        if len(keyword) < 3:
            keyword = (full_name or name).strip()
        try:
            hits = self._fund_searcher(keyword, limit=12)
        except Exception:
            return None

        candidates: list[tuple[str, str]] = []
        for hit in hits:
            h_code = hit.code if isinstance(hit, FundSearchHit) else str(hit.get("code") or "").strip()
            h_name = hit.name if isinstance(hit, FundSearchHit) else str(hit.get("name") or "").strip()
            if not h_code or h_code == code or not h_name:
                continue
            if infer_share_class(h_name) != target_class:
                continue
            if infer_currency_label(h_name) != currency:
                continue
            candidates.append((h_code, h_name))

        for cand_code, cand_name in candidates[:3]:
            try:
                _, cand_detail, _ = self._fetch_basic_and_detail(cand_code)
            except FundDataFetchError:
                continue
            cand_full = _clean_text(cand_detail.get("FULLNAME"))
            # Strict verification: same legal fund full name
            if full_name and cand_full and cand_full != full_name:
                continue
            cand_fees, _ = self._fetch_fees(cand_code, cand_detail, fetched_at)
            return {
                "code": cand_code,
                "name": _clean_text(cand_detail.get("SHORTNAME")) or cand_name,
                "share_class": target_class,
                "fees": cand_fees,
            }
        return None

    def fetch(self, code: str) -> dict[str, Any]:
        normalized = code.strip()
        if len(normalized) != 6 or not normalized.isascii() or not normalized.isdigit():
            raise ValueError("基金代码必须为 6 位数字")

        now_bj = beijing_now(self._clock())
        fetched_at = now_bj.isoformat(timespec="seconds")
        warnings: list[str] = []

        basic_data, detail_data, w_basic = self._fetch_basic_and_detail(normalized)
        warnings.extend(w_basic)

        name = _clean_text(basic_data.get("SHORTNAME")) or _clean_text(detail_data.get("SHORTNAME")) or normalized
        full_name = _clean_text(detail_data.get("FULLNAME"))
        ftype = _clean_text(basic_data.get("FTYPE")) or _clean_text(detail_data.get("FTYPE"))
        benchmark_name = _clean_text(detail_data.get("PERFCMP")) or _clean_text(basic_data.get("BENCH")) or _clean_text(detail_data.get("BENCH"))
        index_code = _clean_text(basic_data.get("INDEXCODE")) or _clean_text(detail_data.get("INDEXCODE"))
        index_name = _clean_text(basic_data.get("INDEXNAME")) or _clean_text(detail_data.get("INDEXNAME"))
        estab_date = _clean_text(basic_data.get("ESTABDATE")) or _clean_text(detail_data.get("ESTABDATE"))
        end_nav_yuan = _float_or_none(basic_data.get("ENDNAV")) or _float_or_none(detail_data.get("ENDNAV"))
        fund_size_billion = round(end_nav_yuan / 1e8, 2) if end_nav_yuan is not None else None
        fund_size_date = _clean_text(basic_data.get("FEGMRQ")) or _clean_text(detail_data.get("FEGMRQ"))

        meta_entry = INITIAL_FUND_METADATA.get(normalized)
        meta_dict = meta_entry.to_dict() if meta_entry else None
        classification = classify_fund_profile(
            code=normalized,
            name=name,
            ftype=ftype,
            benchmark_name=benchmark_name,
            index_code=index_code,
            index_name=index_name,
            metadata=meta_dict,
        )

        fees_payload, w_fees = self._fetch_fees(normalized, detail_data, fetched_at)
        warnings.extend(w_fees)

        holdings_disc, industry_quarters, w_hold = self._fetch_holdings_and_allocation(
            normalized,
            is_qdii=classification["is_qdii"],
            benchmark_name=benchmark_name,
            fetched_at=fetched_at,
        )
        warnings.extend(w_hold)

        managers, managers_prov, w_mgr = self._fetch_managers(normalized, fetched_at)
        warnings.extend(w_mgr)

        perf_metrics, perf_prov, w_perf = self._fetch_performance_metrics(
            normalized,
            estab_date=estab_date,
            fetched_at=fetched_at,
        )
        warnings.extend(w_perf)

        maxsg = _float_or_none(basic_data.get("MAXSG"))
        daily_limit_text = (fees_payload.get("trade_amounts") or {}).get("日累计申购限额")
        if not daily_limit_text and maxsg is not None:
            if maxsg >= 1e10:
                daily_limit_text = "无限额"
            elif maxsg >= 1e4:
                daily_limit_text = f"{maxsg / 1e4:g}万元"
            else:
                daily_limit_text = f"{maxsg:g}元"

        minsg = _float_or_none(basic_data.get("MINSG"))
        confirm_rules = fees_payload.get("confirm_rules") or {}

        basic_payload = {
            "code": normalized,
            "name": name,
            "full_name": full_name,
            "fund_type_raw": ftype,
            "fund_category": classification["fund_category"],
            "fund_category_label": classification["fund_category_label"],
            "is_qdii": classification["is_qdii"],
            "is_index": classification["is_index"],
            "is_bond": classification["is_bond"],
            "is_gold": classification["is_gold"],
            "share_class": classification["share_class"],
            "currency": classification["currency"],
            "direction_key": classification["direction_key"],
            "direction_label": classification["direction_label"],
            "company": _clean_text(detail_data.get("JJGS")) or _clean_text(basic_data.get("JJGS")),
            "custodian": _clean_text(detail_data.get("TGYH")),
            "estab_date": estab_date,
            "risk_level": _clean_text(basic_data.get("RISKLEVEL")) or _clean_text(detail_data.get("RISKLEVEL")),
            "fund_size_billion": fund_size_billion,
            "fund_size_date": fund_size_date,
            "benchmark_name": benchmark_name,
            "index_code": index_code,
            "index_name": index_name,
            "tracking_error_pct": _float_or_none(basic_data.get("TRKERROR")),
            "investment_target": _clean_text(detail_data.get("INVTGT")),
            "purchase_status": _clean_text(basic_data.get("SGZT")),
            "redemption_status": _clean_text(basic_data.get("SHZT")),
            "daily_limit_yuan": maxsg if (maxsg is not None and maxsg < 1e10) else None,
            "daily_limit_text": daily_limit_text,
            "min_purchase_yuan": minsg,
            "buy_confirm": confirm_rules.get("买入确认日"),
            "sell_confirm": confirm_rules.get("卖出确认日"),
            "latest_nav": _float_or_none(basic_data.get("DWJZ")),
            "nav_date": _clean_text(basic_data.get("FSRQ")),
            "daily_return_pct": _float_or_none(basic_data.get("RZDF")),
            "nav_disclosure_rule": meta_entry.nav_disclosure_rule if meta_entry else None,
            "provenance": _provenance(
                source="东方财富基金基础档案",
                source_url=EASTMONEY_FUND_PAGE_TEMPLATE.format(code=normalized),
                data_date=fund_size_date or _clean_text(basic_data.get("FSRQ")) or fetched_at[:10],
                fetched_at=fetched_at,
                note=THIRD_PARTY_SOURCE_RISK_NOTE,
            ),
        }

        sibling = self._find_sibling_share_class(
            code=normalized,
            name=name,
            full_name=full_name,
            share_class=classification["share_class"],
            currency=classification["currency"],
            fetched_at=fetched_at,
        )
        share_class_compare = compute_share_class_comparison(
            current_code=normalized,
            current_name=name,
            current_share_class=classification["share_class"],
            current_fees=fees_payload,
            sibling=sibling,
        )
        fees_payload.pop("_sales_service_days", None)

        static_linkage = build_row_market_linkage(
            {"code": normalized, "nav_date": basic_payload["nav_date"], "is_cash_asset": False},
            {},
        )
        type_evaluation = _build_type_evaluation(
            basic=basic_payload,
            fees=fees_payload,
            perf_metrics=perf_metrics,
            managers=managers,
            holdings_disclosure=holdings_disc,
            industry_quarters=industry_quarters,
            linkage=static_linkage,
        )

        return {
            "schema_version": DOSSIER_SCHEMA_VERSION,
            "code": normalized,
            "fetched_at": fetched_at,
            "basic": basic_payload,
            "fees": fees_payload,
            "share_class_comparison": share_class_compare,
            "performance_metrics": perf_metrics,
            "performance_provenance": perf_prov,
            "holdings_disclosure": holdings_disc,
            "managers": managers,
            "managers_provenance": managers_prov,
            "type_evaluation": type_evaluation,
            "notices": [ALIPAY_FEE_LIMIT_NOTICE, THIRD_PARTY_SOURCE_RISK_NOTE],
            "warnings": warnings,
        }


def resolve_dossier_db_path(
    main_db_path: Path | str,
    *,
    explicit_path: Path | str | None = None,
    simulation_db_path: Path | str | None = None,
    portfolio_db_path: Path | str | None = None,
) -> Path:
    """Resolve isolated public fund_dossiers.db beside main_db_path with path-collision guards."""
    main_resolved = Path(main_db_path).resolve()
    if explicit_path is not None:
        candidate = Path(explicit_path).resolve()
    else:
        env_raw = os.environ.get(DOSSIER_DB_ENV, "").strip()
        if env_raw:
            candidate = Path(env_raw).resolve()
        else:
            candidate = (main_resolved.parent / DEFAULT_DOSSIER_DB_NAME).resolve()

    protected_paths: list[tuple[Path, str]] = [(main_resolved, "真实持仓主库")]
    sim_resolved = Path(
        simulation_db_path or os.environ.get(SIMULATION_DB_ENV) or DEFAULT_SIMULATION_DB_PATH
    ).expanduser().resolve()
    protected_paths.append((sim_resolved, "模拟账本库"))
    portfolio_resolved = resolve_portfolio_db_path(
        main_resolved, explicit_path=portfolio_db_path, simulation_db_path=sim_resolved
    )
    protected_paths.append((portfolio_resolved, "组合分析私有库"))

    for protected, label in protected_paths:
        same_file = candidate.exists() and protected.exists() and candidate.samefile(protected)
        sidecar = candidate.parent == protected.parent and candidate.name in {
            protected.name + suffix for suffix in ("-wal", "-shm", "-journal")
        }
        if candidate == protected or same_file or sidecar:
            raise ValueError(f"基金档案缓存库不能指向{label}或其 SQLite 辅助文件")
    return candidate


class FundDossierStore:
    """Lazy-created isolated SQLite cache for public fund dossiers."""

    def __init__(
        self,
        main_db_path: Path | str,
        *,
        dossier_db_path: Path | str | None = None,
        simulation_db_path: Path | str | None = None,
        portfolio_db_path: Path | str | None = None,
    ) -> None:
        self.db_path = resolve_dossier_db_path(
            main_db_path,
            explicit_path=dossier_db_path,
            simulation_db_path=simulation_db_path,
            portfolio_db_path=portfolio_db_path,
        )
        self._lock = threading.Lock()
        # Lazy creation: never create fund_dossiers.db in __init__

    def _connect_readonly_if_exists(self) -> sqlite3.Connection | None:
        if not self.db_path.exists():
            return None
        conn = sqlite3.connect(f"{self.db_path.as_uri()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        return conn

    def _connect_write(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(DOSSIER_SCHEMA_SQL)
        except Exception:
            conn.close()
            raise
        return conn

    @staticmethod
    def _decode_cached_dossier(payload: str) -> dict[str, Any]:
        dossier = json.loads(payload)
        basic = dossier.get("basic") or {}
        if basic.get("fund_category") == "other" and basic.get("direction_key") == "cn_active_equity":
            basic.update(direction_key="other", direction_label="方向待核对")
        fee_provenance = (dossier.get("fees") or {}).get("provenance") or {}
        fetched_at = fee_provenance.get("fetched_at")
        if (
            fee_provenance.get("source") == F10_FEES_SOURCE
            and fetched_at
            and fee_provenance.get("data_date") == fetched_at[:10]
        ):
            # Earlier entries stamped the fee date and used the first crossing as the breakeven.
            fee_provenance["data_date"] = None
            comparison = dossier.get("share_class_comparison")
            if comparison:
                comparison.update(summary=None, breakeven_days_discount=None, breakeven_days_original=None)
        return dossier

    def get(self, code: str) -> dict[str, Any] | None:
        conn = self._connect_readonly_if_exists()
        if conn is None:
            return None
        with contextlib.closing(conn):
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'fund_dossiers'"
            ).fetchone()
            if not exists:
                return None
            row = conn.execute(
                "SELECT payload_json FROM fund_dossiers WHERE code = ?",
                (code.strip(),),
            ).fetchone()
            return self._decode_cached_dossier(row["payload_json"]) if row else None

    def get_many(self, codes: Sequence[str] | None = None) -> dict[str, dict[str, Any]]:
        conn = self._connect_readonly_if_exists()
        if conn is None:
            return {}
        with contextlib.closing(conn):
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'fund_dossiers'"
            ).fetchone()
            if not exists:
                return {}
            if codes is None:
                rows = conn.execute("SELECT code, payload_json FROM fund_dossiers").fetchall()
            else:
                cleaned = [str(c).strip() for c in codes if str(c).strip()]
                if not cleaned:
                    return {}
                placeholders = ",".join("?" for _ in cleaned)
                rows = conn.execute(
                    f"SELECT code, payload_json FROM fund_dossiers WHERE code IN ({placeholders})",
                    cleaned,
                ).fetchall()
            return {str(r["code"]): self._decode_cached_dossier(r["payload_json"]) for r in rows}

    def save(self, dossier: Mapping[str, Any]) -> None:
        code = str(dossier.get("code") or "").strip()
        if not code:
            raise ValueError("dossier code must not be empty")
        basic = dossier.get("basic") or {}
        disc = dossier.get("holdings_disclosure") or {}
        fetched_at = str(dossier.get("fetched_at") or datetime.now(CHINA_TZ).isoformat(timespec="seconds"))
        updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        encoded = json.dumps(dossier, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        with self._lock, contextlib.closing(self._connect_write()) as conn, conn:
            conn.execute(
                """
                INSERT INTO fund_dossiers (code, name, fund_category, report_period, payload_json, fetched_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(code) DO UPDATE SET
                    name = excluded.name,
                    fund_category = excluded.fund_category,
                    report_period = excluded.report_period,
                    payload_json = excluded.payload_json,
                    fetched_at = excluded.fetched_at,
                    updated_at = excluded.updated_at
                """,
                (
                    code,
                    str(basic.get("name") or code),
                    str(basic.get("fund_category") or "other"),
                    disc.get("report_period"),
                    encoded,
                    fetched_at,
                    updated_at,
                ),
            )


class FundDossierService:
    """Orchestrates cached public fund dossiers with per-code fetch locking and fail-open fallback."""

    def __init__(
        self,
        store: FundDossierStore,
        fetcher: FundDossierFetcher | None = None,
        *,
        ttl_hours: int = DEFAULT_CACHE_TTL_HOURS,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store
        self.fetcher = fetcher or FundDossierFetcher()
        self.ttl_hours = ttl_hours
        self.clock = clock or (lambda: datetime.now(CHINA_TZ))
        self._code_locks_guard = threading.Lock()
        self._code_locks: dict[str, threading.Lock] = {}

    def _lock_for(self, code: str) -> threading.Lock:
        with self._code_locks_guard:
            lock = self._code_locks.get(code)
            if lock is None:
                lock = threading.Lock()
                self._code_locks[code] = lock
            return lock

    def _is_fresh(self, dossier: Mapping[str, Any]) -> bool:
        fetched = _clean_text(dossier.get("fetched_at"))
        if not fetched:
            return False
        try:
            ts = datetime.fromisoformat(fetched.replace("Z", "+00:00"))
        except ValueError:
            return False
        now = self.clock()
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=CHINA_TZ)
        if now.tzinfo is None:
            now = now.replace(tzinfo=CHINA_TZ)
        return (now - ts) <= timedelta(hours=self.ttl_hours)

    def get_public_dossier(
        self,
        code: str,
        *,
        force_refresh: bool = False,
        allow_network: bool = True,
    ) -> dict[str, Any]:
        normalized = code.strip()
        if len(normalized) != 6 or not normalized.isascii() or not normalized.isdigit():
            raise ValueError("基金代码必须为 6 位数字")

        cached = self.store.get(normalized)
        if not force_refresh and cached is not None and (not allow_network or self._is_fresh(cached)):
            return {**cached, "cache_status": "hit", "stale_fallback": False}

        if not allow_network:
            raise FundDataFetchError(f"{normalized}: 本地缓存中尚无基金档案")

        with self._lock_for(normalized):
            cached = self.store.get(normalized)
            if not force_refresh and cached is not None and self._is_fresh(cached):
                return {**cached, "cache_status": "hit", "stale_fallback": False}
            try:
                fresh = self.fetcher.fetch(normalized)
                old_fees = (cached or {}).get("fees") or {}
                new_fees = fresh.get("fees") or {}
                if any(
                    old_fees.get(field) and not new_fees.get(field)
                    for field in ("purchase_tiers", "redemption_tiers")
                ):
                    raise FundDataFetchError("新档案缺少已有的申购或赎回费率分档")
                self.store.save(fresh)
                return {**fresh, "cache_status": "refreshed" if force_refresh else "fetched", "stale_fallback": False}
            except FundDataFetchError as exc:
                if cached is not None:
                    warnings = list(cached.get("warnings") or [])
                    warnings.append(f"档案刷新失败，暂沿用已有缓存：{exc}")
                    return {
                        **cached,
                        "warnings": warnings,
                        "cache_status": "stale_fallback",
                        "stale_fallback": True,
                    }
                raise

    def sync_codes(
        self,
        codes: Sequence[str],
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        ordered: list[str] = []
        seen: set[str] = set()
        for c in codes:
            norm = str(c or "").strip()
            if len(norm) == 6 and norm.isascii() and norm.isdigit() and norm not in seen:
                ordered.append(norm)
                seen.add(norm)

        succeeded: list[str] = []
        skipped_cached: list[str] = []
        failed: list[dict[str, str]] = []
        for code in ordered:
            try:
                res = self.get_public_dossier(code, force_refresh=force_refresh)
                if res.get("stale_fallback"):
                    failed.append({"code": code, "error": "上游失败，保留旧缓存"})
                elif res.get("cache_status") == "hit":
                    skipped_cached.append(code)
                else:
                    succeeded.append(code)
            except Exception as exc:
                failed.append({"code": code, "error": str(exc)})

        return {
            "total": len(ordered),
            "refreshed_count": len(succeeded),
            "cached_count": len(skipped_cached),
            "failed_count": len(failed),
            "refreshed_codes": succeeded,
            "cached_codes": skipped_cached,
            "failures": failed,
        }


def build_fund_dossier_api_payload(
    *,
    code: str,
    dossier_service: FundDossierService,
    holding_rows: Sequence[Mapping[str, Any]],
    market_quotes_payload: Mapping[str, Any] | None = None,
    metadata_by_code: Mapping[str, Mapping[str, Any]] | None = None,
    force_refresh: bool = False,
    extra_compare_codes: Sequence[str] = (),
) -> dict[str, Any]:
    """Assemble full dossier response including live linkage, holding overlap, and peer comparison."""
    dossier = dossier_service.get_public_dossier(code, force_refresh=force_refresh)
    quotes_by_symbol = {
        str(item.get("symbol") or ""): item
        for item in ((market_quotes_payload or {}).get("items") or [])
        if isinstance(item, Mapping) and item.get("symbol")
    }
    matched_holding = next(
        (row for row in holding_rows if str(row.get("code") or "").strip() == dossier["code"] and not row.get("is_cash_asset")),
        None,
    )
    holding_codes = {
        str(row.get("code") or "").strip()
        for row in holding_rows
        if not row.get("is_cash_asset") and str(row.get("code") or "").strip()
    }
    all_cached = dossier_service.store.get_many()
    all_cached[dossier["code"]] = dossier

    # Ensure explicit extra compare codes are loaded if requested
    for extra in extra_compare_codes:
        norm = str(extra or "").strip()
        if norm and norm not in all_cached and len(norm) == 6 and norm.isdigit():
            try:
                all_cached[norm] = dossier_service.get_public_dossier(norm)
            except Exception:
                continue

    basic = dossier.get("basic") or {}
    row_for_linkage = {
        "code": dossier["code"],
        "nav_date": (matched_holding or {}).get("nav_date") or basic.get("nav_date"),
        "is_cash_asset": False,
    }
    live_linkage = build_row_market_linkage(row_for_linkage, quotes_by_symbol)
    overlap = compute_portfolio_overlap(
        target_dossier=dossier,
        holding_rows=holding_rows,
        holding_dossiers=all_cached,
        metadata_by_code=metadata_by_code,
    )
    peer_comparison = build_peer_comparison(
        target_dossier=dossier,
        holding_codes=holding_codes,
        available_dossiers=all_cached,
        extra_codes=extra_compare_codes,
    )

    return {
        **dossier,
        "holding_status": {
            "is_held": matched_holding is not None,
            "holding_id": matched_holding.get("id") if matched_holding else None,
        },
        "market_linkage": live_linkage,
        "overlap": overlap,
        "peer_comparison": peer_comparison,
    }
