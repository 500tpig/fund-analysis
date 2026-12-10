"""Strict Pydantic schemas for private funding profile, cash events, and channel inputs."""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..simulation.decimals import parse_decimal


def _iso_day(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if len(text) != 10 or date.fromisoformat(text).isoformat() != text:
        raise ValueError("日期格式必须为 YYYY-MM-DD")
    return text


def _money_text(value: str | int | float | Decimal | None, field: str, *, allow_zero: bool = True) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须为有效金额")
    parsed = parse_decimal(str(value).strip(), field, max_places=2, allow_zero=allow_zero)
    return format(parsed, ".2f")


def _rate_text(value: str | int | float | Decimal | None, field: str) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须为有效比例")
    parsed = parse_decimal(str(value).strip(), field, max_places=6, allow_zero=True)
    if parsed > Decimal("1"):
        raise ValueError(f"{field} 应为小数比例（例如 0.005 表示 0.50%）")
    return format(parsed.normalize(), "f") if parsed != 0 else "0"


def _shares_text(value: str | int | float | Decimal | None, field: str) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须为有效份额")
    parsed = parse_decimal(str(value).strip(), field, max_places=4, allow_zero=True)
    return format(parsed, ".4f")


class CashEventInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    direction: Literal["inflow", "outflow"]
    category: Literal[
        "salary",
        "living_expense",
        "pending_redemption",
        "pending_purchase",
        "other",
    ] = "other"
    amount: str
    event_date: str | None = None
    recurrence: Literal["once", "monthly"] = "once"
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    end_date: str | None = None
    status: Literal["planned", "pending_arrival", "pending_confirmation", "confirmed"] = "planned"
    included_in_starting_cash: bool = False
    included_occurrence_date: str | None = None
    fund_code: str | None = Field(default=None, pattern=r"^[0-9]{6}$")
    voucher_ref: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=300)

    @field_validator("amount", mode="before")
    @classmethod
    def validate_amount(cls, value: object) -> str:
        result = _money_text(value, "amount", allow_zero=False)  # type: ignore[arg-type]
        if result is None:
            raise ValueError("金额不能为空")
        return result

    @field_validator("event_date", "end_date", "included_occurrence_date", mode="before")
    @classmethod
    def validate_event_dates(cls, value: object) -> str | None:
        return _iso_day(None if value is None else str(value))

    @field_validator("day_of_month", mode="before")
    @classmethod
    def validate_day_of_month(cls, value: object) -> int | None:
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            raise ValueError("每月发生日必须为 1 到 31 的整数")
        return int(value)  # type: ignore[arg-type]

    @field_validator("fund_code", "voucher_ref", "note", mode="before")
    @classmethod
    def blank_to_none(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @model_validator(mode="after")
    def validate_recurrence(self):
        if self.recurrence == "monthly":
            if self.event_date is None:
                raise ValueError("按月重复事件必须填写规则生效日（event_date）")
            if self.day_of_month is None:
                raise ValueError("按月重复事件必须填写每月发生日（1–31）")
            if self.end_date is not None and self.event_date > self.end_date:
                raise ValueError("按月重复事件的生效日不能晚于结束日期")
            if self.included_in_starting_cash:
                if self.included_occurrence_date is None:
                    raise ValueError("按月重复事件勾选已计入起点时，必须填写已计入起点的具体发生日期")
                occ = date.fromisoformat(self.included_occurrence_date)
                eff = date.fromisoformat(self.event_date)
                last_dom = calendar.monthrange(occ.year, occ.month)[1]
                expected_day = min(self.day_of_month, last_dom)
                if occ.day != expected_day:
                    raise ValueError(
                        f"已计入起点的发生日期（{self.included_occurrence_date}）与每月 {self.day_of_month} 日规则不匹配"
                    )
                if occ < eff:
                    raise ValueError("已计入起点的发生日期不能早于规则生效日")
                if self.end_date is not None and occ > date.fromisoformat(self.end_date):
                    raise ValueError("已计入起点的发生日期不能晚于规则结束日期")
        return self


class RecurringPlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=64)
    fund_code: str = Field(pattern=r"^[0-9]{6}$")
    fund_name: str = Field(min_length=1, max_length=120)
    amount: str
    frequency: Literal[
        "daily_trading",
        "daily_calendar",
        "weekly",
        "biweekly",
        "monthly",
        "period_remaining",
    ] = "daily_trading"
    calendar: Literal["CN_STOCK", "US_STOCK", "HK_STOCK"] = "CN_STOCK"
    weekday: int | None = Field(default=None, ge=1, le=5)
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    start_date: str | None = None
    end_date: str | None = None
    status: Literal["active", "paused", "pending_confirmation"] = "active"
    today_occupied_amount: str = "0.00"
    today_included_in_starting_cash: bool = True
    suggested_action: Literal["keep", "pause", "switch_target"] = "keep"
    suggested_amount: str | None = None
    note: str | None = Field(default=None, max_length=300)

    @field_validator("amount", mode="before")
    @classmethod
    def validate_amount(cls, value: object) -> str:
        result = _money_text(value, "amount", allow_zero=False)  # type: ignore[arg-type]
        if result is None:
            raise ValueError("定投金额不能为空")
        return result

    @field_validator("today_occupied_amount", mode="before")
    @classmethod
    def validate_occupied(cls, value: object) -> str:
        return _money_text(value if value not in (None, "") else "0", "today_occupied_amount", allow_zero=True) or "0.00"  # type: ignore[arg-type]

    @field_validator("suggested_amount", mode="before")
    @classmethod
    def validate_suggested_amount(cls, value: object) -> str | None:
        return _money_text(value, "suggested_amount", allow_zero=True)  # type: ignore[arg-type]

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def validate_dates(cls, value: object) -> str | None:
        return _iso_day(None if value is None else str(value))

    @field_validator("note", mode="before")
    @classmethod
    def blank_note_to_none(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @model_validator(mode="after")
    def validate_range(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("定投开始日期不能晚于结束日期")
        return self


class ChannelConditionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    fund_code: str = Field(pattern=r"^[0-9]{6}$")
    share_class: str | None = Field(default=None, max_length=32)
    channel_name: str = Field(default="支付宝", min_length=1, max_length=64)
    open_for_subscription: bool = True
    daily_limit: str | None = None
    today_used_amount: str = "0.00"
    today_used_included_in_starting_cash: bool = True
    limit_verified_unlimited: bool = False
    min_purchase_amount: str | None = None
    purchase_fee_rate: str | None = None
    redemption_fee_rate: str | None = None
    sellable_shares: str | None = None
    zero_fee_sellable_shares: str | None = None
    shares_fee_age_status: Literal["unknown", "verified_zero_fee", "holding_under_7d", "fee_tier_nonzero"] = "unknown"
    earliest_zero_fee_date: str | None = None
    in_transit_buy_amount: str = "0.00"
    last_batch_status: Literal["none", "in_transit", "confirmed"] = "none"
    last_batch_confirmed_date: str | None = None
    confirmed_batch_count: int = Field(default=0, ge=0)
    estimated_unit_nav: str | None = None
    redemption_settlement_note: str | None = Field(default=None, max_length=200)
    closed_dates: list[str] = Field(default_factory=list)
    verified_at: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=300)

    @field_validator("daily_limit", "min_purchase_amount", mode="before")
    @classmethod
    def validate_positive_money(cls, value: object, info) -> str | None:
        return _money_text(value, info.field_name, allow_zero=False)  # type: ignore[arg-type]

    @field_validator("today_used_amount", "in_transit_buy_amount", mode="before")
    @classmethod
    def validate_today_used(cls, value: object, info) -> str:
        return _money_text(value if value not in (None, "") else "0", info.field_name, allow_zero=True) or "0.00"  # type: ignore[arg-type]

    @field_validator("purchase_fee_rate", "redemption_fee_rate", mode="before")
    @classmethod
    def validate_rates(cls, value: object, info) -> str | None:
        return _rate_text(value, info.field_name)  # type: ignore[arg-type]

    @field_validator("sellable_shares", "estimated_unit_nav", "zero_fee_sellable_shares", mode="before")
    @classmethod
    def validate_shares(cls, value: object, info) -> str | None:
        return _shares_text(value, info.field_name)  # type: ignore[arg-type]

    @field_validator("earliest_zero_fee_date", "last_batch_confirmed_date", mode="before")
    @classmethod
    def validate_decision_dates(cls, value: object) -> str | None:
        return _iso_day(None if value is None else str(value))

    @field_validator("confirmed_batch_count", mode="before")
    @classmethod
    def validate_confirmed_batch_count(cls, value: object) -> int:
        if value is None or value == "":
            return 0
        if isinstance(value, bool):
            raise ValueError("已确认大额批数必须为非负整数")
        return int(value)  # type: ignore[arg-type]

    @model_validator(mode="after")
    def validate_decision_conditions(self):
        if self.limit_verified_unlimited and self.daily_limit is not None:
            raise ValueError("日限额和已核对不限购只能填写一项")
        if (self.sellable_shares is not None and self.zero_fee_sellable_shares is not None
                and Decimal(self.zero_fee_sellable_shares) > Decimal(self.sellable_shares)):
            raise ValueError("零费可卖份额不能超过总可卖份额")
        if self.confirmed_batch_count and not self.last_batch_confirmed_date:
            raise ValueError("已确认大额批数大于零时须填写最近确认日")
        return self

    @field_validator("closed_dates", mode="before")
    @classmethod
    def validate_closed_dates(cls, value: object) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("closed_dates 必须是日期列表")
        cleaned: list[str] = []
        for item in value:
            day = _iso_day(str(item))
            if day:
                cleaned.append(day)
        return sorted(set(cleaned))

    @field_validator("share_class", "redemption_settlement_note", "verified_at", "note", mode="before")
    @classmethod
    def blank_to_none(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None


class ActionIntentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=64)
    side: Literal["buy", "sell"]
    fund_code: str = Field(pattern=r"^[0-9]{6}$")
    fund_name: str | None = Field(default=None, max_length=120)
    planned_amount: str | None = None
    target_fraction: str | None = None
    subsequent_batch_dates: list[str] = Field(default_factory=list)
    subsequent_batch_amount: str | None = None
    budget_source: Literal["one_time", "monthly", "recurring_switch"] = "one_time"
    require_zero_redemption_fee: bool = True
    trigger_condition: str | None = Field(default=None, max_length=300)
    review_date: str | None = None

    @field_validator("planned_amount", "subsequent_batch_amount", mode="before")
    @classmethod
    def validate_money(cls, value: object, info) -> str | None:
        return _money_text(value, info.field_name, allow_zero=False)  # type: ignore[arg-type]

    @field_validator("target_fraction", mode="before")
    @classmethod
    def validate_fraction(cls, value: object) -> str | None:
        return _rate_text(value, "target_fraction")  # type: ignore[arg-type]

    @field_validator("review_date", mode="before")
    @classmethod
    def validate_review_date(cls, value: object) -> str | None:
        return _iso_day(None if value is None else str(value))

    @field_validator("subsequent_batch_dates", mode="before")
    @classmethod
    def validate_batch_dates(cls, value: object) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("subsequent_batch_dates 必须是日期列表")
        return sorted({day for item in value if (day := _iso_day(str(item))) is not None})

    @field_validator("fund_name", "trigger_condition", mode="before")
    @classmethod
    def blank_to_none(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @model_validator(mode="after")
    def validate_side(self):
        if self.side == "buy" and self.planned_amount is None:
            raise ValueError("买入意图必须提供计划首笔金额")
        if self.side == "sell" and self.planned_amount is None and self.target_fraction is None:
            raise ValueError("卖出意图需提供拟减仓金额或目标比例")
        return self


class FundingProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    starting_cash: str | None = None
    cash_verified_at: str | None = Field(default=None, max_length=64)
    operations_start_on: str | None = None
    cash_floor: str | None = None
    one_time_budget: str | None = None
    used_one_time_budget: str = "0.00"
    monthly_extra_budget: str | None = None
    used_monthly_budget: str = "0.00"
    horizon_end_date: str | None = None
    salary_delay_days: int = Field(default=2, ge=1, le=15)
    redemption_delay_days: int = Field(default=2, ge=1, le=15)
    investment_horizon: str | None = Field(default=None, max_length=200)
    risk_preference: str | None = Field(default=None, max_length=300)
    cash_events: list[CashEventInput] = Field(default_factory=list)
    recurring_plans: list[RecurringPlanInput] = Field(default_factory=list)
    channel_conditions: list[ChannelConditionInput] = Field(default_factory=list)
    action_intents: list[ActionIntentInput] = Field(default_factory=list)
    expected_updated_at: str | None = Field(default=None, max_length=64)

    @field_validator(
        "starting_cash",
        "cash_floor",
        "one_time_budget",
        "monthly_extra_budget",
        mode="before",
    )
    @classmethod
    def validate_optional_money(cls, value: object, info) -> str | None:
        return _money_text(value, info.field_name, allow_zero=True)  # type: ignore[arg-type]

    @field_validator("used_one_time_budget", "used_monthly_budget", mode="before")
    @classmethod
    def validate_used_budget(cls, value: object, info) -> str:
        return _money_text(value if value not in (None, "") else "0", info.field_name, allow_zero=True) or "0.00"  # type: ignore[arg-type]

    @field_validator("horizon_end_date", "operations_start_on", mode="before")
    @classmethod
    def validate_horizon_end(cls, value: object) -> str | None:
        return _iso_day(None if value is None else str(value))

    @field_validator(
        "cash_verified_at",
        "investment_horizon",
        "risk_preference",
        "expected_updated_at",
        mode="before",
    )
    @classmethod
    def blank_to_none(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @model_validator(mode="after")
    def validate_uniqueness(self):
        event_ids = [item.id for item in self.cash_events]
        if len(set(event_ids)) != len(event_ids):
            raise ValueError("现金事件 ID 不能重复")
        plan_ids = [item.id for item in self.recurring_plans]
        if len(set(plan_ids)) != len(plan_ids):
            raise ValueError("定投计划 ID 不能重复")
        channel_codes = [item.fund_code for item in self.channel_conditions]
        if len(set(channel_codes)) != len(channel_codes):
            raise ValueError("同一基金的渠道核对条件不能重复")
        intent_ids = [item.id for item in self.action_intents]
        if len(set(intent_ids)) != len(intent_ids):
            raise ValueError("行动意图 ID 不能重复")
        return self


class GenerateReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    note: str | None = Field(default=None, max_length=200)

    @field_validator("note", mode="before")
    @classmethod
    def blank_to_none(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None


def empty_profile_payload() -> dict:
    return {
        "exists": False,
        "starting_cash": None,
        "cash_verified_at": None,
        "operations_start_on": None,
        "cash_floor": None,
        "one_time_budget": None,
        "used_one_time_budget": "0.00",
        "monthly_extra_budget": None,
        "used_monthly_budget": "0.00",
        "horizon_end_date": None,
        "salary_delay_days": 2,
        "redemption_delay_days": 2,
        "investment_horizon": None,
        "risk_preference": None,
        "cash_events": [],
        "recurring_plans": [],
        "channel_conditions": [],
        "action_intents": [],
        "updated_at": None,
    }
