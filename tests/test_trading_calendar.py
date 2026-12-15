"""Tests for trading_calendar module."""

import unittest
from datetime import date, time
from unittest import mock

from fund_analysis.trading_calendar import (
    CALENDAR_CN_INTERBANK,
    CALENDAR_CN_STOCK,
    CALENDAR_HK_STOCK,
    CALENDAR_US_STOCK,
    CLOSE_STATUS_CLOSED_DAY,
    CLOSE_STATUS_EARLY_CLOSE,
    CLOSE_STATUS_REGULAR,
    CLOSE_STATUS_UNVERIFIED,
    UNVERIFIED_EARLY_CLOSES,
    get_latest_trading_day,
    get_market_close_time,
    get_next_trading_day,
    get_previous_trading_day,
    is_trading_day,
)


class TestTradingCalendar(unittest.TestCase):
    def test_weekends_are_non_trading(self) -> None:
        # 2026-09-05 is Saturday, 2026-09-06 is Sunday
        self.assertFalse(is_trading_day(CALENDAR_CN_STOCK, date(2026, 9, 5)))
        self.assertFalse(is_trading_day(CALENDAR_CN_STOCK, date(2026, 9, 6)))
        self.assertFalse(is_trading_day(CALENDAR_US_STOCK, date(2026, 9, 5)))
        self.assertFalse(is_trading_day(CALENDAR_HK_STOCK, date(2026, 9, 6)))

    def test_regular_weekdays_are_trading(self) -> None:
        # 2026-09-02 is Wednesday
        self.assertTrue(is_trading_day(CALENDAR_CN_STOCK, date(2026, 9, 2)))
        self.assertTrue(is_trading_day(CALENDAR_US_STOCK, date(2026, 9, 2)))
        self.assertTrue(is_trading_day(CALENDAR_HK_STOCK, date(2026, 9, 2)))

    def test_known_holidays(self) -> None:
        # 2026-01-01 New Year (CN/US/HK)
        self.assertFalse(is_trading_day(CALENDAR_CN_STOCK, date(2026, 1, 1)))
        self.assertFalse(is_trading_day(CALENDAR_US_STOCK, date(2026, 1, 1)))
        self.assertFalse(is_trading_day(CALENDAR_HK_STOCK, date(2026, 1, 1)))

        # 2026-10-01 National Day (CN holiday, but US is normal trading)
        self.assertFalse(is_trading_day(CALENDAR_CN_STOCK, date(2026, 10, 1)))
        self.assertTrue(is_trading_day(CALENDAR_US_STOCK, date(2026, 10, 1)))

    def test_get_previous_and_next_trading_day(self) -> None:
        # Monday 2026-09-07 previous trading day is Friday 2026-09-04
        prev_day = get_previous_trading_day(CALENDAR_CN_STOCK, date(2026, 9, 7))
        self.assertEqual(prev_day, date(2026, 9, 4))

        # Friday 2026-09-04 next trading day is Monday 2026-09-07
        next_day = get_next_trading_day(CALENDAR_CN_STOCK, date(2026, 9, 4))
        self.assertEqual(next_day, date(2026, 9, 7))

    def test_get_latest_trading_day(self) -> None:
        # On Sunday 2026-09-06, latest trading day is Friday 2026-09-04
        latest = get_latest_trading_day(CALENDAR_CN_STOCK, date(2026, 9, 6))
        self.assertEqual(latest, date(2026, 9, 4))

        # On Wednesday 2026-09-02, latest trading day with include_today=True is 2026-09-02
        latest_include = get_latest_trading_day(CALENDAR_CN_STOCK, date(2026, 9, 2), include_today=True)
        self.assertEqual(latest_include, date(2026, 9, 2))

        # With include_today=False, it is 2026-09-01
        latest_exclude = get_latest_trading_day(CALENDAR_CN_STOCK, date(2026, 9, 2), include_today=False)
        self.assertEqual(latest_exclude, date(2026, 9, 1))

    def test_rejects_unknown_calendar_and_uncovered_year(self) -> None:
        with self.assertRaisesRegex(ValueError, "unsupported trading calendar"):
            is_trading_day("UNKNOWN", date(2026, 9, 2))
        with self.assertRaisesRegex(ValueError, "unsupported trading calendar"):
            get_market_close_time("UNKNOWN", date(2026, 9, 2))
        for calendar, last in ((CALENDAR_CN_STOCK, 2026), (CALENDAR_CN_INTERBANK, 2026),
                               (CALENDAR_HK_STOCK, 2027), (CALENDAR_US_STOCK, 2027)):
            with self.subTest(calendar=calendar):
                self.assertTrue(is_trading_day(calendar, date(last, 12, 31)))
                with self.assertRaisesRegex(ValueError, f"year is not covered: {last + 1}"):
                    get_next_trading_day(calendar, date(last, 12, 31))
                with self.assertRaisesRegex(ValueError, f"year is not covered: {last + 1}"):
                    get_market_close_time(calendar, date(last + 1, 1, 4))

    def test_2027_market_specific_closures(self):
        for market in (CALENDAR_US_STOCK, CALENDAR_HK_STOCK):
            self.assertEqual(get_next_trading_day(market, "2026-12-31"), date(2027, 1, 4))
            self.assertEqual(get_previous_trading_day(market, "2027-01-04"), date(2026, 12, 31))
        self.assertEqual(get_next_trading_day(CALENDAR_HK_STOCK, "2027-02-05"), date(2027, 2, 10))
        self.assertFalse(is_trading_day(CALENDAR_US_STOCK, "2027-06-18"))
        self.assertFalse(is_trading_day(CALENDAR_US_STOCK, "2027-07-05"))
        self.assertFalse(is_trading_day(CALENDAR_US_STOCK, "2027-12-24"))
        self.assertTrue(is_trading_day(CALENDAR_US_STOCK, "2027-12-31"))
        self.assertFalse(is_trading_day(CALENDAR_HK_STOCK, "2027-12-27"))

    def test_verified_half_day_and_early_close_remain_trading_days(self) -> None:
        # HKEX verified half-day sessions (CT/063/24, CT/075/25)
        for hk_date in (
            date(2025, 1, 28),
            date(2025, 12, 24),
            date(2025, 12, 31),
            date(2026, 2, 16),
            date(2026, 12, 24),
            date(2026, 12, 31),
            date(2027, 2, 5),
            date(2027, 12, 24),
            date(2027, 12, 31),
        ):
            with self.subTest(calendar=CALENDAR_HK_STOCK, date=hk_date):
                self.assertTrue(is_trading_day(CALENDAR_HK_STOCK, hk_date))
                info = get_market_close_time(CALENDAR_HK_STOCK, hk_date)
                self.assertTrue(info.is_trading_day)
                self.assertTrue(info.is_early_close)
                self.assertEqual(info.status, CLOSE_STATUS_EARLY_CLOSE)
                self.assertEqual(info.close_time, time(12, 0))
                self.assertEqual(info.regular_close_time, time(16, 0))

        # NYSE verified early-close sessions (2024-11-08 notice, 1:00 p.m. ET)
        for us_date in (
            date(2025, 7, 3),
            date(2025, 11, 28),
            date(2025, 12, 24),
            date(2026, 11, 27),
            date(2026, 12, 24),
            date(2027, 11, 26),
        ):
            with self.subTest(calendar=CALENDAR_US_STOCK, date=us_date):
                self.assertTrue(is_trading_day(CALENDAR_US_STOCK, us_date))
                info = get_market_close_time(CALENDAR_US_STOCK, us_date)
                self.assertTrue(info.is_trading_day)
                self.assertTrue(info.is_early_close)
                self.assertEqual(info.status, CLOSE_STATUS_EARLY_CLOSE)
                self.assertEqual(info.close_time, time(13, 0))
                self.assertEqual(info.regular_close_time, time(16, 0))

    def test_regular_closed_and_unverified_close_times(self) -> None:
        # Regular trading day controls
        cn_regular = get_market_close_time(CALENDAR_CN_STOCK, date(2026, 12, 23))
        hk_regular = get_market_close_time(CALENDAR_HK_STOCK, date(2026, 12, 23))
        us_regular = get_market_close_time(CALENDAR_US_STOCK, date(2026, 12, 23))
        self.assertEqual((cn_regular.status, cn_regular.close_time), (CLOSE_STATUS_REGULAR, time(15, 0)))
        self.assertEqual((hk_regular.status, hk_regular.close_time), (CLOSE_STATUS_REGULAR, time(16, 0)))
        self.assertEqual((us_regular.status, us_regular.close_time), (CLOSE_STATUS_REGULAR, time(16, 0)))
        self.assertFalse(hk_regular.is_early_close)

        # Holiday / weekend returns closed_day and None close_time
        hk_holiday = get_market_close_time(CALENDAR_HK_STOCK, date(2026, 12, 25))
        self.assertFalse(hk_holiday.is_trading_day)
        self.assertEqual(hk_holiday.status, CLOSE_STATUS_CLOSED_DAY)
        self.assertIsNone(hk_holiday.close_time)

        # Unverified potential half-day reports close_time_unverified with candidate close time
        with mock.patch.dict(
            UNVERIFIED_EARLY_CLOSES[CALENDAR_HK_STOCK],
            {"2026-12-23": time(12, 0)},
        ):
            unverified = get_market_close_time(CALENDAR_HK_STOCK, date(2026, 12, 23))
            self.assertTrue(unverified.is_trading_day)
            self.assertTrue(unverified.is_unverified)
            self.assertFalse(unverified.is_early_close)
            self.assertEqual(unverified.status, CLOSE_STATUS_UNVERIFIED)
            self.assertEqual(unverified.close_time, time(12, 0))
            self.assertEqual(unverified.regular_close_time, time(16, 0))

    def test_cn_interbank_makeup_workdays_and_close_time(self) -> None:
        # 2026-10-10 (Saturday) is a verified CFETS makeup trading day, while A-share is closed
        self.assertFalse(is_trading_day(CALENDAR_CN_STOCK, date(2026, 10, 10)))
        self.assertTrue(is_trading_day(CALENDAR_CN_INTERBANK, date(2026, 10, 10)))
        self.assertEqual(
            get_previous_trading_day(CALENDAR_CN_INTERBANK, date(2026, 10, 12)),
            date(2026, 10, 10),
        )
        # Ordinary weekend and statutory holidays remain closed
        self.assertFalse(is_trading_day(CALENDAR_CN_INTERBANK, date(2026, 10, 11)))
        self.assertFalse(is_trading_day(CALENDAR_CN_INTERBANK, date(2026, 10, 1)))
        self.assertTrue(is_trading_day(CALENDAR_CN_INTERBANK, date(2026, 9, 20)))
        self.assertTrue(is_trading_day(CALENDAR_CN_INTERBANK, date(2025, 10, 11)))
        info = get_market_close_time(CALENDAR_CN_INTERBANK, date(2026, 10, 10))
        self.assertEqual((info.is_trading_day, info.status, info.close_time), (True, CLOSE_STATUS_REGULAR, time(17, 0)))
        with self.assertRaises(ValueError):
            is_trading_day(CALENDAR_CN_INTERBANK, date(2027, 1, 4))


if __name__ == "__main__":
    unittest.main()
