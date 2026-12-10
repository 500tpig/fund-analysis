"""个人凭证日记的写入边界。所有交易事实均由录入人核对。"""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..simulation.decimals import parse_decimal


def calendar_day(value: str) -> str:
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期应为 YYYY-MM-DD")
    return value


class OperationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    confirmed: bool
    code: str = Field(pattern=r"^[0-9]{6}$")
    name: str = Field(min_length=1)
    side: Literal["buy", "sell"]
    applied_on: str | None = None
    nav_date: str | None = None
    nav_date_evidence: str | None = None
    confirmed_on: str | None = None
    received_on: str | None = None
    paid_amount: str | None = None
    received_amount: str | None = None
    shares: str | None = None
    reason: str | None = None
    tags: list[str] = Field(default_factory=list)
    requested_amount: str | None = None
    redemption_gross: str | None = None
    fee: str | None = None
    confirmed_nav: str | None = None
    voucher_ref: str | None = Field(default=None, max_length=200)
    decision_id: str | None = Field(default=None, pattern=r"^decision_[0-9a-f]{16}$")
    decision_action: Literal["primary", "companion"] | None = None
    execution: Literal["as_suggested", "partial", "different"] | None = None
    budget_source: Literal["one_time", "monthly", "recurring"] | None = None
    cash_event_id: str | None = Field(default=None, min_length=1, max_length=64)
    cash_in_starting_balance: bool | None = None
    channel_pending_included: bool = False
    channel_usage_included: bool | None = None
    recurring_plan_id: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("applied_on", "nav_date", "confirmed_on", "received_on")
    @classmethod
    def validate_date(cls, value: str | None) -> str | None:
        return calendar_day(value) if value is not None else None

    @model_validator(mode="after")
    def validate_receipt(self):
        if not self.confirmed:
            raise ValueError("请先核对渠道已确认交易")
        self.nav_date_evidence = self.nav_date_evidence or None
        if bool(self.nav_date) != bool(self.nav_date_evidence):
            raise ValueError("净值归属日与凭证摘录须同时填写")
        if self.side == "buy":
            if self.paid_amount is None or self.received_amount is not None or self.received_on:
                raise ValueError("买入须填含费实付额，到账信息仅用于卖出")
        elif self.paid_amount is not None:
            raise ValueError("卖出仅填写实际净到账额")
        self.voucher_ref = self.voucher_ref or None
        dates = [day for day in (self.applied_on, self.nav_date, self.confirmed_on, self.received_on) if day]
        if dates != sorted(dates):
            raise ValueError("申请、净值归属、确认和到账日期顺序不符")
        if self.voucher_ref and not self.execution:
            raise ValueError("有凭证号的成交须填写执行情况")
        for field in ("paid_amount", "received_amount", "shares", "requested_amount",
                      "redemption_gross", "fee", "confirmed_nav"):
            value = getattr(self, field)
            if value is not None:
                precise = field in {"shares", "confirmed_nav"}
                number = parse_decimal(value, field, max_places=4 if precise else 2,
                                       allow_zero=field in {"received_amount", "fee"})
                setattr(self, field, format(number, "f" if precise else ".2f"))
        if (self.side == "buy" and self.redemption_gross) or (self.side == "sell" and (
            self.requested_amount or self.budget_source or self.recurring_plan_id
            or self.channel_pending_included or self.channel_usage_included is not None
        )):
            raise ValueError("买入和赎回凭证字段须与操作方向一致")
        if self.redemption_gross and self.received_amount is not None:
            if Decimal(self.received_amount) > Decimal(self.redemption_gross):
                raise ValueError("实际净到账额不能高于赎回毛额")
        if self.fee is not None:
            gross = self.paid_amount if self.side == "buy" else self.redemption_gross
            if gross and Decimal(self.fee) > Decimal(gross):
                raise ValueError("费用不能高于实付额或赎回毛额")
            if self.side == "buy" and self.shares and self.paid_amount and Decimal(self.fee) >= Decimal(self.paid_amount):
                raise ValueError("存在确认份额时，买入费用须低于实付额")
            if self.redemption_gross and self.received_amount is not None and (
                Decimal(self.redemption_gross) - Decimal(self.fee) != Decimal(self.received_amount)
            ):
                raise ValueError("赎回毛额减去费用须与实际净到账额一致")
        if bool(self.decision_id) != bool(self.decision_action) or (self.decision_id and not self.execution):
            raise ValueError("关联建议须选定建议动作和执行情况")
        if self.execution in {"as_suggested", "partial"} and not self.decision_id:
            raise ValueError("按建议执行须关联建议")
        if self.execution in {"partial", "different"} and not self.reason:
            raise ValueError("请填写执行差异的理由")
        if self.channel_pending_included and not self.cash_event_id:
            raise ValueError("已有渠道在途占额须关联原现金事件")
        if self.recurring_plan_id and self.budget_source != "recurring":
            raise ValueError("关联定投计划须选择正常定投预算")
        self.tags = list(dict.fromkeys(tag for tag in self.tags if tag))
        return self


class OperationUpdate(OperationInput):
    expected_updated_at: str = Field(min_length=1)

