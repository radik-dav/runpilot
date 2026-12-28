"""Календарь по зоне профиля без базы или соединения с источником."""

import unittest
from unittest.mock import patch
from test_api import LiveServerCase


class CalendarApiTests(LiveServerCase):
    def test_profile_week_boundaries_and_zone(self):
        cases = [
            ("2026-12-20T20:59:59+00:00", "Europe/Moscow", "2026-12-07"),
            ("2026-12-20T21:00:00+00:00", "Europe/Moscow", "2026-12-14"),
            ("2027-01-04T04:59:59+00:00", "America/New_York", "2026-12-21"),
            ("2027-01-04T05:00:00+00:00", "America/New_York", "2026-12-28"),
            ("2027-03-15T03:59:59+00:00", "America/New_York", "2027-03-01"),
            ("2027-03-15T04:00:00+00:00", "America/New_York", "2027-03-08"),
        ]
        for moment, zone, expected in cases:
            with self.subTest(moment=moment, zone=zone), patch.dict('os.environ', {'RUNPILOT_TIMEZONE': zone}):
                self.set_moment(moment)
                status, result = self.get('/api/v1/calendar?source=garmin')
                self.assertEqual(status, 200)
                self.assertEqual(result['timezone'], zone)
                self.assertEqual(result['weeks'][0], expected)
                self.assertEqual(len(result['weeks']), 52)
                self.assertEqual(len(set(result['weeks'])), 52)

    def test_demo_uses_its_own_zone_and_bad_source_rejected(self):
        self.set_moment('2026-12-20T21:00:00+00:00')
        with patch.dict('os.environ', {'RUNPILOT_TIMEZONE': 'America/New_York'}):
            status, result = self.get('/api/v1/calendar?source=demo')
        self.assertEqual(status, 200)
        self.assertEqual((result['timezone'], result['weeks'][0]), ('Europe/Moscow', '2026-12-14'))
        self.assertEqual(result['demo_week'], '2026-12-07')
        status, _ = self.get('/api/v1/calendar?source=unknown')
        self.assertEqual(status, 404)


if __name__ == '__main__':
    unittest.main()
