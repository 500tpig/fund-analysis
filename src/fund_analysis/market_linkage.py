"""Verified fund-to-market-quote and FX linkage registry and aggregator.

Single source of truth for associating holdings with verified market indices,
spots, EOD bond indices, and necessary FX references. Unverified or proprietary
benchmarks explicitly remain unknown without proxy substitution.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .market_quotes import MARKET_QUOTE_SPECS, MOBILE_STRIP_DEFAULT_ORDER


SCHEMA_VERSION = "market_linkage.v1"
BASIS_NOTE = (
    "按已核验基金业绩比较基准与市场敞口归组，非季度底层持仓穿透；"
    "证据不足或无公开免费行情源的关联保留未知"
)
FX_BOUNDARY_NOTE = (
    "QDII 与港股通官方净值通常按 09:15 人民币汇率中间价或港股通结算汇率折算，"
    "盘中离岸汇率仅供参考；外币指数涨跌与汇率变动不可直接相加计算人民币收益"
)


@dataclass(frozen=True)
class BenchmarkLinkComponent:
    quote_symbol: str
    weight_pct: float | None
    role: str  # primary | secondary | eod_reference
    tracking_kind: str  # passive_track | active_benchmark | eod_benchmark
    currency: str
    note: str


@dataclass(frozen=True)
class FxLinkSpec:
    currency: str  # USD | HKD
    parity_symbol: str
    spot_symbol: str
    role: str  # primary | secondary
    note: str


@dataclass(frozen=True)
class FundMarketLinkageSpec:
    code: str
    status: str  # linked | eod_only | unknown
    unknown_category: str | None = None
    unknown_reason: str | None = None
    components: tuple[BenchmarkLinkComponent, ...] = ()
    fx_references: tuple[FxLinkSpec, ...] = ()
    default_perf_benchmark: str | None = None
    excess_return_eligible: bool = False
    excess_return_note: str | None = None


_USD_FX_PRIMARY = FxLinkSpec(
    currency="USD",
    parity_symbol="USDCNY_PARITY",
    spot_symbol="USDCNH",
    role="primary",
    note="美元计价基准折算人民币：官方净值以 09:15 中间价口径为主，离岸汇率仅作盘中参考",
)
_HKD_FX_PRIMARY = FxLinkSpec(
    currency="HKD",
    parity_symbol="HKDCNY_PARITY",
    spot_symbol="HKDCNH",
    role="primary",
    note="港元计价指数折算人民币：官方净值涉及港币兑人民币汇率，离岸汇率仅作盘中参考",
)
_HKD_FX_SECONDARY = FxLinkSpec(
    currency="HKD",
    parity_symbol="HKDCNY_PARITY",
    spot_symbol="HKDCNH",
    role="secondary",
    note="基准含 10% 港股部分，涉及港币兑人民币折算",
)


FUND_MARKET_LINKAGE_REGISTRY: Mapping[str, FundMarketLinkageSpec] = {
    # --- 首批已核验实时关联（8 只）---
    "016702": FundMarketLinkageSpec(
        code="016702",
        status="linked",
        components=(
            BenchmarkLinkComponent(
                quote_symbol="NDX",
                weight_pct=80.0,
                role="primary",
                tracking_kind="active_benchmark",
                currency="USD",
                note="复合基准主指数 80%（另含中债综合全价 20%）；主动量化选股，非被动跟踪",
            ),
        ),
        fx_references=(_USD_FX_PRIMARY,),
        default_perf_benchmark="NDX",
        excess_return_eligible=False,
        excess_return_note="纳斯达克 100 为美元原币指数且仅占基准 80%，未折算汇率，不直接计算精确超额",
    ),
    "014674": FundMarketLinkageSpec(
        code="014674",
        status="linked",
        components=(
            BenchmarkLinkComponent(
                quote_symbol="CSI_HKC_INTERNET",
                weight_pct=95.0,
                role="primary",
                tracking_kind="passive_track",
                currency="HKD",
                note="ETF 联接跟踪中证港股通互联网指数 95%（港元计价，港股交易至 16:00）",
            ),
        ),
        fx_references=(_HKD_FX_PRIMARY,),
        default_perf_benchmark="931637",
        excess_return_eligible=False,
        excess_return_note="931637 为港元原币指数，未含港币兑人民币汇率折算，不直接计算精确超额",
    ),
    "008254": FundMarketLinkageSpec(
        code="008254",
        status="linked",
        components=(
            BenchmarkLinkComponent(
                quote_symbol="NDX",
                weight_pct=85.0,
                role="primary",
                tracking_kind="active_benchmark",
                currency="USD",
                note="复合基准主指数 85%（主动混合 QDII，非被动跟踪）",
            ),
            BenchmarkLinkComponent(
                quote_symbol="HSI",
                weight_pct=10.0,
                role="secondary",
                tracking_kind="active_benchmark",
                currency="HKD",
                note="复合基准次指数 10%（港股市场与美股交易日存在错位）",
            ),
        ),
        fx_references=(_USD_FX_PRIMARY, _HKD_FX_SECONDARY),
        default_perf_benchmark="NDX",
        excess_return_eligible=False,
        excess_return_note="多市场外币复合基准，主指数为美元原币口径，未折算汇率，不直接计算精确超额",
    ),
    "025422": FundMarketLinkageSpec(
        code="025422",
        status="linked",
        components=(
            BenchmarkLinkComponent(
                quote_symbol="CSI_DIGITAL_ECON",
                weight_pct=70.0,
                role="primary",
                tracking_kind="active_benchmark",
                currency="CNY",
                note="复合基准主指数 70%（另含中证全债 20%+港股通综合人民币 10%）；主动混合",
            ),
        ),
        fx_references=(_HKD_FX_SECONDARY,),
        default_perf_benchmark="931582",
        excess_return_eligible=False,
        excess_return_note="复合基准中 931582 占 70%，不含其余 30% 债券与港股通成分，不直接计算精确超额",
    ),
    "008702": FundMarketLinkageSpec(
        code="008702",
        status="linked",
        components=(
            BenchmarkLinkComponent(
                quote_symbol="AU9999",
                weight_pct=95.0,
                role="primary",
                tracking_kind="passive_track",
                currency="CNY/g",
                note="ETF 联接跟踪上金所 Au9999 现货 95%；夜盘 20:00 后计入下一交易日",
            ),
        ),
        fx_references=(),
        default_perf_benchmark="AU9999",
        excess_return_eligible=True,
        excess_return_note="同为人民币计价单标的基准（95% Au9999 + 5% 活期），超额未计费率与现金仓位差异",
    ),
    "027138": FundMarketLinkageSpec(
        code="027138",
        status="linked",
        components=(
            BenchmarkLinkComponent(
                quote_symbol="CSI_DIV_LOW_VOL",
                weight_pct=95.0,
                role="primary",
                tracking_kind="passive_track",
                currency="CNY",
                note="指数基金跟踪中证红利低波动指数（H30269）95%",
            ),
        ),
        fx_references=(),
        default_perf_benchmark="H30269",
        excess_return_eligible=True,
        excess_return_note="同为人民币计价单标的基准（95% H30269 + 5% 活期），超额未计费率与成分股分红差异",
    ),
    "009860": FundMarketLinkageSpec(
        code="009860",
        status="linked",
        components=(
            BenchmarkLinkComponent(
                quote_symbol="CSI_BANKS",
                weight_pct=95.0,
                role="primary",
                tracking_kind="passive_track",
                currency="CNY",
                note="ETF 联接跟踪中证银行指数（399986）95%",
            ),
        ),
        fx_references=(),
        default_perf_benchmark="399986",
        excess_return_eligible=True,
        excess_return_note="同为人民币计价单标的基准（95% 399986 + 5% 活期），超额未计费率与成分股分红差异",
    ),
    "016665": FundMarketLinkageSpec(
        code="016665",
        status="linked",
        components=(
            BenchmarkLinkComponent(
                quote_symbol="NDX",
                weight_pct=70.0,
                role="primary",
                tracking_kind="active_benchmark",
                currency="USD",
                note="复合基准主指数 70%（另含恒生指数 10%+中债综合全价 20%）；主动混合 QDII",
            ),
            BenchmarkLinkComponent(
                quote_symbol="HSI",
                weight_pct=10.0,
                role="secondary",
                tracking_kind="active_benchmark",
                currency="HKD",
                note="复合基准次指数 10%（港股与美股交易日存在错位）",
            ),
        ),
        fx_references=(_USD_FX_PRIMARY, _HKD_FX_SECONDARY),
        default_perf_benchmark="NDX",
        excess_return_eligible=False,
        excess_return_note="多市场外币复合基准，主指数为美元原币口径，未折算汇率，不直接计算精确超额",
    ),
    # --- 仅日终债指（不进盘中行情条，详情标明报价日展示）---
    "004103": FundMarketLinkageSpec(
        code="004103",
        status="eod_only",
        unknown_category="domestic_bond",
        unknown_reason="基准为中证综合债指数（H11009），仅提供日终收盘点位，无盘中实时行情",
        components=(
            BenchmarkLinkComponent(
                quote_symbol="CSI_AGG_BOND",
                weight_pct=100.0,
                role="eod_reference",
                tracking_kind="eod_benchmark",
                currency="CNY",
                note="中证官网日终收盘点位，不进入盘中行情条",
            ),
        ),
        fx_references=(),
    ),
    # --- 美股等权指数：保留 US 市场和 USD/CNY 汇率，实时指数保留未知 ---
    "008401": FundMarketLinkageSpec(
        code="008401",
        status="unknown",
        unknown_category="us_equal_weight",
        unknown_reason="跟踪标普 500 等权重全收益指数，暂无免费公开实时指数源；不以市值加权标普 500 代理",
        components=(),
        fx_references=(
            FxLinkSpec(
                currency="USD",
                parity_symbol="USDCNY_PARITY",
                spot_symbol="USDCNH",
                role="primary",
                note="美股 QDII 人民币 C 类份额，保留已核验 US 市场与美元兑人民币汇率参考",
            ),
        ),
    ),
    # --- 纯债/指数债（中债日终指数无免费公开源）---
    "021011": FundMarketLinkageSpec(
        code="021011",
        status="unknown",
        unknown_category="domestic_bond",
        unknown_reason="基准为中债 5-10 年国开行债券全价指数，无免费公开实时行情源",
    ),
    "007195": FundMarketLinkageSpec(
        code="007195",
        status="unknown",
        unknown_category="domestic_bond",
        unknown_reason="基准为中债综合财富（1 年以下）指数，无免费公开实时行情源",
    ),
    # --- 全球主动 QDII（专有/MSCI 指数无免费公开源，不做机械代理）---
    "021842": FundMarketLinkageSpec(
        code="021842",
        status="unknown",
        unknown_category="global_active_qdii",
        unknown_reason="基准为彭博全球科技指数（专有指数，无免费公开实时行情源），主动全球 QDII 不以单一海外指数代理",
    ),
    "018036": FundMarketLinkageSpec(
        code="018036",
        status="unknown",
        unknown_category="global_active_qdii",
        unknown_reason="基准为恒生新浪智能电动汽车指数（定制指数，无免费公开实时行情源），主动全球 QDII 不做代理",
    ),
    "021277": FundMarketLinkageSpec(
        code="021277",
        status="unknown",
        unknown_category="global_active_qdii",
        unknown_reason="基准为 MSCI 全球指数（无免费公开实时行情源），主动全球 QDII 不以单一海外指数代理",
    ),
    "012922": FundMarketLinkageSpec(
        code="012922",
        status="unknown",
        unknown_category="global_active_qdii",
        unknown_reason="基准为 MSCI 全球成长指数（无免费公开实时行情源），主动全球 QDII 不以单一海外指数代理",
    ),
    "014002": FundMarketLinkageSpec(
        code="014002",
        status="unknown",
        unknown_category="global_active_qdii",
        unknown_reason="基准为 MSCI ACWI 总收益指数（无免费公开实时行情源），主动全球 QDII 不以单一海外指数代理",
    ),
    "017731": FundMarketLinkageSpec(
        code="017731",
        status="unknown",
        unknown_category="global_active_qdii",
        unknown_reason="基准为 MSCI 全球指数（无免费公开实时行情源），主动全球 QDII 不以单一海外指数代理",
    ),
    "018147": FundMarketLinkageSpec(
        code="018147",
        status="unknown",
        unknown_category="global_active_qdii",
        unknown_reason="基准为 MSCI 新兴市场指数（无免费公开实时行情源），主动全球 QDII 不以单一海外指数代理",
    ),
}

_UNKNOWN_CATEGORY_META: Mapping[str, tuple[str, str]] = {
    "global_active_qdii": (
        "全球主动 QDII（专有/MSCI 缺源）",
        "基准为彭博、MSCI 或定制指数且跨多市场，不以单一海外指数代理",
    ),
    "domestic_bond": (
        "债券基金（无盘中实时指数）",
        "债券指数仅日终估值（中债缺免费源；004103 的 H11009 仅在详情展示日终收盘）",
    ),
    "us_equal_weight": (
        "美股等权指数（无公开等权源）",
        "008401 保留 US 市场与 USD/CNY 汇率参考，不以市值加权标普 500 冒充等权全收益",
    ),
    "unverified_other": (
        "其他未核验基金",
        "尚未完成业绩比较基准与公开行情源核对，保留未知",
    ),
}


def _short_md(date_str: str | None) -> str:
    text = str(date_str or "").strip()
    return text[5:10] if len(text) >= 10 else text


def _money(value: float) -> float:
    return round(value, 2)


def _weight(amount: float, total: float) -> float | None:
    if total <= 0:
        return None
    return round(amount / total * 100, 4)


def _amount(row: Mapping[str, Any]) -> float:
    try:
        val = float(row.get("amount") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return val if math.isfinite(val) else 0.0


def _date_alignment(
    *,
    symbol: str,
    market_trade_date: str | None,
    fund_nav_date: str | None,
    session_label: str | None,
    quote_cadence: str,
) -> dict[str, Any]:
    m_date = str(market_trade_date or "").strip()[:10] or None
    f_date = str(fund_nav_date or "").strip()[:10] or None
    if not m_date or not f_date:
        return {
            "market_trade_date": m_date,
            "fund_nav_date": f_date,
            "relation": "unknown",
            "label": "报价日或基金净值日待补齐",
        }
    m_md = _short_md(m_date)
    f_md = _short_md(f_date)
    if symbol == "AU9999" and session_label == "夜盘交易中" and m_date > f_date:
        return {
            "market_trade_date": m_date,
            "fund_nav_date": f_date,
            "relation": "night_session_next_day",
            "label": f"黄金夜盘计入下一交易日 {m_md} · 基金净值 {f_md}",
        }
    if m_date == f_date:
        prefix = "日终报价" if quote_cadence == "eod" else "市场"
        return {
            "market_trade_date": m_date,
            "fund_nav_date": f_date,
            "relation": "aligned",
            "label": f"{prefix} {m_md} 与基金净值同日",
        }
    if m_date > f_date:
        prefix = "日终报价" if quote_cadence == "eod" else "市场"
        return {
            "market_trade_date": m_date,
            "fund_nav_date": f_date,
            "relation": "market_ahead",
            "label": f"{prefix} {m_md} · 基金最新净值 {f_md}",
        }
    prefix = "日终报价" if quote_cadence == "eod" else "市场"
    return {
        "market_trade_date": m_date,
        "fund_nav_date": f_date,
        "relation": "nav_ahead",
        "label": f"{prefix} {m_md}（早于基金净值 {f_md}）",
    }


def _quote_summary(quote: Mapping[str, Any] | None, symbol: str) -> dict[str, Any]:
    spec = MARKET_QUOTE_SPECS.get(symbol)
    if quote is None:
        return {
            "symbol": symbol,
            "name": spec.name if spec else symbol,
            "short_name": spec.display_short_name() if spec else symbol,
            "instrument_type": spec.instrument_type if spec else "index",
            "market": spec.market if spec else "",
            "currency": spec.currency if spec else "",
            "quote_cadence": spec.quote_cadence if spec else "intraday",
            "in_intraday_strip": spec.in_intraday_strip if spec else False,
            "decimals": spec.decimals if spec else 2,
            "last_price": None,
            "change_pct": None,
            "trade_date": None,
            "quoted_at": None,
            "source": None,
            "status": "missing",
            "snapshot_status": "missing",
            "session_status": "unknown",
            "session_label": "暂无报价",
            "warning": None,
        }
    return {
        "symbol": symbol,
        "name": quote.get("name"),
        "short_name": quote.get("short_name") or (spec.display_short_name() if spec else quote.get("name")),
        "instrument_type": quote.get("instrument_type"),
        "market": quote.get("market"),
        "currency": quote.get("currency"),
        "quote_cadence": quote.get("quote_cadence") or (spec.quote_cadence if spec else "intraday"),
        "in_intraday_strip": bool(quote.get("in_intraday_strip", spec.in_intraday_strip if spec else True)),
        "decimals": int(quote.get("decimals") or (spec.decimals if spec else 2)),
        "last_price": quote.get("last_price"),
        "change_pct": quote.get("change_pct"),
        "trade_date": quote.get("trade_date"),
        "quoted_at": quote.get("quoted_at"),
        "source": quote.get("source"),
        "status": quote.get("status"),
        "snapshot_status": quote.get("snapshot_status"),
        "session_status": quote.get("session_status"),
        "session_label": quote.get("session_label"),
        "warning": quote.get("warning"),
    }


def build_row_market_linkage(
    row: Mapping[str, Any],
    quotes_by_symbol: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any] | None:
    if row.get("is_cash_asset"):
        return None
    code = str(row.get("code") or "").strip()
    spec = FUND_MARKET_LINKAGE_REGISTRY.get(code)
    fund_nav_date = row.get("nav_date")
    if spec is None:
        return {
            "status": "unknown",
            "tracking_kind": None,
            "unknown_category": "unverified_other",
            "unknown_reason": "尚未核验该基金与公开行情指数的关联依据，保留未知",
            "default_perf_benchmark": None,
            "excess_return_eligible": False,
            "excess_return_note": None,
            "filter_symbols": [],
            "components": [],
            "fx_references": [],
        }

    components: list[dict[str, Any]] = []
    filter_symbols: list[str] = []
    for comp in spec.components:
        q = _quote_summary(quotes_by_symbol.get(comp.quote_symbol), comp.quote_symbol)
        alignment = _date_alignment(
            symbol=comp.quote_symbol,
            market_trade_date=q.get("trade_date"),
            fund_nav_date=fund_nav_date,
            session_label=q.get("session_label"),
            quote_cadence=str(q.get("quote_cadence") or "intraday"),
        )
        components.append({
            **q,
            "weight_pct": comp.weight_pct,
            "role": comp.role,
            "tracking_kind": comp.tracking_kind,
            "note": comp.note,
            "date_alignment": alignment,
        })
        if comp.role != "eod_reference" and comp.quote_symbol not in filter_symbols:
            filter_symbols.append(comp.quote_symbol)

    fx_items: list[dict[str, Any]] = []
    for fx in spec.fx_references:
        parity_q = _quote_summary(quotes_by_symbol.get(fx.parity_symbol), fx.parity_symbol)
        spot_q = _quote_summary(quotes_by_symbol.get(fx.spot_symbol), fx.spot_symbol)
        fx_items.append({
            "currency": fx.currency,
            "pair": f"{fx.currency}/CNY",
            "role": fx.role,
            "note": fx.note,
            "parity": parity_q,
            "spot": spot_q,
        })
        for sym in (fx.parity_symbol, fx.spot_symbol):
            if sym not in filter_symbols:
                filter_symbols.append(sym)

    primary_kind = spec.components[0].tracking_kind if spec.components else None
    return {
        "status": spec.status,
        "tracking_kind": primary_kind,
        "unknown_category": spec.unknown_category,
        "unknown_reason": spec.unknown_reason,
        "default_perf_benchmark": spec.default_perf_benchmark,
        "excess_return_eligible": spec.excess_return_eligible,
        "excess_return_note": spec.excess_return_note,
        "filter_symbols": filter_symbols,
        "components": components,
        "fx_references": fx_items,
    }


def build_portfolio_market_linkage(
    rows: Sequence[Mapping[str, Any]],
    market_quotes_payload: Mapping[str, Any],
) -> dict[str, Any]:
    quotes_by_symbol = {
        str(item.get("symbol") or ""): item
        for item in (market_quotes_payload.get("items") or [])
        if isinstance(item, Mapping) and item.get("symbol")
    }
    fund_rows = [row for row in rows if not row.get("is_cash_asset")]
    total_amount = sum(_amount(row) for row in fund_rows)
    total_count = len(fund_rows)

    linked_count = 0
    linked_amount = 0.0
    eod_only_count = 0
    eod_only_amount = 0.0
    unknown_count = 0
    unknown_amount = 0.0

    index_buckets: dict[str, dict[str, Any]] = {}
    fx_buckets: dict[str, dict[str, Any]] = {
        "USD": {
            "currency": "USD",
            "pair": "USD/CNY",
            "parity_symbol": "USDCNY_PARITY",
            "spot_symbol": "USDCNH",
            "codes": [],
            "amount": 0.0,
            "primary_codes": [],
            "secondary_codes": [],
        },
        "HKD": {
            "currency": "HKD",
            "pair": "HKD/CNY",
            "parity_symbol": "HKDCNY_PARITY",
            "spot_symbol": "HKDCNH",
            "codes": [],
            "amount": 0.0,
            "primary_codes": [],
            "secondary_codes": [],
        },
    }
    unknown_buckets: dict[str, dict[str, Any]] = {}
    codes_by_filter_symbol: dict[str, list[str]] = {}
    amount_by_filter_symbol: dict[str, float] = {}

    for row in fund_rows:
        code = str(row.get("code") or "").strip()
        amt = _amount(row)
        linkage = row.get("market_linkage")
        if not isinstance(linkage, Mapping):
            linkage = build_row_market_linkage(row, quotes_by_symbol) or {}
        for sym in linkage.get("filter_symbols") or []:
            bucket_codes = codes_by_filter_symbol.setdefault(sym, [])
            if code and code not in bucket_codes:
                bucket_codes.append(code)
                amount_by_filter_symbol[sym] = amount_by_filter_symbol.get(sym, 0.0) + amt
        status = str(linkage.get("status") or "unknown")
        if status == "linked":
            linked_count += 1
            linked_amount += amt
        elif status == "eod_only":
            eod_only_count += 1
            eod_only_amount += amt
        else:
            unknown_count += 1
            unknown_amount += amt

        if status != "linked":
            cat = str(linkage.get("unknown_category") or "unverified_other")
            label, reason = _UNKNOWN_CATEGORY_META.get(cat, _UNKNOWN_CATEGORY_META["unverified_other"])
            ub = unknown_buckets.setdefault(
                cat,
                {"key": cat, "label": label, "reason": reason, "count": 0, "amount": 0.0, "codes": []},
            )
            ub["count"] += 1
            ub["amount"] += amt
            if code and code not in ub["codes"]:
                ub["codes"].append(code)

        for comp in linkage.get("components") or []:
            if comp.get("role") == "eod_reference":
                continue
            sym = str(comp.get("symbol") or "")
            if not sym:
                continue
            bucket = index_buckets.setdefault(
                sym,
                {
                    "symbol": sym,
                    "codes": [],
                    "amount": 0.0,
                    "primary_count": 0,
                    "secondary_count": 0,
                    "passive_count": 0,
                    "active_count": 0,
                    "fx_currencies": [],
                },
            )
            if code and code not in bucket["codes"]:
                bucket["codes"].append(code)
                bucket["amount"] += amt
            if comp.get("role") == "primary":
                bucket["primary_count"] += 1
            else:
                bucket["secondary_count"] += 1
            if comp.get("tracking_kind") == "passive_track":
                bucket["passive_count"] += 1
            else:
                bucket["active_count"] += 1
            ccy = str(comp.get("currency") or "")
            if ccy in {"USD", "HKD"} and ccy not in bucket["fx_currencies"]:
                bucket["fx_currencies"].append(ccy)

        for fx in linkage.get("fx_references") or []:
            ccy = str(fx.get("currency") or "")
            if ccy not in fx_buckets:
                continue
            fb = fx_buckets[ccy]
            if code and code not in fb["codes"]:
                fb["codes"].append(code)
                fb["amount"] += amt
            if fx.get("role") == "primary":
                if code and code not in fb["primary_codes"]:
                    fb["primary_codes"].append(code)
            else:
                if code and code not in fb["secondary_codes"]:
                    fb["secondary_codes"].append(code)

    index_groups: list[dict[str, Any]] = []
    for sym, bucket in index_buckets.items():
        q = _quote_summary(quotes_by_symbol.get(sym), sym)
        parts: list[str] = []
        if bucket["passive_count"]:
            parts.append(f"被动跟踪 {bucket['passive_count']} 只")
        if bucket["active_count"]:
            parts.append(f"主动基准 {bucket['active_count']} 只")
        if bucket["fx_currencies"]:
            parts.append(f"涉 {'/'.join(bucket['fx_currencies'])} 折算")
        index_groups.append({
            "symbol": sym,
            "name": q["name"],
            "short_name": q["short_name"],
            "market": q["market"],
            "currency": q["currency"],
            "quote": q,
            "holding_count": len(bucket["codes"]),
            "amount": _money(bucket["amount"]),
            "weight_pct": _weight(bucket["amount"], total_amount),
            "codes": bucket["codes"],
            "primary_count": bucket["primary_count"],
            "secondary_count": bucket["secondary_count"],
            "fx_currencies": bucket["fx_currencies"],
            "note": " · ".join(parts),
        })
    index_groups.sort(key=lambda item: (-item["amount"], item["symbol"]))

    fx_groups: list[dict[str, Any]] = []
    for ccy in ("USD", "HKD"):
        fb = fx_buckets[ccy]
        parity_q = _quote_summary(quotes_by_symbol.get(fb["parity_symbol"]), fb["parity_symbol"])
        spot_q = _quote_summary(quotes_by_symbol.get(fb["spot_symbol"]), fb["spot_symbol"])
        fx_groups.append({
            "currency": ccy,
            "pair": fb["pair"],
            "parity_symbol": fb["parity_symbol"],
            "spot_symbol": fb["spot_symbol"],
            "parity": parity_q,
            "spot": spot_q,
            "holding_count": len(fb["codes"]),
            "amount": _money(fb["amount"]),
            "weight_pct": _weight(fb["amount"], total_amount),
            "codes": fb["codes"],
            "primary_count": len(fb["primary_codes"]),
            "secondary_count": len(fb["secondary_codes"]),
            "relevance_note": (
                "覆盖美股/纳指主导 QDII 及 008401 人民币份额"
                if ccy == "USD"
                else "覆盖港股通互联网 014674 及含港股基准基金"
            ),
        })

    unknown_breakdown = [
        {
            "key": item["key"],
            "label": item["label"],
            "reason": item["reason"],
            "count": item["count"],
            "amount": _money(item["amount"]),
            "weight_pct": _weight(item["amount"], total_amount),
            "codes": item["codes"],
        }
        for item in sorted(unknown_buckets.values(), key=lambda entry: (-entry["amount"], entry["key"]))
    ]

    strip_items: list[dict[str, Any]] = []
    for sym in MOBILE_STRIP_DEFAULT_ORDER:
        q = _quote_summary(quotes_by_symbol.get(sym), sym)
        linked_codes = codes_by_filter_symbol.get(sym, [])
        linked_amt = amount_by_filter_symbol.get(sym, 0.0)
        strip_items.append({
            **q,
            "linked_count": len(linked_codes),
            "linked_amount": _money(linked_amt),
            "linked_weight_pct": _weight(linked_amt, total_amount),
            "linked_codes": linked_codes,
            "filterable": len(linked_codes) > 0,
        })

    unlinked_realtime_count = eod_only_count + unknown_count
    unlinked_realtime_amount = eod_only_amount + unknown_amount
    return {
        "schema_version": SCHEMA_VERSION,
        "basis_note": BASIS_NOTE,
        "fx_boundary_note": FX_BOUNDARY_NOTE,
        "strip_symbols": list(MOBILE_STRIP_DEFAULT_ORDER),
        "strip_items": strip_items,
        "coverage": {
            "total_count": total_count,
            "total_amount": _money(total_amount),
            "linked_count": linked_count,
            "linked_amount": _money(linked_amount),
            "linked_weight_pct": _weight(linked_amount, total_amount),
            "eod_only_count": eod_only_count,
            "eod_only_amount": _money(eod_only_amount),
            "eod_only_weight_pct": _weight(eod_only_amount, total_amount),
            "unknown_count": unknown_count,
            "unknown_amount": _money(unknown_amount),
            "unknown_weight_pct": _weight(unknown_amount, total_amount),
            "unlinked_realtime_count": unlinked_realtime_count,
            "unlinked_realtime_amount": _money(unlinked_realtime_amount),
            "unlinked_realtime_weight_pct": _weight(unlinked_realtime_amount, total_amount),
        },
        "index_groups": index_groups,
        "fx_groups": fx_groups,
        "unknown_breakdown": unknown_breakdown,
    }
