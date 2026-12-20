import unittest
from datetime import timezone
from decimal import Decimal

from packages.integrations.normalize import normalize_activity, normalize_sport, parse_started_at_utc
from packages.integrations.synthetic import load_fixture_page


class NormalizeActivityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.page = load_fixture_page()

    def test_camel_case_run_maps_to_canonical_fields(self) -> None:
        outcome = normalize_activity(self.page[0])
        self.assertFalse(outcome.partial)
        self.assertEqual(outcome.diagnostics, ())
        activity = outcome.activity
        assert activity is not None
        self.assertEqual(activity.external_id, "900000000001")
        self.assertEqual(activity.started_at.isoformat(), "2026-12-14T04:30:00+00:00")
        self.assertEqual(activity.started_at.tzinfo, timezone.utc)
        self.assertEqual(activity.sport, "run")
        self.assertEqual(activity.distance_m, Decimal("10050.25"))
        self.assertEqual(activity.duration_s, Decimal("3010.50"))

    def test_snake_case_fields_are_supported(self) -> None:
        outcome = normalize_activity({
            "activity_id": 42,
            "start_time_local": "2026-12-14T07:30:00.0",
            "start_time_gmt": "2026-12-14 04:30:00",
            "activity_type": {"type_id": 1, "type_key": "treadmill_running"},
            "distance": 5000,
            "duration": 1200,
            "moving_duration": 1100,
            "elapsed_duration": 1250,
        })
        self.assertFalse(outcome.partial)
        activity = outcome.activity
        assert activity is not None
        self.assertEqual(activity.external_id, "42")
        self.assertEqual(activity.sport, "run")
        self.assertEqual(activity.distance_m, Decimal("5000.00"))
        self.assertEqual(activity.duration_s, Decimal("1200.00"))

    def test_utc_offsets_and_z_suffix(self) -> None:
        self.assertEqual(
            parse_started_at_utc(self.page[1]).isoformat(),
            "2026-12-15T18:05:00+00:00",
        )
        self.assertEqual(
            parse_started_at_utc(self.page[2]).isoformat(),
            "2026-12-16T06:15:00+00:00",
        )
        self.assertEqual(
            parse_started_at_utc(self.page[7]).isoformat(),
            "2026-12-18T13:00:00+00:00",
        )

    def test_local_time_without_gmt_is_skipped_with_partial(self) -> None:
        outcome = normalize_activity(self.page[4])
        self.assertIsNone(outcome.activity)
        self.assertTrue(outcome.partial)
        self.assertEqual(outcome.diagnostics[0].code, "MISSING_UTC_TIME")
        self.assertEqual(outcome.diagnostics[0].external_id, "900000000005")
        self.assertNotIn("2026-12-17T09:00", outcome.diagnostics[0].message)

    def test_local_time_uses_profile_timezone_when_gmt_missing(self) -> None:
        outcome = normalize_activity(self.page[4], fallback_timezone="Europe/Moscow")
        self.assertTrue(outcome.partial)
        activity = outcome.activity
        assert activity is not None
        self.assertEqual(activity.external_id, "900000000005")
        self.assertEqual(activity.started_at.isoformat(), "2026-12-17T06:00:00+00:00")
        self.assertEqual([d.code for d in outcome.diagnostics], ["LOCAL_TIME_ASSUMED"])
        self.assertEqual(outcome.diagnostics[0].severity, "warning")
        self.assertNotIn("2026-12-17T09:00", outcome.diagnostics[0].message)

    def test_local_time_fallback_accepts_garmin_space_format_and_utc_offset(self) -> None:
        for local_text in ("2026-12-17 09:00:00", "2026-12-17T09:00:00.0"):
            with self.subTest(local_text=local_text):
                outcome = normalize_activity(
                    {"activityId": 9, "startTimeLocal": local_text, "activityType": {"typeKey": "running"}},
                    fallback_timezone="Europe/Moscow",
                )
                assert outcome.activity is not None
                self.assertEqual(outcome.activity.started_at.isoformat(), "2026-12-17T06:00:00+00:00")
        explicit = normalize_activity(
            {"activityId": 10, "startTimeLocal": "2026-12-17T09:00:00+05:00"},
            fallback_timezone="Europe/Moscow",
        )
        assert explicit.activity is not None
        self.assertEqual(explicit.activity.started_at.isoformat(), "2026-12-17T04:00:00+00:00")
        self.assertFalse(explicit.partial)
        self.assertEqual(explicit.diagnostics, ())

    def test_invalid_gmt_is_skipped_with_partial(self) -> None:
        for bad in ("not-a-time", "2026-12-14", "2026-13-40T10:00:00.0", 12345):
            with self.subTest(bad=bad):
                outcome = normalize_activity({"activityId": 7, "startTimeGmt": bad})
                self.assertIsNone(outcome.activity)
                self.assertTrue(outcome.partial)
                self.assertEqual(outcome.diagnostics[0].code, "INVALID_UTC_TIME")

    def test_duration_comes_only_from_duration(self) -> None:
        record = {
            "activityId": 11,
            "startTimeGmt": "2026-12-14T04:30:00.0",
            "activityType": {"typeKey": "running"},
            "distance": 10000,
            "duration": 2500.75,
            "movingDuration": 2000.0,
            "elapsedDuration": 3000.0,
        }
        outcome = normalize_activity(record)
        assert outcome.activity is not None
        self.assertEqual(outcome.activity.duration_s, Decimal("2500.75"))

        record_without_duration = dict(record, duration=None)
        outcome_missing = normalize_activity(record_without_duration)
        assert outcome_missing.activity is not None
        self.assertIsNone(outcome_missing.activity.duration_s)

    def test_unknown_or_missing_sport_maps_to_other(self) -> None:
        self.assertEqual(normalize_sport(self.page[3]), "other")
        self.assertEqual(normalize_sport(self.page[5]), "other")
        self.assertEqual(normalize_sport(self.page[6]), "other")
        self.assertEqual(normalize_sport(self.page[2]), "bike")
        self.assertEqual(normalize_sport({"activityType": {"typeKey": "SWIMMING"}}), "other")

    def test_null_and_zero_metrics(self) -> None:
        no_distance = normalize_activity(self.page[5]).activity
        assert no_distance is not None
        self.assertIsNone(no_distance.distance_m)
        self.assertEqual(no_distance.duration_s, Decimal("1800.00"))

        zero = normalize_activity(self.page[6]).activity
        assert zero is not None
        self.assertEqual(zero.distance_m, Decimal("0.00"))
        self.assertEqual(zero.duration_s, Decimal("0.00"))

    def test_invalid_metrics_become_null_with_diagnostic(self) -> None:
        outcome = normalize_activity({
            "activityId": 99,
            "startTimeGmt": "2026-12-14T04:30:00.0",
            "distance": -1,
            "duration": True,
        })
        self.assertTrue(outcome.partial)
        self.assertEqual({d.field for d in outcome.diagnostics}, {"distance", "duration"})
        assert outcome.activity is not None
        self.assertIsNone(outcome.activity.distance_m)
        self.assertIsNone(outcome.activity.duration_s)

    def test_numeric_12_2_rounding(self) -> None:
        activity = normalize_activity(self.page[7]).activity
        assert activity is not None
        self.assertEqual(activity.distance_m, Decimal("20000.56"))

    def test_invalid_activity_id_is_skipped(self) -> None:
        for bad_id in (None, -1, True, 1.5, "", "abc"):
            with self.subTest(bad_id=bad_id):
                outcome = normalize_activity({"activityId": bad_id, "startTimeGmt": "2026-12-14T04:30:00.0"})
                self.assertIsNone(outcome.activity)
                self.assertTrue(outcome.partial)
                self.assertEqual(outcome.diagnostics[0].code, "INVALID_ACTIVITY_ID")


if __name__ == "__main__":
    unittest.main()
