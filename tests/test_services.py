from __future__ import annotations

from datetime import date, datetime, timezone as dt_timezone

from django.test import TestCase
from django.utils import timezone

from licenses.models import License
from licenses.services import add_months, compute_expiry, end_of_day_utc, replace_license
from tests.helpers import make_customer, make_license


class CalendarExpiryTests(TestCase):
    def setUp(self):
        self.customer = make_customer()

    def test_end_of_day_uses_license_timezone_dst(self):
        winter = end_of_day_utc(date(2027, 1, 15), "Africa/Cairo")
        summer = end_of_day_utc(date(2027, 8, 1), "Africa/Cairo")
        self.assertEqual(winter.isoformat(), "2027-01-15T21:59:59+00:00")
        self.assertEqual(summer.isoformat(), "2027-08-01T20:59:59+00:00")

    def test_monthly_calendar_clamps_to_short_month(self):
        license_obj = make_license(self.customer, license_type=License.Type.MONTHLY)
        expiry = compute_expiry(license_obj, datetime(2027, 1, 31, 10, 0, tzinfo=dt_timezone.utc))
        self.assertEqual(expiry.isoformat(), "2027-02-28T21:59:59+00:00")
        self.assertEqual(add_months(date(2027, 1, 31), 1), date(2027, 2, 28))

    def test_monthly_leap_year(self):
        license_obj = make_license(self.customer, license_type=License.Type.MONTHLY)
        expiry = compute_expiry(license_obj, datetime(2028, 1, 31, 10, 0, tzinfo=dt_timezone.utc))
        self.assertEqual(expiry.date(), date(2028, 2, 29))

    def test_yearly_uses_twelve_months(self):
        license_obj = make_license(self.customer, license_type=License.Type.YEARLY)
        expiry = compute_expiry(license_obj, datetime(2024, 2, 29, 10, 0, tzinfo=dt_timezone.utc))
        self.assertEqual(expiry.date(), date(2025, 2, 28))

    def test_custom_days_and_explicit_date(self):
        days_license = make_license(
            self.customer, license_type=License.Type.CUSTOM, duration_days=7
        )
        expiry = compute_expiry(days_license, datetime(2027, 4, 1, 10, 0, tzinfo=dt_timezone.utc))
        self.assertEqual(expiry.date(), date(2027, 4, 8))
        date_license = make_license(
            self.customer, license_type=License.Type.CUSTOM, expiration_date=date(2027, 12, 31)
        )
        expiry = compute_expiry(date_license, datetime(2027, 4, 1, 10, 0, tzinfo=dt_timezone.utc))
        self.assertEqual(expiry.date(), date(2027, 12, 31))

    def test_lifetime_has_no_expiry(self):
        license_obj = make_license(self.customer, license_type=License.Type.LIFETIME)
        self.assertIsNone(compute_expiry(license_obj, timezone.now()))

    def test_replacement_keeps_original_expiry(self):
        license_obj = make_license(self.customer, license_type=License.Type.YEARLY, max_devices=3)
        license_obj.expires_at = datetime(2027, 8, 1, 20, 59, 59, tzinfo=dt_timezone.utc)
        license_obj.starts_at = datetime(2026, 8, 1, 10, 0, tzinfo=dt_timezone.utc)
        license_obj.save(update_fields=["expires_at", "starts_at"])
        replacement = replace_license(license_obj, max_devices=2)
        self.assertEqual(replacement.expires_at, license_obj.expires_at)
        self.assertEqual(replacement.replaces_license_id, license_obj.id)
        self.assertEqual(replacement.customer_id, license_obj.customer_id)
        self.assertEqual(replacement.sync_interval_seconds, license_obj.sync_interval_seconds)
