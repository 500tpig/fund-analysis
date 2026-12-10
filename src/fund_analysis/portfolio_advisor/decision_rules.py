"""Versioned rule settings and the official-NAV cooling-off calculation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..simulation.rules import SHANGHAI
from ..trading_calendar import CALENDAR_CN_STOCK
from .cash_ledger import d_val, safe_is_trading_day

Percent = Annotated[Decimal, Field(gt=0, lt=100)]
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]


class Discipline(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cash_floor: Money = Decimal("50000")
    single_pct: Percent = Decimal("15")
    tech_qdii_pct: Percent = Decimal("35")
    qdii_pct: Percent = Decimal("60")
    cn_equity_pct: Percent = Decimal("20")
    hk_theme_pct: Percent = Decimal("15")
    one_time_budget: Money = Decimal("80000")
    monthly_budget: Money = Decimal("5000")


class Strategy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trial_budget: Money = Decimal("15000")
    batch_target: Money = Decimal("5000")
    batch_min: Money = Decimal("3000")
    batch_gap: int = Field(default=5, ge=1, le=30)
    monthly_recurring: Money = Decimal("3000")
    recurring_daily: Money = Decimal("50")
    monthly_extra: Money = Decimal("0")
    allow_cn_buy: bool = False
    targets: dict[str, tuple[Decimal, Decimal]] = Field(default_factory=lambda: {
        "us_broad_equity": (Decimal("15"), Decimal("30")),
        "overseas_tech_active_qdii": (Decimal("15"), Decimal("30")),
        "cn_bond": (Decimal("20"), Decimal("35")),
        "gold": (Decimal("5"), Decimal("10")),
        "cn_equity": (Decimal("0"), Decimal("15")),
        "hk_equity": (Decimal("0"), Decimal("10")),
    })


class RuleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    discipline: Discipline = Field(default_factory=Discipline)
    strategy: Strategy = Field(default_factory=Strategy)
    drop_5d_pct: Percent = Decimal("5")
    drawdown_20d_pct: Percent = Decimal("8")
    cooling_days: int = Field(default=7, ge=1, le=30)

    @model_validator(mode="after")
    def validate_limits(self) -> RuleSettings:
        d, s = self.discipline, self.strategy
        if not 0 < s.batch_min <= s.batch_target <= s.trial_budget <= d.one_time_budget:
            raise ValueError("大额下限、单批目标、试行上限及总预算必须依次递增")
        if not 0 < s.recurring_daily <= s.monthly_recurring or s.monthly_extra > d.monthly_budget:
            raise ValueError("定投或月度追加超过上限")
        if set(s.targets) != set(Strategy().targets):
            raise ValueError("方向目标须覆盖所有已定义方向")
        caps = {
            "us_broad_equity": d.qdii_pct, "overseas_tech_active_qdii": min(d.tech_qdii_pct, d.qdii_pct),
            "cn_equity": d.cn_equity_pct, "hk_equity": d.hk_theme_pct,
        }
        if any(not 0 <= low <= high <= caps.get(key, 100) for key, (low, high) in s.targets.items()):
            raise ValueError("方向目标区间须在纪律上限内")
        if sum((low for low, _ in s.targets.values()), Decimal("0")) > Decimal("100"):
            raise ValueError("各方向目标下限之和不能超过 100%")
        qdii_min = s.targets["us_broad_equity"][0] + s.targets["overseas_tech_active_qdii"][0]
        if qdii_min > d.qdii_pct:
            raise ValueError("海外宽基与主动科技下限之和不能超过 QDII 上限")
        return self


class RuleChangeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    settings: RuleSettings
    reason: str = Field(min_length=1, max_length=300)
    base_version_id: int | None
    confirm_discipline: bool = False
    confirm_review: bool = False


def cooling_off(
    history: Mapping[str, Sequence[Mapping[str, Any]]],
    weights: Mapping[str, Decimal],
    now: datetime,
    rules: RuleSettings,
) -> dict[str, Any]:
    """Compound weighted official returns by nav_date using observations visible at `now`."""
    today = now.date()
    start_iso = (today - timedelta(days=120)).isoformat()
    today_iso = today.isoformat()
    active_weights = {code: weight for code, weight in weights.items() if weight > 0}
    total = sum(active_weights.values(), Decimal("0"))
    by_date: dict[str, dict[str, tuple[Decimal | None, date | None]]] = {}
    for code in active_weights:
        prev_nav: Decimal | None = None
        for nav in history.get(code, ()):
            nav_date = str(nav["nav_date"])
            if not (start_iso <= nav_date <= today_iso):
                continue
            seen = datetime.fromisoformat(nav["seen_at"]).astimezone(SHANGHAI)
            if seen > now or nav_date > seen.date().isoformat():
                continue
            first_seen_raw = nav.get("first_seen_at")
            first_seen_day = (
                datetime.fromisoformat(first_seen_raw).astimezone(SHANGHAI).date()
                if first_seen_raw else None
            )
            rate = d_val(nav.get("return_pct"))
            cur_nav = d_val(nav.get("nav"))
            if rate is None and cur_nav is not None and prev_nav is not None and prev_nav > 0:
                rate = (cur_nav / prev_nav - 1) * 100
            if cur_nav is not None and cur_nav > 0:
                prev_nav = cur_nav
            by_date.setdefault(nav_date, {})[code] = (rate, first_seen_day)

    levels: list[Decimal] = []
    observed_dates: dict[str, str] = {}
    value = Decimal("1")
    latest_trigger: date | None = None
    latest_reading: dict[str, str] | None = None
    for nav_date in sorted(by_date):
        day_entries = by_date[nav_date]
        incomplete = False
        day_weighted = Decimal("0")
        first_seen_days: list[date] = []
        for code, (rate, first_seen_day) in day_entries.items():
            observed_dates[code] = nav_date
            if first_seen_day is not None:
                first_seen_days.append(first_seen_day)
            if rate is None:
                incomplete = True
            else:
                day_weighted += active_weights[code] * (rate / 100)
        if incomplete or not total or set(active_weights) != set(observed_dates):
            levels.clear()
            value = Decimal("1")
            continue
        value *= 1 + day_weighted / total
        levels.append(value)
        if len(levels) >= 21:
            d5 = (value / levels[-6] - 1) * 100
            d20 = (value / max(levels[-21:]) - 1) * 100
            latest_reading = {"date": nav_date, "d5_pct": str(round(d5, 2)), "d20_pct": str(round(d20, 2))}
            if d5 <= -rules.drop_5d_pct or d20 <= -rules.drawdown_20d_pct:
                trigger_day = date.fromisoformat(nav_date)
                if first_seen_days:
                    trigger_day = max(trigger_day, max(first_seen_days))
                if latest_trigger is None or trigger_day > latest_trigger:
                    latest_trigger = trigger_day
    until = latest_trigger + timedelta(days=rules.cooling_days) if latest_trigger else None
    return {
        "active": bool(until and today <= until),
        "until": until.isoformat() if until else None,
        "first_confirmation_date": (until + timedelta(days=1)).isoformat() if until else None,
        "trigger_date": latest_trigger.isoformat() if latest_trigger else None,
        "latest_reading": latest_reading,
        "coverage_ready": (bool(active_weights)
                           and set(active_weights) == set(observed_dates)
                           and len(levels) >= 21
                           and all(nav_date >= (today - timedelta(days=10)).isoformat()
                                   for nav_date in observed_dates.values())
                           and safe_is_trading_day(CALENDAR_CN_STOCK, today) is not None),
    }
