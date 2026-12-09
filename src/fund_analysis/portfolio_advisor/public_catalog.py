"""Independent public candidate catalogue and public market/filing evidence registry.

Strictly separated from user holdings, balances, journals, and personal Alipay
checks so public-data model requests never disclose actual ownership.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit


def _safe_url(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username:
        return None
    return url


@dataclass(frozen=True)
class PublicMarketFact:
    market_key: str
    market_label: str
    indicator: str
    value_text: str
    change_text: str | None
    currency: str
    unit: str
    trade_date: str
    observed_at: str
    source: str
    url: str | None = None
    basis_note: str = ""
    status: str = "fresh"


@dataclass(frozen=True)
class PublicCandidateSpec:
    code: str
    name: str
    share_class: str
    category: str
    market_group: str
    benchmark_name: str
    benchmark_currency: str
    tracking_kind: str  # passive_index | active_qdii | active_domestic | bond | gold
    report_period: str | None = None
    disclosed_region_note: str | None = None
    disclosed_sector_note: str | None = None
    disclosed_top_holdings: tuple[tuple[str, str], ...] = ()
    annual_fee_note: str | None = None
    public_daily_limit_note: str | None = None
    public_daily_limit_amount: str | None = None
    public_min_purchase_amount: str | None = None
    public_purchase_fee_note: str | None = None
    public_redemption_fee_note: str | None = None
    settlement_note: str | None = None
    rule_effective_date: str | None = None
    filing_source: str | None = None
    filing_url: str | None = None
    rule_source: str | None = None
    rule_url: str | None = None
    peer_group: str | None = None
    strength_note: str = ""
    risk_note: str = ""
    comparison_note: str = ""


@dataclass(frozen=True)
class PublicCatalog:
    catalog_version: str
    candidates: tuple[PublicCandidateSpec, ...]
    extra_market_facts: tuple[PublicMarketFact, ...] = field(default_factory=tuple)


# 独立公开候选池：固定产品目录，与任何真实账户是否持有无关。
DEFAULT_PUBLIC_CATALOG = PublicCatalog(
    catalog_version="public-catalog-v1",
    candidates=(
        PublicCandidateSpec(
            code="008401",
            name="大成标普500等权重指数(QDII)人民币C",
            share_class="人民币C",
            category="美股等权宽基",
            market_group="us_equity",
            benchmark_name="标普500等权重指数(全收益)",
            benchmark_currency="USD",
            tracking_kind="passive_index",
            report_period="公开招募/定期报告",
            disclosed_region_note="主要投向美国上市标普500成分股，季度等权再平衡",
            disclosed_sector_note="单一行业权重较市值加权显著分散，科技集中度偏低",
            annual_fee_note="C类含销售服务费，无申购费，具体年费以最新基金招募说明书为准",
            public_daily_limit_note="代销渠道存在单日限额公告，手动申购与定投合并计额，当次以渠道下单页为准",
            public_min_purchase_amount="10.00",
            public_purchase_fee_note="C类公开申购费通常为 0%，以渠道下单页为准",
            public_redemption_fee_note="持有不足7天通常收取1.50%惩罚性赎回费，满7天后规则以公告为准",
            settlement_note="QDII 申购通常 T+2 确认，赎回到账以渠道预览为准",
            peer_group="us_broad_equity",
            strength_note="等权分散单一巨头权重，适合降低科技主题重叠时的宽基补充。",
            risk_note="仍承担美股整体下跌、美元兑人民币汇率波动、年化运作费及小额限额摩擦。",
            comparison_note="与同策略 A 类相比适合短期或小额试探；与市值加权标普500相比科技占比更低但运作费略高。",
        ),
        PublicCandidateSpec(
            code="096001",
            name="大成标普500等权重指数(QDII)人民币A",
            share_class="人民币A",
            category="美股等权宽基",
            market_group="us_equity",
            benchmark_name="标普500等权重指数(全收益)",
            benchmark_currency="USD",
            tracking_kind="passive_index",
            report_period="公开招募/定期报告",
            disclosed_region_note="与同基金 C 类共享同一标普500等权底层资产",
            disclosed_sector_note="行业分布相对均衡，受单一科技龙头影响小于市值加权指数",
            annual_fee_note="无销售服务费，年化运作费低于 C 类",
            public_daily_limit_note="A/C 份额类别各自适用渠道公告限额，当次以渠道下单页为准",
            public_min_purchase_amount="10.00",
            public_purchase_fee_note="A类存在前端申购费（渠道常有折扣），以当次下单页为准",
            public_redemption_fee_note="A类存在分档赎回费，持有期越长费率越低，需按份额批次核对",
            settlement_note="QDII 申赎确认及到账日需以渠道交易页为准",
            peer_group="us_broad_equity",
            strength_note="长期持有时年化运作费低于同基金 C 类。",
            risk_note="若持有期较短，A类前端申购费与分档赎回费之和可能高于 C 类销售服务费。",
            comparison_note="预期长期持有且渠道额度放宽时可与 C 类对比综合持有成本。",
        ),
        PublicCandidateSpec(
            code="019305",
            name="摩根标普500指数(QDII)人民币C",
            share_class="人民币C",
            category="美股市值加权宽基",
            market_group="us_equity",
            benchmark_name="标普500指数",
            benchmark_currency="USD",
            tracking_kind="passive_index",
            report_period="公开招募/定期报告",
            disclosed_region_note="美国大盘市值加权宽基",
            disclosed_sector_note="市值加权下大型科技股权重显著高于等权指数",
            annual_fee_note="表列运作费低于部分同类主动及等权 QDII，具体以公告为准",
            public_daily_limit_note="常见小额日限购，需核对当次渠道剩余额度",
            public_min_purchase_amount="10.00",
            public_purchase_fee_note="C类公开申购费 0%",
            public_redemption_fee_note="持有不足7天 1.50%，之后以最新公告为准",
            settlement_note="QDII 确认与到账按海外交易日顺延",
            peer_group="us_broad_equity",
            strength_note="运作费较低，直接跟踪市值加权标普500。",
            risk_note="大型科技股占比高，若组合已有较多科技主题基金，会进一步叠加同源科技波动。",
            comparison_note="费率占优但行业集中度高于等权方案，且常受极小日限额制约。",
        ),
        PublicCandidateSpec(
            code="008702",
            name="华夏黄金ETF联接C",
            share_class="C类",
            category="境内黄金现货联接",
            market_group="gold",
            benchmark_name="上海黄金交易所Au99.99现货实盘合约收盘价×95%+活期存款×5%",
            benchmark_currency="CNY",
            tracking_kind="gold",
            report_period="公开招募/定期报告",
            disclosed_region_note="通过目标黄金 ETF 跟踪境内人民币黄金现货 Au99.99",
            disclosed_sector_note="实物黄金敞口，与黄金矿业股的经营及股市估值风险不同",
            annual_fee_note="C类按日计提销售服务费，无申购费",
            public_purchase_fee_note="C类申购费 0%",
            public_redemption_fee_note="持有不足7天 1.50%，满7天以最新公告为准",
            settlement_note="境内 ETF 联接通常 T+1 确认，赎回到账以渠道页为准",
            peer_group="gold_spot",
            strength_note="跟踪人民币现货金价，与权益及债券资产相关性较低，可分散单一风险。",
            risk_note="无内生现金流，受实际利率、汇率与情绪影响，也可能在流动性冲击时与股市同跌。",
            comparison_note="与同基金 A 类对比需结合预计持有期与渠道前端折扣费率；区别于黄金股票基金。",
        ),
        PublicCandidateSpec(
            code="007195",
            name="长城短债债券C",
            share_class="C类",
            category="境内短债基金",
            market_group="cn_bond",
            benchmark_name="中债综合财富(1年以下)指数",
            benchmark_currency="CNY",
            tracking_kind="bond",
            report_period="公开招募/定期报告",
            disclosed_region_note="境内短期债券资产",
            disclosed_sector_note="主要配置中票、短融等信用类短债，需同时关注信用利差与杠杆水平",
            annual_fee_note="C类含销售服务费，低于股票型但高于同基金 A 类运作费",
            public_purchase_fee_note="C类申购费 0%",
            public_redemption_fee_note="持有不足7天 1.50%，之后费率按公告核对",
            settlement_note="境内债基通常 T+1 确认，大额或流动性紧张时需关注赎回到账周期",
            peer_group="cn_bond_bucket",
            strength_note="久期短、波动相对低，适合作为低波动防御垫。",
            risk_note="存在信用利差走阔、分红除权净值回落及短期利率上行风险。",
            comparison_note="与中长期利率债基相比久期风险更小，但承担一定信用债敞口；盘中估值常无法反映真实债市成交。",
        ),
        PublicCandidateSpec(
            code="021011",
            name="上银中债5-10年国开行债券指数C",
            share_class="C类",
            category="中长期政金债指数",
            market_group="cn_bond",
            benchmark_name="中债-5-10年国开行债券全价指数×95%+活期存款×5%",
            benchmark_currency="CNY",
            tracking_kind="bond",
            report_period="公开招募/定期报告",
            disclosed_region_note="境内政策性金融债（5-10年国开债）",
            disclosed_sector_note="利率敏感度高于短债，受中债国开收益率曲线及国债-国开利差影响",
            annual_fee_note="指数债基费率相对低，C类含销售服务费",
            public_purchase_fee_note="C类申购费 0%",
            public_redemption_fee_note="按持有期限分档，需以渠道页为准",
            settlement_note="境内债基官方净值晚间披露，盘中估算通常为 0 或失真",
            peer_group="cn_bond_bucket",
            strength_note="投向政策性金融债，信用风险低且利率下行时弹性较强。",
            risk_note="中长久期面临收益率上行回撤风险，需与超长国债仓位合并观察久期敞口。",
            comparison_note="判断方向须看中债国开收益率曲线及官方净值，不能依据盘中 0% 估值。",
        ),
        PublicCandidateSpec(
            code="004103",
            name="中信保诚稳悦债券C",
            share_class="C类",
            category="中长期利率债基",
            market_group="cn_bond",
            benchmark_name="中证综合债指数",
            benchmark_currency="CNY",
            tracking_kind="bond",
            report_period="公开招募/定期报告",
            disclosed_region_note="境内债券市场",
            disclosed_sector_note="实际季报久期和国债占比可能显著偏离基准，须按最新定期报告核实",
            annual_fee_note="C类含销售服务费",
            public_purchase_fee_note="C类申购费 0%",
            public_redemption_fee_note="按持有期限分档，以渠道为准",
            settlement_note="官方净值日终披露，需结合长端国债收益率变化观察",
            peer_group="cn_bond_bucket",
            strength_note="长端利率下行周期中对权益波动有较强对冲弹性。",
            risk_note="若持仓偏向超长国债，长端利率抬升时净值回撤幅度可能远超普通纯债基金。",
            comparison_note="需关注与政金债基金叠加后的组合整体久期暴露。",
        ),
        PublicCandidateSpec(
            code="027138",
            name="广发中证红利低波动指数C",
            share_class="C类",
            category="A股红利低波宽基",
            market_group="cn_equity",
            benchmark_name="中证红利低波动指数",
            benchmark_currency="CNY",
            tracking_kind="passive_index",
            report_period="公开招募/定期报告",
            disclosed_region_note="中国内地 A 股市场",
            disclosed_sector_note="行业上往往偏重金融（尤其是银行）、公用事业等高股息板块",
            annual_fee_note="指数基金运作费偏低，C类含销售服务费",
            public_purchase_fee_note="C类申购费 0%",
            public_redemption_fee_note="不足7天 1.50%，之后以最新公告为准",
            settlement_note="境内指数基金通常 T+1 确认",
            peer_group="cn_equity_bucket",
            strength_note="股息防御特征与高估值成长/科技风格相关性较低。",
            risk_note="金融/银行权重较高，若同时持有纯银行主题基金需核对底层成分股重叠。",
            comparison_note="与全市场宽基相比行业偏斜更明显，与银行主题存在重叠风险。",
        ),
        PublicCandidateSpec(
            code="014674",
            name="富国中证港股通互联网ETF发起式联接C",
            share_class="C类",
            category="港股互联网主题",
            market_group="hk_equity",
            benchmark_name="中证港股通互联网指数",
            benchmark_currency="HKD",
            tracking_kind="passive_index",
            report_period="公开招募/定期报告",
            disclosed_region_note="经港股通投资香港上市互联网龙头",
            disclosed_sector_note="单一行业与前十大重仓股高度集中",
            annual_fee_note="ETF联接基金 C 类含销售服务费",
            public_purchase_fee_note="C类申购费 0%",
            public_redemption_fee_note="按持有期限分档，以渠道为准",
            settlement_note="受港股通交易日历影响，涉及港元兑人民币汇率折算",
            peer_group="hk_equity_bucket",
            strength_note="提供独立于美股科技与 A 股金融的港股互联网敞口。",
            risk_note="单一主题波动剧烈，受港股流动性、政策与港元汇率共同影响。",
            comparison_note="评估时应核对目标 ETF 前十大重仓与港股通互联网人民币口径指数，而非仅看恒生指数。",
        ),
        PublicCandidateSpec(
            code="016665",
            name="天弘全球高端制造混合(QDII)C",
            share_class="C类",
            category="全球主动制造/科技QDII",
            market_group="global_qdii",
            benchmark_name="纳斯达克100/恒生指数/债券复合基准",
            benchmark_currency="MULTI",
            tracking_kind="active_qdii",
            report_period="公开招募/定期报告",
            disclosed_region_note="跨美国、中国内地、中国香港、日本等多地配置",
            disclosed_sector_note="主动管理风格下信息技术及制造硬件权重可能高度集中，需按最新季报核实",
            annual_fee_note="主动 QDII 运作费普遍高于被动指数基金",
            public_purchase_fee_note="C类申购费 0%",
            public_redemption_fee_note="按确认批次费龄计收，不足7天 1.50%",
            settlement_note="QDII 申赎确认及到账周期较长，需核对当次渠道规则",
            peer_group="global_active_qdii",
            strength_note="跨区域选股可覆盖部分非美高端制造标的。",
            risk_note="主动选股偏离基准、汇率敞口未知、季末后调仓不可见，且常与其他科技 QDII 个股重叠。",
            comparison_note="与宽基美股指数相比费用更高且底层透明度受季报滞后限制。",
        ),
    ),
)


def build_public_evidence_bundle(
    *,
    catalog: PublicCatalog,
    market_quotes_payload: Mapping[str, Any],
    market_snapshots_by_code: Mapping[str, Mapping[str, Any]],
    metadata_by_code: Mapping[str, Mapping[str, Any]],
    as_of_iso: str,
    dossiers_by_code: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Assemble public-only evidence & candidate facts strictly independent of user holdings.

    IMPORTANT PRIVACY INVARIANT:
    This function NEVER inspects user holdings, amounts, weights, cash balances,
    journals, or personal Alipay channel overrides. The candidate list comes solely
    from ``catalog.candidates``.
    """
    evidence: dict[str, dict[str, Any]] = {}
    dossiers_map = dossiers_by_code or {}

    def add_evidence(
        *,
        kind: str,
        source: str,
        record: str,
        obtained_at: str | None,
        status: str,
        url: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> str:
        eid = f"pe{len(evidence) + 1}"
        cleaned_details = {k: v for k, v in (details or {}).items() if v is not None and v != ""}
        evidence[eid] = {
            "id": eid,
            "kind": kind,
            "source": source,
            "record": record,
            "obtained_at": obtained_at,
            "status": status,
            "url": _safe_url(url),
            "details": cleaned_details,
        }
        return eid

    # 1. 公开市场行情（来自主库 market_quote_snapshots，只读公开行情表，与持仓无关）
    market_items: list[dict[str, Any]] = []
    quotes_by_symbol: dict[str, Mapping[str, Any]] = {
        str(item.get("symbol") or ""): item
        for item in market_quotes_payload.get("items", [])
        if item.get("symbol")
    }
    market_group_map = {
        "NDX": ("us_equity", "美股"),
        "SPX": ("us_equity", "美股"),
        "AU9999": ("gold", "黄金"),
        "CSI_AGG_BOND": ("cn_bond", "境内债券"),
        "CN10Y_YIELD": ("cn_bond", "境内债券"),
        "CN10Y_CDB_YIELD": ("cn_bond", "境内债券"),
        "CSI_ALL_SHARE": ("cn_equity", "A股"),
        "CSI300": ("cn_equity", "A股"),
        "CSI_BANKS": ("cn_equity", "A股"),
        "CSI_DIV_LOW_VOL": ("cn_equity", "A股"),
        "CSI_DIGITAL_ECON": ("cn_equity", "A股"),
        "HSI": ("hk_equity", "港股"),
        "CSI_HKC_INTERNET": ("hk_equity", "港股"),
        "USDCNY_PARITY": ("fx", "汇率"),
        "USDCNH": ("fx", "汇率"),
        "HKDCNY_PARITY": ("fx", "汇率"),
        "HKDCNH": ("fx", "汇率"),
    }
    for symbol, quote in quotes_by_symbol.items():
        group_key, group_label = market_group_map.get(symbol, ("other", str(quote.get("market") or "市场")))
        q_status = str(quote.get("status") or "missing")
        if quote.get("session_status") == "unknown" and q_status == "fresh":
            q_status = "calendar_or_session_unknown"
        is_bond_yield = quote.get("instrument_type") == "bond_yield"
        change_value = quote.get("change_value")
        change_bp = round(float(change_value) * 100, 2) if is_bond_yield and isinstance(change_value, (int, float)) else None
        quote_details: dict[str, Any] = {
            "市场": group_label,
            "交易日": quote.get("trade_date"),
            "报价时间": quote.get("quoted_at"),
            "币种": quote.get("currency"),
            "时段状态": quote.get("session_label"),
            "提示": quote.get("warning"),
        }
        if is_bond_yield:
            quote_details["收益率(%)"] = quote.get("last_price")
            quote_details["变动(bp)"] = change_bp
        else:
            quote_details["最新值"] = quote.get("last_price")
            quote_details["涨跌幅(%)"] = quote.get("change_pct")
        eid = add_evidence(
            kind="market_quote",
            source=str(quote.get("source") or "市场行情快照"),
            record=f"{quote.get('name') or symbol}（{symbol}）",
            obtained_at=quote.get("fetched_at"),
            status=q_status,
            url=quote.get("source_url"),
            details=quote_details,
        )
        market_items.append(
            {
                "symbol": symbol,
                "market_key": group_key,
                "market_label": group_label,
                "instrument_type": quote.get("instrument_type"),
                "name": str(quote.get("name") or symbol),
                "currency": str(quote.get("currency") or "CNY"),
                "trade_date": quote.get("trade_date"),
                "quoted_at": quote.get("quoted_at"),
                "last_price": quote.get("last_price"),
                "change_value": change_value,
                "change_bp": change_bp,
                "change_pct": None if is_bond_yield else quote.get("change_pct"),
                "status": q_status,
                "session_label": str(quote.get("session_label") or "时段未知"),
                "warning": quote.get("warning"),
                "evidence_id": eid,
            }
        )

    # 补充显式注入的公开市场/收益率曲线/官方收盘证据
    for extra in catalog.extra_market_facts:
        eid = add_evidence(
            kind="public_market_fact",
            source=extra.source,
            record=f"{extra.indicator}：{extra.value_text}",
            obtained_at=extra.observed_at,
            status=extra.status,
            url=extra.url,
            details={
                "市场": extra.market_label,
                "交易日": extra.trade_date,
                "币种": extra.currency,
                "单位": extra.unit,
                "变动": extra.change_text,
                "口径说明": extra.basis_note,
            },
        )
        market_items.append(
            {
                "symbol": f"FACT_{extra.market_key}_{len(market_items) + 1}",
                "market_key": extra.market_key,
                "market_label": extra.market_label,
                "name": extra.indicator,
                "currency": extra.currency,
                "trade_date": extra.trade_date,
                "quoted_at": extra.observed_at,
                "last_price": extra.value_text,
                "change_pct": extra.change_text,
                "status": extra.status,
                "session_label": extra.basis_note or "公开日终/官方读数",
                "warning": None,
                "evidence_id": eid,
            }
        )

    # 2. 独立公开候选池（严格只遍历 catalog.candidates，绝不混入用户持有列表）
    public_candidates: list[dict[str, Any]] = []
    for spec in catalog.candidates:
        ev_ids: list[str] = []
        dossier = dossiers_map.get(spec.code) if isinstance(dossiers_map.get(spec.code), Mapping) else None
        d_disc = (dossier.get("holdings_disclosure") or {}) if dossier else {}
        d_disc_prov = (d_disc.get("provenance") or {}) if isinstance(d_disc, Mapping) else {}
        d_fees = (dossier.get("fees") or {}) if dossier else {}
        d_fees_prov = (d_fees.get("provenance") or {}) if isinstance(d_fees, Mapping) else {}

        filing_period = d_disc.get("report_period") or spec.report_period
        filing_data_date = d_disc_prov.get("data_date") or d_disc.get("report_period")
        filing_source = d_disc_prov.get("source") or spec.filing_source or "公开基金招募与定期报告目录"
        filing_url = d_disc_prov.get("source_url") or spec.filing_url
        dossier_top_stocks = [
            (str(s.get("name") or s.get("code") or ""), f"{s.get('weight_pct')}%")
            for s in (d_disc.get("top_stocks") or [])[:5]
            if isinstance(s, Mapping) and (s.get("name") or s.get("code"))
        ]
        top_holdings_pairs = dossier_top_stocks or list(spec.disclosed_top_holdings)

        # 公开季报 / 产品定位证据（严格保留真实资料日期，不以报告生成时间冒充）
        filing_eid = add_evidence(
            kind="public_filing",
            source=filing_source,
            record=f"{spec.code} {spec.name} · 公开产品与披露摘要",
            obtained_at=d_disc_prov.get("fetched_at"),
            status="recorded" if filing_data_date else "catalog_summary",
            url=filing_url,
            details={
                "份额类别": spec.share_class,
                "业绩比较基准": spec.benchmark_name,
                "基准币种": spec.benchmark_currency,
                "披露期": filing_period,
                "资料日期": filing_data_date or "未核对最新季报日期",
                "地区说明": spec.disclosed_region_note,
                "行业说明": spec.disclosed_sector_note,
                "披露重仓摘录": "、".join(f"{k} {v}" for k, v in top_holdings_pairs) or None,
            },
        )
        ev_ids.append(filing_eid)

        # Use the dossier provenance only when the evidence actually uses its fees.
        has_dossier_fees = d_fees.get("total_annual_fee_pct") is not None
        rule_data_date = d_fees_prov.get("data_date") if has_dossier_fees else spec.rule_effective_date
        rule_source = d_fees_prov.get("source") if has_dossier_fees else spec.rule_source
        rule_url = d_fees_prov.get("source_url") if has_dossier_fees else spec.rule_url
        annual_fee_detail = spec.annual_fee_note
        if has_dossier_fees:
            annual_fee_detail = (
                f"管理费 {d_fees.get('management_fee_pct')}% + 托管费 {d_fees.get('custody_fee_pct')}% + "
                f"销售服务费 {d_fees.get('sales_service_fee_pct')}% = 年化 {d_fees.get('total_annual_fee_pct')}%"
            )
        rule_eid = add_evidence(
            kind="public_rule",
            source=rule_source or "公开基金公告与费率说明",
            record=f"{spec.code} 公开费率与限额规则",
            obtained_at=d_fees_prov.get("fetched_at") if has_dossier_fees else None,
            status="recorded" if rule_data_date else "needs_channel_check",
            url=rule_url,
            details={
                "资料日期": rule_data_date or "未知",
                "生效日": spec.rule_effective_date,
                "运作费口径": annual_fee_detail,
                "限额口径": spec.public_daily_limit_note,
                "公开限额(元)": spec.public_daily_limit_amount,
                "公开起购额(元)": spec.public_min_purchase_amount,
                "申购费口径": spec.public_purchase_fee_note,
                "赎回费口径": spec.public_redemption_fee_note,
                "确认与到账口径": spec.settlement_note,
            },
        )
        ev_ids.append(rule_eid)

        # 若主库公开净值表恰好有该公开候选产品的官方净值，仅作为公开净值事实引用（不标记是否持有）
        snap = market_snapshots_by_code.get(spec.code)
        nav_eid = None
        if snap and snap.get("latest_nav") is not None:
            meta = metadata_by_code.get(spec.code) or {}
            nav_eid = add_evidence(
                kind="public_nav",
                source=str(snap.get("source") or "公开官方净值"),
                record=f"{spec.code} 官方单位净值 {snap.get('latest_nav')}",
                obtained_at=snap.get("fetched_at"),
                status="ok",
                url=meta.get("source_url"),
                details={
                    "净值日": snap.get("nav_date"),
                    "单位净值": snap.get("latest_nav"),
                    "日涨跌幅(%)": snap.get("daily_return_pct"),
                },
            )
            ev_ids.append(nav_eid)

        public_candidates.append(
            {
                "code": spec.code,
                "name": spec.name,
                "share_class": spec.share_class,
                "category": spec.category,
                "market_group": spec.market_group,
                "benchmark_name": spec.benchmark_name,
                "benchmark_currency": spec.benchmark_currency,
                "tracking_kind": spec.tracking_kind,
                "report_period": spec.report_period,
                "disclosed_region_note": spec.disclosed_region_note,
                "disclosed_sector_note": spec.disclosed_sector_note,
                "disclosed_top_holdings": list(spec.disclosed_top_holdings),
                "annual_fee_note": spec.annual_fee_note,
                "public_daily_limit_note": spec.public_daily_limit_note,
                "public_daily_limit_amount": spec.public_daily_limit_amount,
                "public_min_purchase_amount": spec.public_min_purchase_amount,
                "public_purchase_fee_note": spec.public_purchase_fee_note,
                "public_redemption_fee_note": spec.public_redemption_fee_note,
                "settlement_note": spec.settlement_note,
                "peer_group": spec.peer_group,
                "strength_note": spec.strength_note,
                "risk_note": spec.risk_note,
                "comparison_note": spec.comparison_note,
                "filing_evidence_id": filing_eid,
                "rule_evidence_id": rule_eid,
                "nav_evidence_id": nav_eid,
                "evidence_ids": ev_ids,
            }
        )

    return {
        "catalog_version": catalog.catalog_version,
        "as_of": as_of_iso,
        "markets": market_items,
        "candidates": public_candidates,
        "evidence": evidence,
    }
