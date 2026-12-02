"""Compare alternatives using a curated, offline catalogue of news facts."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from ..market_linkage import FUND_MARKET_LINKAGE_REGISTRY
from ..simulation.rules import FundRule
from ..simulation.store import utc_text


@dataclass(frozen=True)
class NewsFact:
    event: str
    claim: str
    value: str
    source: str
    url: str
    published_at: date | datetime
    obtained_at: datetime
    fund_code: str | None = None
    benchmark: str | None = None
    holding_date: date | None = None
    effective_date: date | None = None
    access: Literal["ok", "blocked"] = "ok"
    is_news: bool = True
    valid_until: datetime | None = None
    quote_permission: str = "原文链接与独立核实的事实"

    def available_at(self, cutoff: datetime) -> bool:
        published = self.published_at
        if isinstance(published, datetime):
            return published <= self.obtained_at <= cutoff
        # For a date-only release, observed time establishes availability without inventing a clock time.
        return self.obtained_at <= cutoff and published <= self.obtained_at.date()


PERSONAL_GAPS = [
    "投资期限、用款日期及金额",
    "扣除在途申赎、定投和预留后的可用资金",
    "当前仓位、目标区间及行业和地区集中度上限",
    "可接受回撤和触发后的处理方式",
    "支付宝当次费率、开放状态、限额及确认到账日期",
    "份额类别、可赎回批次、份额和费龄",
]


def build_candidate_plan(
    news: tuple[NewsFact, ...], codes: Sequence[str], rule_refs: dict[str, tuple[FundRule, str]],
    as_of: datetime, source: Callable[..., str], expires: list[datetime],
) -> dict:
    benchmarks = {
        code: {component.quote_symbol for component in spec.components}
        for code in codes if (spec := FUND_MARKET_LINKAGE_REGISTRY.get(code))
    }
    events: dict[str, list[str]] = {}
    fund_refs: dict[str, list[str]] = defaultdict(list)
    conflicts: set[str] = set()
    # The local catalogue supplies reviewed event and claim identities, including across mirror URLs.
    unique: dict[tuple[str, str, str], NewsFact] = {}
    values: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in sorted(news, key=lambda item: (item.access != "ok", bool(item.valid_until and item.valid_until <= as_of))):
        if not row.is_news or not row.available_at(as_of):
            continue
        claim = (row.event, row.claim)
        unique.setdefault((*claim, row.value), row)
        if row.access == "ok" and (row.valid_until is None or row.valid_until > as_of):
            values[claim].add(row.value)

    for (event, claim, _), row in unique.items():
        linked = [code for code in codes if code == row.fund_code] if row.fund_code else [
            code for code, symbols in benchmarks.items() if row.benchmark in symbols
        ]
        conflicting = len(values[(event, claim)]) > 1
        if row.access != "ok":
            status = "news_blocked"
        elif row.valid_until is not None and row.valid_until <= as_of:
            status = "stale"
        elif conflicting:
            status = "conflict"
        elif row.holding_date is not None:
            status = "news_historical"
        else:
            status = "news_related" if linked else "news_background"

        ref = source(row.source, f"{claim} · {row.value}", utc_text(row.obtained_at), status,
                     url=row.url, **{
                         "发布时间": row.published_at.isoformat(),
                         "时间精度": "时点" if isinstance(row.published_at, datetime) else "日期",
                         "持仓披露时点": row.holding_date.isoformat() if row.holding_date is not None else None,
                         "适用日期": row.effective_date.isoformat() if row.effective_date is not None else None,
                         "关联": ("基金披露 · " if row.fund_code else "已核验基准背景 · ") + "、".join(linked)
                         if linked else "市场背景 · 缺少基金关联证据",
                         "基准标的": row.benchmark if linked and not row.fund_code else None,
                         "访问结果": "可读" if row.access == "ok" else "原文未能读取",
                         "引用条件": row.quote_permission,
                     })
        events.setdefault(event, []).append(ref)
        if status in {"news_blocked", "stale"}:
            continue
        for code in linked:
            fund_refs[code].append(ref)
            if conflicting:
                conflicts.add(code)
        if linked and row.valid_until is not None:
            expires.append(row.valid_until)

    return {
        "events": [{"label": label, "evidence_ids": refs} for label, refs in events.items()],
        "personal_gaps": PERSONAL_GAPS,
        "funds": [
            {"code": code, "candidates": compare(fund_refs[code], code in conflicts, rule_refs.get(code))}
            for code in codes
        ],
    }


def compare(refs: list[str], conflict: bool, rule_ref: tuple[FundRule, str] | None) -> list[dict]:
    has_news = bool(refs)
    buy = "申购费未知，需核对支付宝当次费率。"
    sell = "赎回费未知，需按可赎回批次核对费龄和费率。"
    manual = "本候选新增申赎费为 0，已持份额继续承担基金运作费。"
    if rule_ref:
        rule, fee_id = rule_ref
        rate_table = "、".join(
            f"{tier.min_days} 天起{'至不足 ' + str(tier.max_days) + ' 天' if tier.max_days is not None else ''} {tier.rate:.2%}"
            for tier in rule.redemption_fee_tiers
        )
        buy = f"模拟申购费率 {rule.subscription_fee_rate:.2%}。新增份额仍承担运作费，实际费率按支付宝核对。"
        sell = f"模拟赎回费率按确认批次计，{rate_table}。实际金额及费龄待核。"
        refs = [*refs, fee_id]
    if conflict:
        evidence_note = "同一事件的来源说法冲突，方向保持未知。"
    elif has_news:
        evidence_note = "基金公告、披露或基准新闻可供复核，当前底层持仓与实际汇率敞口未知。"
    else:
        evidence_note = "缺少与该基金有可核验关联的新闻。"
    buy_window = "若当次申购截止时间更早，以该截止时间为准。"
    rows = [
        ("持有", "目标区间内且期限相容时，可比较维持现有仓位。", "继续承担行业、汇率和回撤风险。",
         manual, "目标仓位、当前权重及回撤待确认。", "个人风险线、用款计划或基金投资范围变化时重评。", None),
        ("加仓", "现有仓位低于目标下沿时，可比较补仓。", "当期敞口未知，加仓会放大重叠暴露。",
         buy, "可用现金、仓位上限、申购起点及剩余额度待确认。", "定投使仓位达标、申购暂停或额度耗尽时失效。", buy_window),
        ("减仓", "仓位或回撤超限、用款日期确定时，可比较减少敞口。", "可能承担赎回费并错过回升，到账日期也可能晚于用款。",
         sell, "可卖批次、最小剩余份额、到账时间待确认。", "费龄、份额、到账日改变或回到目标区间时重评。",
         "若当次赎回截止时间更早，以该截止时间为准。"),
        ("分批建仓", "同类敞口不足且长期期限相容时，可比较分批投入。", "分批仍承担下跌风险，上涨时后续批次成本可能更高。",
         buy, "总投入、批次及下一批条件待确认，每批复核费率与额度。", "目标、资金或集中度变化时停止，后续每批重新分析。", buy_window),
        ("观察", "渠道状态和个人约束尚未齐备，可先核对证据。", "等待可能错过价格变化，已有仓位仍暴露在原风险中。",
         manual, "核对最新净值日、基金披露、支付宝交易页和个人输入。", "新证据补齐或来源更正时重评。", None),
    ]
    return [
        {"label": label, "status": "可观察" if label == "观察" else "待确认条件",
         "basis": basis + evidence_note, "counterargument": counter, "fees": fees,
         "constraints": constraints, "invalidation": invalidation,
         "window": window, "evidence_ids": refs}
        for label, basis, counter, fees, constraints, invalidation, window in rows
    ]
