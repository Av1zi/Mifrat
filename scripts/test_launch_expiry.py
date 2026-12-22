import unittest
from datetime import date, datetime, timedelta, timezone

from scripts.launch_expiry import expiry_utc, snapshot_status

UTC = timezone.utc


class LaunchExpiryTests(unittest.TestCase):
    def test_expiry_is_fourteen_days_later_at_night_start(self):
        night = date(2026, 12, 13)
        self.assertEqual(expiry_utc(night), datetime(2026, 12, 27, 21, tzinfo=UTC))
        self.assertEqual(expiry_utc(night).utcoffset(), timedelta(0))

    def test_status_changes_from_stale_to_expired_at_expiry(self):
        night = date(2026, 12, 13)
        before = datetime(2026, 12, 27, 20, 59, 59, 999999, tzinfo=UTC)
        exact = datetime(2026, 12, 27, 21, tzinfo=UTC)
        self.assertEqual(snapshot_status(night, before), "stale")
        self.assertEqual(snapshot_status(night, exact), "expired")

    def test_offset_aware_now_is_normalized_to_utc(self):
        night = date(2026, 12, 13)
        plus_two = timezone(timedelta(hours=2))
        before = datetime(2026, 12, 27, 22, 59, 59, 999999, tzinfo=plus_two)
        exact = datetime(2026, 12, 27, 23, tzinfo=plus_two)
        self.assertEqual(snapshot_status(night, before), "stale")
        self.assertEqual(snapshot_status(night, exact), "expired")

    def test_same_night_is_current(self):
        night = date(2026, 12, 13)
        now = datetime(2026, 12, 13, 20, 59, tzinfo=UTC)
        self.assertEqual(snapshot_status(night, now), "current")

    def test_future_snapshot_raises_value_error(self):
        with self.assertRaises(ValueError):
            snapshot_status(date(2026, 12, 14), datetime(2026, 12, 13, 12, tzinfo=UTC))

    def test_none_snapshot_is_missing(self):
        now = datetime(2026, 12, 27, 21, tzinfo=UTC)
        self.assertEqual(snapshot_status(None, now), "missing")

    def test_year_rollover(self):
        self.assertEqual(
            expiry_utc(date(2026, 12, 31)),
            datetime(2027, 1, 14, 21, tzinfo=UTC),
        )

    def test_leap_day(self):
        self.assertEqual(
            expiry_utc(date(2028, 2, 29)),
            datetime(2028, 3, 14, 21, tzinfo=UTC),
        )


if __name__ == "__main__":
    unittest.main()
