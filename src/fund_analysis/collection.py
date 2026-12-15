"""服务端采集窗口；时间槽复用数据源运行记录，不增加调度表。"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .market_quotes import market_session
from .trading_calendar import (
    CALENDAR_CN_INTERBANK,
    CALENDAR_CN_STOCK,
    CALENDAR_HK_STOCK,
    CALENDAR_US_STOCK,
    CALENDAR_YEARS,
    get_market_close_time,
    is_trading_day,
)


def _in_us_post_close_window(now: datetime) -> bool:
    """美股（含半日市）收盘后 10–20 分钟内补采一次收盘价，避免盘中旧快照延至周末。"""
    ny = now.astimezone(ZoneInfo("America/New_York"))
    if ny.year not in CALENDAR_YEARS[CALENDAR_US_STOCK]:
        return False
    close_info = get_market_close_time(CALENDAR_US_STOCK, ny.date())
    if not close_info.is_trading_day or close_info.close_time is None:
        return False
    close_dt = datetime.combine(ny.date(), close_info.close_time, tzinfo=ny.tzinfo)
    return close_dt + timedelta(minutes=10) <= ny < close_dt + timedelta(minutes=20)


def collection_slot(now: datetime) -> datetime | None:
    """返回当前采集时间槽起点。各市场仅在已确认年份采集，全部未覆盖时报错。"""
    if now.tzinfo is None:
        raise ValueError("collection time must include timezone")
    local = now.astimezone(ZoneInfo("Asia/Shanghai"))
    clock = local.time()
    if not any(local.year in years for years in CALENDAR_YEARS.values()):
        raise ValueError(f"trading calendar year is not covered: {local.year}")

    def open_today(market: str) -> bool:
        return local.year in CALENDAR_YEARS[market] and is_trading_day(market, local.date())

    domestic = open_today(CALENDAR_CN_STOCK)
    interbank = open_today(CALENDAR_CN_INTERBANK)
    interval = None
    if domestic:
        if time(9, 30) <= clock < time(11, 35) or time(13) <= clock < time(15, 35):
            interval = 5
        elif time(19) <= clock:
            interval = 10
        elif time(8) <= clock < time(8, 5) or (
            16 <= local.hour <= 18 and local.minute < 5
        ):
            interval = 5
    # 银行间债市 09:30–17:00 连续更新（含周末调休与午间、16:30 尾盘），17:15 补采收盘曲线。
    if interval is None and interbank and time(9, 30) <= clock < time(17, 20):
        interval = 15
    # 前一个国内交易日的跨午夜披露补刷，包括周六与长假第一天。
    previous = local.date() - timedelta(days=1)
    if (time(0, 10) <= clock < time(0, 15) and previous.year in CALENDAR_YEARS[CALENDAR_CN_STOCK]
            and is_trading_day(CALENDAR_CN_STOCK, previous)):
        interval = 5
    if interval is None and _in_us_post_close_window(now):
        interval = 10
    if interval is None and (
        market_session("NDX", now)[0] == "trading"
        or (
            open_today(CALENDAR_HK_STOCK)
            and (time(9, 30) <= clock < time(12, 5) or time(13) <= clock < time(16, 5))
        )
    ):
        interval = 30
    if interval is None:
        return None
    return local.replace(minute=local.minute // interval * interval, second=0, microsecond=0)
