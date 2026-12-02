"""个人凭证日记的写入边界。所有交易事实均由录入人核对。"""

from datetime import date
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
        for field in ("paid_amount", "received_amount", "shares"):
            value = getattr(self, field)
            if value is not None:
                number = parse_decimal(value, field, max_places=4 if field == "shares" else 2,
                                       allow_zero=field == "received_amount")
                setattr(self, field, format(number, "f" if field == "shares" else ".2f"))
        self.tags = list(dict.fromkeys(tag for tag in self.tags if tag))
        return self


class OperationUpdate(OperationInput):
    expected_updated_at: str = Field(min_length=1)

