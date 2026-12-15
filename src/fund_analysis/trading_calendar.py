"""Trading calendar utilities for Chinese A-share, HK, and US stock markets.

Pure-function trading calendar calculations without external network dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final, Mapping

# Market calendar identifiers
CALENDAR_CN_STOCK: Final[str] = "CN_STOCK"
CALENDAR_CN_INTERBANK: Final[str] = "CN_INTERBANK"
CALENDAR_HK_STOCK: Final[str] = "HK_STOCK"
CALENDAR_US_STOCK: Final[str] = "US_STOCK"
# 交易所和银行间市场分别公告，不能因一个市场已确认而放开其他市场。
CALENDAR_YEARS: Final[Mapping[str, frozenset[int]]] = {
    CALENDAR_CN_STOCK: frozenset({2025, 2026}),
    CALENDAR_CN_INTERBANK: frozenset({2025, 2026}),
    CALENDAR_HK_STOCK: frozenset({2025, 2026, 2027}),
    CALENDAR_US_STOCK: frozenset({2025, 2026, 2027}),
}

# Market close-time verification statuses
CLOSE_STATUS_CLOSED_DAY: Final[str] = "closed_day"
CLOSE_STATUS_REGULAR: Final[str] = "regular"
CLOSE_STATUS_EARLY_CLOSE: Final[str] = "early_close"
CLOSE_STATUS_UNVERIFIED: Final[str] = "close_time_unverified"

# Regular local closing times (continuous trading end, matching market_quotes.py)
REGULAR_CLOSE_TIMES: Final[Mapping[str, time]] = {
    CALENDAR_CN_STOCK: time(15, 0),
    CALENDAR_CN_INTERBANK: time(17, 0),
    CALENDAR_HK_STOCK: time(16, 0),
    CALENDAR_US_STOCK: time(16, 0),
}

# Officially verified early-close / half-day local close times (YYYY-MM-DD -> local time).
# Sources (2025-2027):
# - HK_STOCK: HKEX CT/063/24 (2025), HKEX CT/075/25 (2026), CT/077/26 (2027), HKEX Securities Market Trading Hours
# - US_STOCK: NYSE Group 2025, 2026 and 2027 Holiday and Early Closings Calendar (2024-11-08)
VERIFIED_EARLY_CLOSES: Final[Mapping[str, Mapping[str, time]]] = {
    CALENDAR_CN_STOCK: {},
    CALENDAR_CN_INTERBANK: {},
    CALENDAR_HK_STOCK: {
        # 2025 (HKEX CT/063/24)
        "2025-01-28": time(12, 0),
        "2025-12-24": time(12, 0),
        "2025-12-31": time(12, 0),
        # 2026 (HKEX CT/075/25)
        "2026-02-16": time(12, 0),
        "2026-12-24": time(12, 0),
        "2026-12-31": time(12, 0),
        "2027-02-05": time(12, 0),
        "2027-12-24": time(12, 0),
        "2027-12-31": time(12, 0),
    },
    CALENDAR_US_STOCK: {
        # 2025 (NYSE 2024-11-08 notice, 1:00 p.m. ET)
        "2025-07-03": time(13, 0),
        "2025-11-28": time(13, 0),
        "2025-12-24": time(13, 0),
        # 2026 (NYSE 2024-11-08 notice, 1:00 p.m. ET)
        "2026-11-27": time(13, 0),
        "2026-12-24": time(13, 0),
        "2027-11-26": time(13, 0),
    },
}

# Potential half-day dates lacking official exchange confirmation (candidate local close time).
# All 2025-2027 HK/US half-day dates are officially verified above; keep empty unless unverified.
UNVERIFIED_EARLY_CLOSES: Final[Mapping[str, Mapping[str, time]]] = {
    CALENDAR_CN_STOCK: {},
    CALENDAR_CN_INTERBANK: {},
    CALENDAR_HK_STOCK: {},
    CALENDAR_US_STOCK: {},
}


@dataclass(frozen=True)
class MarketCloseTime:
    """Local close-time schedule for a market calendar on a given date."""

    calendar: str
    trade_date: date
    is_trading_day: bool
    close_time: time | None
    regular_close_time: time | None
    status: str

    @property
    def is_early_close(self) -> bool:
        return self.status == CLOSE_STATUS_EARLY_CLOSE

    @property
    def is_unverified(self) -> bool:
        return self.status == CLOSE_STATUS_UNVERIFIED

# Known holiday closures (YYYY-MM-DD) within each market’s confirmed years
CN_STOCK_HOLIDAYS: Final[frozenset[str]] = frozenset({
    # 2025
    "2025-01-01",
    "2025-01-28", "2025-01-29", "2025-01-30", "2025-01-31",
    "2025-02-03", "2025-02-04",
    "2025-04-04",
    "2025-05-01", "2025-05-02", "2025-05-05",
    "2025-06-02",
    "2025-10-01", "2025-10-02", "2025-10-03", "2025-10-06", "2025-10-07", "2025-10-08",
    # 2026
    "2026-01-01", "2026-01-02",
    "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-23",
    "2026-04-06",
    "2026-05-01", "2026-05-04", "2026-05-05",
    "2026-06-19",
    "2026-09-25",
    "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
})

US_STOCK_HOLIDAYS: Final[frozenset[str]] = frozenset({
    # 2025
    "2025-01-01", "2025-01-20", "2025-02-17", "2025-04-18", "2025-05-26",
    "2025-06-19", "2025-07-04", "2025-09-01", "2025-11-27", "2025-12-25",
    # 2026
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
    "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    # https://www.nyse.com/trade/hours-calendars
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
    "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
})

HK_STOCK_HOLIDAYS: Final[frozenset[str]] = frozenset({
    # 2025
    "2025-01-01", "2025-01-29", "2025-01-30", "2025-01-31",
    "2025-04-04", "2025-04-18", "2025-04-21", "2025-05-01", "2025-05-05",
    "2025-07-01", "2025-10-01", "2025-10-07", "2025-10-29", "2025-12-25", "2025-12-26",
    # 2026
    "2026-01-01", "2026-02-17", "2026-02-18", "2026-02-19",
    "2026-04-03", "2026-04-06", "2026-05-01", "2026-05-25",
    "2026-07-01", "2026-10-01", "2026-10-02", "2026-10-19", "2026-12-25", "2026-12-28",
    # HKEX CT/077/26
    "2027-01-01", "2027-02-08", "2027-02-09", "2027-03-26", "2027-03-29",
    "2027-04-05", "2027-05-13", "2027-06-09", "2027-07-01", "2027-09-16",
    "2027-10-01", "2027-10-08", "2027-12-27",
})


# Officially verified weekend makeup trading days for China interbank bond market (CFETS).
# Sources: CFETS 2025 & 2026 National Interbank Bond Market Holiday Notices (chinamoney.com.cn).
# Weekday holiday closures match CN_STOCK_HOLIDAYS for 2025-2026.
CN_INTERBANK_MAKEUP_WORKDAYS: Final[frozenset[str]] = frozenset({
    # 2025
    "2025-01-26", "2025-02-08", "2025-04-27", "2025-09-28", "2025-10-11",
    # 2026
    "2026-01-04", "2026-02-14", "2026-02-28", "2026-05-09", "2026-09-20", "2026-10-10",
})


def _parse_date(d: date | str) -> date:
    if isinstance(d, date):
        return d
    return datetime.strptime(str(d)[:10], "%Y-%m-%d").date()


def is_trading_day(calendar: str, query_date: date | str) -> bool:
    """Check whether query_date is a trading day on the specified calendar."""
    d = _parse_date(query_date)
    cal = str(calendar or "").upper()
    if cal not in CALENDAR_YEARS:
        raise ValueError(f"unsupported trading calendar: {calendar}")
    if d.year not in CALENDAR_YEARS[cal]:
        raise ValueError(f"trading calendar year is not covered: {d.year}")

    date_str = d.strftime("%Y-%m-%d")
    if cal == CALENDAR_CN_INTERBANK:
        if d.weekday() >= 5:
            return date_str in CN_INTERBANK_MAKEUP_WORKDAYS
        return date_str not in CN_STOCK_HOLIDAYS

    # Equity markets: weekends (Saturday=5, Sunday=6) are always non-trading
    if d.weekday() >= 5:
        return False

    if cal == CALENDAR_CN_STOCK:
        return date_str not in CN_STOCK_HOLIDAYS
    if cal == CALENDAR_US_STOCK:
        return date_str not in US_STOCK_HOLIDAYS
    if cal == CALENDAR_HK_STOCK:
        return date_str not in HK_STOCK_HOLIDAYS

    raise AssertionError(f"unreachable trading calendar: {cal}")


def get_previous_trading_day(calendar: str, query_date: date | str) -> date:
    """Return the nearest trading day strictly before query_date."""
    d = _parse_date(query_date) - timedelta(days=1)
    for _ in range(30):
        if is_trading_day(calendar, d):
            return d
        d -= timedelta(days=1)
    return d


def get_next_trading_day(calendar: str, query_date: date | str) -> date:
    """Return the nearest trading day strictly after query_date."""
    d = _parse_date(query_date) + timedelta(days=1)
    for _ in range(30):
        if is_trading_day(calendar, d):
            return d
        d += timedelta(days=1)
    return d


def get_latest_trading_day(
    calendar: str,
    as_of: date | str,
    include_today: bool = True,
) -> date:
    """Return the latest trading day on or before as_of (if include_today=True)."""
    d = _parse_date(as_of)
    if include_today and is_trading_day(calendar, d):
        return d
    return get_previous_trading_day(calendar, d)


def get_market_close_time(calendar: str, query_date: date | str) -> MarketCloseTime:
    """Return local close time and verification status for calendar on query_date.

    Enforces the same calendar validation and per-market year coverage
    as is_trading_day(). Half-day / early-close sessions remain trading days.
    """
    d = _parse_date(query_date)
    cal = str(calendar or "").upper()
    trading = is_trading_day(cal, d)
    regular_close = REGULAR_CLOSE_TIMES[cal]
    if not trading:
        return MarketCloseTime(
            calendar=cal,
            trade_date=d,
            is_trading_day=False,
            close_time=None,
            regular_close_time=regular_close,
            status=CLOSE_STATUS_CLOSED_DAY,
        )
    date_str = d.strftime("%Y-%m-%d")
    early_close = VERIFIED_EARLY_CLOSES.get(cal, {}).get(date_str)
    if early_close is not None:
        return MarketCloseTime(
            calendar=cal,
            trade_date=d,
            is_trading_day=True,
            close_time=early_close,
            regular_close_time=regular_close,
            status=CLOSE_STATUS_EARLY_CLOSE,
        )
    unverified_close = UNVERIFIED_EARLY_CLOSES.get(cal, {}).get(date_str)
    if unverified_close is not None:
        return MarketCloseTime(
            calendar=cal,
            trade_date=d,
            is_trading_day=True,
            close_time=unverified_close,
            regular_close_time=regular_close,
            status=CLOSE_STATUS_UNVERIFIED,
        )
    return MarketCloseTime(
        calendar=cal,
        trade_date=d,
        is_trading_day=True,
        close_time=regular_close,
        regular_close_time=regular_close,
        status=CLOSE_STATUS_REGULAR,
    )
