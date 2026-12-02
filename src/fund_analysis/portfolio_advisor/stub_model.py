"""Public-data model input builder, in-process deterministic stub, and strict validator.

Guarantees that user holdings, cash balances, journals, and Alipay personal checks
never enter the model payload. Validates all evidence IDs and bans execution
directives or account-level amounts in model output.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping

PUBLIC_MODEL_CONFIG = "portfolio-public-v1"
LOCAL_STUB_MODEL_NAME = "local-public-stub-v1"
LOCAL_STUB_LABEL = "本地规则替身（公开资料模式，未调用外部模型）"
MAX_MODEL_OUTPUT_BYTES = 32_768

# 严禁模型返回中出现账户级或执行指令级字段
FORBIDDEN_REPLY_KEYS = frozenset(
    {
        "amount",
        "amounts",
        "shares",
        "order",
        "orders",
        "execute",
        "execution",
        "account",
        "account_id",
        "cash",
        "balance",
        "holding_amount",
        "profit",
    }
)


@dataclass(frozen=True)
class PublicModelReply:
    body: str
    model_name: str = LOCAL_STUB_MODEL_NAME
    model_source: str = "local_stub"


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("模型返回包含重复 JSON 键")
    return out


def build_public_model_payload(public_bundle: Mapping[str, Any]) -> dict[str, Any]:
    """Build strictly whitelisted public-only model context from the independent catalog."""
    markets = [
        {
            "symbol": item["symbol"],
            "market_key": item["market_key"],
            "market_label": item["market_label"],
            "name": item["name"],
            "currency": item["currency"],
            "trade_date": item["trade_date"],
            "last_price": item["last_price"],
            "change_pct": item["change_pct"],
            "status": item["status"],
            "session_label": item["session_label"],
            "evidence_id": item["evidence_id"],
        }
        for item in public_bundle["markets"]
    ]
    candidates = [
        {
            "code": item["code"],
            "name": item["name"],
            "share_class": item["share_class"],
            "category": item["category"],
            "market_group": item["market_group"],
            "benchmark_name": item["benchmark_name"],
            "benchmark_currency": item["benchmark_currency"],
            "tracking_kind": item["tracking_kind"],
            "report_period": item["report_period"],
            "disclosed_region_note": item["disclosed_region_note"],
            "disclosed_sector_note": item["disclosed_sector_note"],
            "annual_fee_note": item["annual_fee_note"],
            "public_daily_limit_note": item["public_daily_limit_note"],
            "public_purchase_fee_note": item["public_purchase_fee_note"],
            "public_redemption_fee_note": item["public_redemption_fee_note"],
            "peer_group": item["peer_group"],
            "strength_note": item["strength_note"],
            "risk_note": item["risk_note"],
            "comparison_note": item["comparison_note"],
            "evidence_ids": list(item["evidence_ids"]),
        }
        for item in public_bundle["candidates"]
    ]
    # 仅传证据元数据摘要，不含个人记录、账号或外部 URL 凭据
    evidence_summary = {
        eid: {
            "kind": row["kind"],
            "source": row["source"],
            "record": row["record"],
            "status": row["status"],
            "obtained_at": row["obtained_at"],
        }
        for eid, row in public_bundle["evidence"].items()
    }
    return {
        "version": PUBLIC_MODEL_CONFIG,
        "mode": "public_catalog_only",
        "catalog_version": public_bundle["catalog_version"],
        "as_of": public_bundle["as_of"],
        "timezone": "Asia/Shanghai",
        "markets": markets,
        "candidates": candidates,
        "evidence": evidence_summary,
    }


async def local_public_stub(payload: dict[str, Any]) -> PublicModelReply:
    """In-process deterministic stub adhering to the public-data prompt contract."""
    markets_by_group: dict[str, list[dict[str, Any]]] = {}
    for item in payload["markets"]:
        markets_by_group.setdefault(item["market_key"], []).append(item)

    market_views: list[dict[str, Any]] = []
    for market_key, items in markets_by_group.items():
        label = items[0]["market_label"]
        fresh_ids = [it["evidence_id"] for it in items if it["status"] == "fresh"]
        stale_ids = [it["evidence_id"] for it in items if it["status"] != "fresh"]
        all_ids = [it["evidence_id"] for it in items]
        currencies = sorted({str(it["currency"]) for it in items if it.get("currency")})
        dates = sorted({str(it["trade_date"]) for it in items if it.get("trade_date")})
        basis_hint = (
            f"涵盖 {', '.join(currencies)} 口径，交易日 {', '.join(dates) or '待补'}；"
            "指数点位或曲线读数不等同于单只基金人民币净值回报。"
        )
        if market_key == "us_equity":
            interpretation = "美股需区分市值加权与等权集中度，并结合美元兑人民币汇率折算口径理解 QDII 净值差异。"
            counter = "单日反弹与月度回撤可能方向相反，价格指数不含分红与汇率影响。"
        elif market_key == "gold":
            interpretation = "黄金需区分境内人民币现货 Au99.99 与海外美元金价，并与黄金股票的股市风险分开看。"
            counter = "现货金价波动不保证持续避险，短期回撤同样可能放大。"
        elif market_key == "cn_bond":
            interpretation = "境内债市需看对应期限收益率曲线与官方净值，区分短债信用利差与长债久期弹性。"
            counter = "债基盘中估值常失真或为零，利率上行时中长久期债基回撤更明显。"
        elif market_key == "cn_equity":
            interpretation = "A 股需区分全市场宽基、红利低波与单一行业指数，避免忽视底层板块重叠。"
            counter = "单日指数涨跌不能替代中长期估值与盈利周期判断。"
        elif market_key == "hk_equity":
            interpretation = "港股主题波动较大，观察恒生指数之外仍须回到具体跟踪指数与港元汇率口径。"
            counter = "高集中度主题指数在流动性收紧时波动显著高于大盘。"
        elif market_key == "fx":
            interpretation = "汇率中间价与离岸即期分属不同时点与口径，QDII 与港股通官方折算不能直接与原币指数涨跌相加。"
            counter = "缺少基金实际对冲比例和估值时点，精确汇率贡献保持未知。"
        else:
            interpretation = f"{label}公开行情供方向参考，须按具体基金合同与最新季报核对关联。"
            counter = "公开指数与具体主动基金底层持仓之间存在偏离。"

        gaps: list[str] = []
        if stale_ids:
            gaps.append("部分公开行情陈旧、缺失或交易时段未知，已单独标示。")
        if market_key in {"us_equity", "hk_equity", "fx"}:
            gaps.append("缺少当期实时估值汇率与底层对冲比例，精确人民币折算贡献未知。")

        market_views.append(
            {
                "market_key": market_key,
                "market_label": label,
                "interpretation": interpretation,
                "basis_distinction": basis_hint,
                "supporting_evidence_ids": fresh_ids or all_ids[:1],
                "counter_evidence_ids": stale_ids,
                "counterargument": counter,
                "gaps": gaps,
            }
        )

    candidate_views: list[dict[str, Any]] = []
    peers: dict[str, list[dict[str, Any]]] = {}
    for cand in payload["candidates"]:
        ev_ids = list(cand["evidence_ids"])
        if cand.get("peer_group"):
            peers.setdefault(str(cand["peer_group"]), []).append(cand)
        missing_facts = ["季末披露后的当期调仓与实时底层权重未知"]
        if cand["tracking_kind"] in {"passive_index", "active_qdii"} and cand["benchmark_currency"] != "CNY":
            missing_facts.append("外币基准折算人民币的当期精确跟踪偏离与汇率贡献待同口径复核")
        missing_facts.append("渠道当次实际起购额、剩余限额、费率及确认到账日须在应用内或支付宝下单页核对")

        candidate_views.append(
            {
                "code": cand["code"],
                "category": cand["category"],
                "summary": cand["strength_note"] or f"{cand['category']}公开候选，基准为 {cand['benchmark_name']}。",
                "basis_note": (
                    f"份额类别 {cand['share_class']}，基准币种 {cand['benchmark_currency']}；"
                    "公开季报仅代表披露时点结构，不等同于当前实时仓位。"
                ),
                "supporting_evidence_ids": ev_ids[:2] if ev_ids else [],
                "counter_evidence_ids": ev_ids[1:2] if len(ev_ids) > 1 else ev_ids[:1],
                "counterargument": cand["risk_note"] or "存在市场波动、费用磨损及基准偏离风险。",
                "missing_facts": missing_facts,
                "next_review_condition": "当基金发布新季报、公告调整限额或费率，或基准指数出现显著波动时重新核对。",
            }
        )

    comparisons: list[dict[str, Any]] = []
    for peer_group, group_items in peers.items():
        if len(group_items) < 2:
            continue
        codes = [it["code"] for it in group_items]
        ev_ids = [eid for it in group_items for eid in it["evidence_ids"][:2]]
        # 去重保持顺序
        dedup_ev_ids = list(dict.fromkeys(ev_ids))
        summary_parts = [
            f"{it['code']}（{it['share_class']}）：{it['comparison_note'] or it['strength_note']}"
            for it in group_items
        ]
        comparisons.append(
            {
                "peer_group": peer_group,
                "title": f"同方向公开对比（{' / '.join(codes)}）",
                "candidate_codes": codes,
                "summary": " ".join(summary_parts),
                "supporting_evidence_ids": dedup_ev_ids,
                "tradeoff": "需结合预计持有期、A/C 综合费率、底层行业重叠及当次渠道剩余额度综合取舍，不构成执行指令。",
            }
        )

    reply = {
        "schema_version": PUBLIC_MODEL_CONFIG,
        "market_views": market_views,
        "candidate_views": candidate_views,
        "comparisons": comparisons,
    }
    return PublicModelReply(body=_encode(reply))


def _check_forbidden_keys(obj: object) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).lower() in FORBIDDEN_REPLY_KEYS:
                raise ValueError(f"模型返回包含禁止字段: {key}")
            _check_forbidden_keys(value)
    elif isinstance(obj, list):
        for item in obj:
            _check_forbidden_keys(item)


def _valid_id_list(value: object, allowed: set[str], *, allow_empty: bool = False) -> bool:
    if not isinstance(value, list):
        return False
    if not allow_empty and not value:
        return False
    return all(isinstance(entry, str) and entry in allowed for entry in value) and len(set(value)) == len(value)


def validate_public_model_reply(body: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Strictly validate structure, evidence IDs, candidate scope, and no account fields."""
    if not isinstance(body, str) or len(body.encode("utf-8")) > MAX_MODEL_OUTPUT_BYTES:
        raise ValueError("模型返回为空或超过长度上限")
    parsed = json.loads(body, object_pairs_hook=_unique_keys)
    if not isinstance(parsed, dict):
        raise ValueError("模型返回必须为 JSON 对象")
    expected_top = {"schema_version", "market_views", "candidate_views", "comparisons"}
    if set(parsed) != expected_top:
        raise ValueError("模型返回顶层字段不符合契约")
    if parsed["schema_version"] != PUBLIC_MODEL_CONFIG:
        raise ValueError("模型返回 schema_version 不匹配")
    _check_forbidden_keys(parsed)

    allowed_evidence = set(payload["evidence"].keys())
    allowed_markets = {item["market_key"] for item in payload["markets"]}
    allowed_candidates = {item["code"] for item in payload["candidates"]}

    if not isinstance(parsed["market_views"], list):
        raise ValueError("market_views 必须为列表")
    seen_markets: set[str] = set()
    for item in parsed["market_views"]:
        expected_market_keys = {
            "market_key",
            "market_label",
            "interpretation",
            "basis_distinction",
            "supporting_evidence_ids",
            "counter_evidence_ids",
            "counterargument",
            "gaps",
        }
        if not isinstance(item, dict) or set(item) != expected_market_keys:
            raise ValueError("market_views 条目字段不符合契约")
        mkey = item["market_key"]
        if mkey not in allowed_markets or mkey in seen_markets:
            raise ValueError(f"market_key 非法或重复: {mkey}")
        seen_markets.add(mkey)
        for text_field in ("market_label", "interpretation", "basis_distinction", "counterargument"):
            if not isinstance(item[text_field], str) or not item[text_field].strip():
                raise ValueError(f"market_views.{text_field} 不能为空")
        if not _valid_id_list(item["supporting_evidence_ids"], allowed_evidence, allow_empty=False):
            raise ValueError("market_views.supporting_evidence_ids 引用了非法证据 ID")
        if not _valid_id_list(item["counter_evidence_ids"], allowed_evidence, allow_empty=True):
            raise ValueError("market_views.counter_evidence_ids 引用了非法证据 ID")
        if not isinstance(item["gaps"], list) or not all(isinstance(g, str) for g in item["gaps"]):
            raise ValueError("market_views.gaps 格式无效")

    if not isinstance(parsed["candidate_views"], list):
        raise ValueError("candidate_views 必须为列表")
    seen_codes: set[str] = set()
    for item in parsed["candidate_views"]:
        expected_cand_keys = {
            "code",
            "category",
            "summary",
            "basis_note",
            "supporting_evidence_ids",
            "counter_evidence_ids",
            "counterargument",
            "missing_facts",
            "next_review_condition",
        }
        if not isinstance(item, dict) or set(item) != expected_cand_keys:
            raise ValueError("candidate_views 条目字段不符合契约")
        code = item["code"]
        if code not in allowed_candidates or code in seen_codes:
            raise ValueError(f"candidate code 非法或重复: {code}")
        seen_codes.add(code)
        for text_field in ("category", "summary", "basis_note", "counterargument", "next_review_condition"):
            if not isinstance(item[text_field], str) or not item[text_field].strip():
                raise ValueError(f"candidate_views.{text_field} 不能为空")
        if not _valid_id_list(item["supporting_evidence_ids"], allowed_evidence, allow_empty=False):
            raise ValueError("candidate_views.supporting_evidence_ids 引用了非法证据 ID")
        if not _valid_id_list(item["counter_evidence_ids"], allowed_evidence, allow_empty=True):
            raise ValueError("candidate_views.counter_evidence_ids 引用了非法证据 ID")
        if not isinstance(item["missing_facts"], list) or not all(isinstance(x, str) for x in item["missing_facts"]):
            raise ValueError("candidate_views.missing_facts 格式无效")

    if not isinstance(parsed["comparisons"], list):
        raise ValueError("comparisons 必须为列表")
    for item in parsed["comparisons"]:
        expected_comp_keys = {
            "peer_group",
            "title",
            "candidate_codes",
            "summary",
            "supporting_evidence_ids",
            "tradeoff",
        }
        if not isinstance(item, dict) or set(item) != expected_comp_keys:
            raise ValueError("comparisons 条目字段不符合契约")
        if not _valid_id_list(item["candidate_codes"], allowed_candidates, allow_empty=False):
            raise ValueError("comparisons.candidate_codes 包含未知候选代码")
        if not _valid_id_list(item["supporting_evidence_ids"], allowed_evidence, allow_empty=False):
            raise ValueError("comparisons.supporting_evidence_ids 引用了非法证据 ID")
        for text_field in ("peer_group", "title", "summary", "tradeoff"):
            if not isinstance(item[text_field], str) or not item[text_field].strip():
                raise ValueError(f"comparisons.{text_field} 不能为空")

    return parsed
