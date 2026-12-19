"""Синтетические сценарии расчёта недель сверх фикстур: границы, timezone, as_of, NULL, пробелы, порядок."""

import copy
import json
import random
import unittest
from datetime import date, datetime, timedelta, timezone

from packages.activities.weeks import InvalidInputError, compare_weeks

MOSCOW = {"user_id": "demo-user", "timezone": "Europe/Moscow"}
FULL_COVERAGE = [{"from": "2026-11-30T00:00:00+03:00", "until": "2026-12-14T00:00:00+03:00", "status": "complete"}]
SYNC_GAP = "sync_gap"


def activity(activity_id, started_at_utc, distance_m, duration_s, *, sport="run", source="demo"):
    return {
        "id": activity_id,
        "source": source,
        "sport": sport,
        "started_at_utc": started_at_utc,
        "distance_m": distance_m,
        "duration_s": duration_s,
    }


def summary(day):
    return (day["state"], day["distance_m"], day["duration_s"], day["sessions"], day["activity_ids"])


def gap(started_at, until):
    return {"from": started_at, "until": until, "reason": SYNC_GAP}


def full_day_gap(day_date):
    start = date.fromisoformat(day_date)
    return gap(f"{day_date}T00:00:00+03:00", f"{(start + timedelta(days=1)).isoformat()}T00:00:00+03:00")


def hours(week):
    """Длительность недели по UTC-меткам границ, а не по разности локальных часов."""
    utc = timezone.utc
    start = datetime.fromisoformat(week["starts_at"]).astimezone(utc)
    return (datetime.fromisoformat(week["ends_at"]).astimezone(utc) - start).total_seconds() / 3600


class WeeksTestCase(unittest.TestCase):
    week = "2026-12-07"
    as_of = "2026-12-18T12:00:00Z"

    def compare(self, activities, **overrides):
        arguments = {
            "source": "demo",
            "sport": "run",
            "week": self.week,
            "profile": MOSCOW,
            "as_of": self.as_of,
            "coverage": FULL_COVERAGE,
            "activities": activities,
        }
        arguments.update(overrides)
        return compare_weeks(**arguments)


class WeekBoundaryTests(WeeksTestCase):
    def test_bounds_are_mondays_in_profile_zone(self):
        body = self.compare([])
        for period, bounds in (
            ("current", ("2026-12-07", "2026-12-13", "2026-12-07T00:00:00+03:00", "2026-12-14T00:00:00+03:00")),
            ("previous", ("2026-11-30", "2026-12-06", "2026-11-30T00:00:00+03:00", "2026-12-07T00:00:00+03:00")),
        ):
            with self.subTest(period=period):
                week = body["weeks"][period]
                self.assertEqual((week["week_start"], week["week_end"], week["starts_at"], week["ends_at"]), bounds)

    def test_interval_is_half_open(self):
        body = self.compare([
            activity("last-second", "2026-12-13T20:59:59Z", 1000, 60),
            activity("after-end", "2026-12-13T21:00:00Z", 2000, 60),
            activity("at-start", "2026-12-06T21:00:00Z", 3000, 60),
            activity("before-start", "2026-12-06T20:59:59Z", 4000, 60),
        ])
        self.assertEqual([item["id"] for item in body["weeks"]["current"]["activities"]], ["at-start", "last-second"])
        self.assertEqual([item["id"] for item in body["weeks"]["previous"]["activities"]], ["before-start"])
        self.assertNotIn("after-end", json.dumps(body))

    def test_same_instant_falls_in_different_weeks_by_zone(self):
        monday_moscow = "2026-12-06T21:00:00Z"
        next_monday_moscow = "2026-12-13T21:00:00Z"
        for zone, current_ids, previous_ids in (
            ("Europe/Moscow", ["monday"], []),
            ("America/New_York", ["sunday"], ["monday"]),
        ):
            with self.subTest(zone=zone):
                body = self.compare(
                    [activity("monday", monday_moscow, 1000, 100), activity("sunday", next_monday_moscow, 2000, 200)],
                    profile={"user_id": "demo-traveler", "timezone": zone},
                )
                self.assertEqual([item["id"] for item in body["weeks"]["current"]["activities"]], current_ids)
                self.assertEqual([item["id"] for item in body["weeks"]["previous"]["activities"]], previous_ids)
                self.assertEqual(body["timezone"], zone)

    def test_days_are_always_seven_from_monday(self):
        for zone, week in (("Europe/Moscow", "2026-12-07"), ("America/New_York", "2026-10-26"), ("Pacific/Apia", "2011-12-26")):
            with self.subTest(zone=zone):
                body = self.compare([], week=week, profile={"user_id": "demo-traveler", "timezone": zone})
                monday = date.fromisoformat(week)
                for period, start in (("current", monday), ("previous", monday - timedelta(days=7))):
                    days = body["weeks"][period]["days"]
                    self.assertEqual(len(days), 7)
                    self.assertEqual([day["date"] for day in days], [(start + timedelta(days=index)).isoformat() for index in range(7)])
                    self.assertEqual([day["weekday"] for day in days], list(range(1, 8)))


class DayBoundaryTests(WeeksTestCase):
    def test_activity_belongs_to_day_of_local_start(self):
        body = self.compare([
            activity("late", "2026-12-08T20:59:59Z", 1000, 300),
            activity("early", "2026-12-08T21:00:00Z", 2000, 600),
        ])
        tuesday, wednesday = body["weeks"]["current"]["days"][1:3]
        self.assertEqual(summary(tuesday), ("active", 1000, 300, 1, ["late"]))
        self.assertEqual(summary(wednesday), ("active", 2000, 600, 1, ["early"]))
        self.assertEqual(
            [item["started_at"] for item in body["weeks"]["current"]["activities"]],
            ["2026-12-08T23:59:59+03:00", "2026-12-09T00:00:00+03:00"],
        )

    def test_activity_crossing_midnight_is_counted_on_start_day(self):
        body = self.compare([activity("night", "2026-12-08T20:00:00Z", 5000, 7200)])
        tuesday, wednesday = body["weeks"]["current"]["days"][1:3]
        self.assertEqual(summary(tuesday), ("active", 5000, 7200, 1, ["night"]))
        self.assertEqual(summary(wednesday), ("rest", 0, 0, 0, []))

    def test_two_activities_a_day_are_summed(self):
        body = self.compare([
            activity("evening", "2026-12-08T15:00:00Z", 7000, 2100),
            activity("midnight", "2026-12-07T21:00:00Z", 3000, 900),
        ])
        tuesday = body["weeks"]["current"]["days"][1]
        self.assertEqual(summary(tuesday), ("active", 10000, 3000, 2, ["midnight", "evening"]))
        self.assertEqual(body["weeks"]["current"]["total_m"], 10000)
        self.assertEqual(body["weeks"]["current"]["sessions"], 2)


class ClockChangeTests(WeeksTestCase):
    def test_fall_back_week_is_169_hours_and_keeps_repeated_hour(self):
        """America/New_York: час 01:30 повторяется дважды, порядок — по UTC-меткам."""
        week = self.compare(
            [
                activity("second", "2026-11-01T06:30:00Z", 4000, 900),
                activity("next-week", "2026-11-02T05:00:00Z", 9000, 60),
                activity("first", "2026-11-01T05:30:00Z", 3000, 600),
                activity("last-second", "2026-11-02T04:59:59Z", 1000, 60),
            ],
            week="2026-10-26",
            profile={"user_id": "demo-traveler", "timezone": "America/New_York"},
            as_of="2026-11-10T12:00:00Z",
            coverage=[{"from": "2026-10-19T00:00:00-04:00", "until": "2026-11-02T00:00:00-05:00", "status": "complete"}],
        )
        current = week["weeks"]["current"]
        self.assertEqual((current["starts_at"], current["ends_at"]), ("2026-10-26T00:00:00-04:00", "2026-11-02T00:00:00-05:00"))
        self.assertEqual(hours(current), 169)
        self.assertEqual(summary(current["days"][6]), ("active", 8000, 1560, 3, ["first", "second", "last-second"]))
        self.assertEqual(
            [(item["started_at"], item["started_at_utc"]) for item in current["activities"]],
            [
                ("2026-11-01T01:30:00-04:00", "2026-11-01T05:30:00Z"),
                ("2026-11-01T01:30:00-05:00", "2026-11-01T06:30:00Z"),
                ("2026-11-01T23:59:59-05:00", "2026-11-02T04:59:59Z"),
            ],
        )
        self.assertNotIn("next-week", json.dumps(week))

    def test_day_without_midnight_starts_after_clock_jump(self):
        """Asia/Beirut: в воскресенье 29 марта местной полуночи нет, сутки начинаются в 01:00."""
        arguments = {
            "week": "2026-03-23",
            "profile": {"user_id": "demo-traveler", "timezone": "Asia/Beirut"},
            "as_of": "2026-04-10T12:00:00Z",
        }
        covered = self.compare(
            [
                activity("before", "2026-03-28T21:59:59Z", 1000, 60),
                activity("after", "2026-03-28T22:00:00Z", 2000, 120),
            ],
            coverage=[{"from": "2026-03-16T00:00:00+02:00", "until": "2026-03-30T00:00:00+03:00", "status": "complete"}],
            **arguments,
        )
        current = covered["weeks"]["current"]
        self.assertEqual((current["starts_at"], current["ends_at"]), ("2026-03-23T00:00:00+02:00", "2026-03-30T00:00:00+03:00"))
        self.assertEqual(hours(current), 167)
        self.assertEqual(summary(current["days"][5]), ("active", 1000, 60, 1, ["before"]))
        self.assertEqual(summary(current["days"][6]), ("active", 2000, 120, 1, ["after"]))
        self.assertEqual(
            [item["started_at"] for item in current["activities"]],
            ["2026-03-28T23:59:59+02:00", "2026-03-29T01:00:00+03:00"],
        )

        uncovered = self.compare(
            [activity("before", "2026-03-28T21:59:59Z", 1000, 60)],
            coverage=[{"from": "2026-03-16T00:00:00+02:00", "until": "2026-03-29T00:00:00+02:00", "status": "complete"}],
            **arguments,
        )
        sunday = uncovered["weeks"]["current"]["days"][6]
        self.assertEqual(summary(sunday), ("missing", None, None, 0, []))
        self.assertEqual(sunday["gaps"], [gap("2026-03-29T00:00:00+02:00", "2026-03-30T00:00:00+03:00")])

    def test_repeated_hour_before_midnight(self):
        """America/Santiago: летнее время заканчивается в полночь воскресенья, час 23:30 повторяется."""
        body = self.compare(
            [
                activity("sunday", "2026-04-05T04:00:00Z", 3000, 60),
                activity("winter", "2026-04-05T03:30:00Z", 2000, 60),
                activity("summer", "2026-04-05T02:30:00Z", 1000, 60),
            ],
            week="2026-03-30",
            profile={"user_id": "demo-traveler", "timezone": "America/Santiago"},
            as_of="2026-04-20T12:00:00Z",
            coverage=[{"from": "2026-03-23T00:00:00-03:00", "until": "2026-04-06T00:00:00-04:00", "status": "complete"}],
        )
        current = body["weeks"]["current"]
        self.assertEqual((current["starts_at"], current["ends_at"]), ("2026-03-30T00:00:00-03:00", "2026-04-06T00:00:00-04:00"))
        self.assertEqual(hours(current), 169)
        self.assertEqual(summary(current["days"][5]), ("active", 3000, 120, 2, ["summer", "winter"]))
        self.assertEqual(summary(current["days"][6]), ("active", 3000, 60, 1, ["sunday"]))
        self.assertEqual(
            [item["started_at"] for item in current["activities"]],
            ["2026-04-04T23:30:00-03:00", "2026-04-04T23:30:00-04:00", "2026-04-05T00:00:00-04:00"],
        )


class AsOfTests(WeeksTestCase):
    def test_only_time_before_as_of_is_confirmed(self):
        """as_of — среда 15:00: подтверждены понедельник и вторник, остальное — пробелы."""
        body = self.compare([activity("tuesday", "2026-12-08T04:00:00Z", 5000, 1800)], as_of="2026-12-09T12:00:00Z")
        days = body["weeks"]["current"]["days"]
        self.assertEqual([summary(day) for day in days], [
            ("rest", 0, 0, 0, []),
            ("active", 5000, 1800, 1, ["tuesday"]),
            ("partial", None, None, 0, []),
            ("missing", None, None, 0, []),
            ("missing", None, None, 0, []),
            ("missing", None, None, 0, []),
            ("missing", None, None, 0, []),
        ])
        self.assertEqual([day["gaps"] for day in days], [
            [],
            [],
            [gap("2026-12-09T15:00:00+03:00", "2026-12-10T00:00:00+03:00")],
            [full_day_gap("2026-12-10")],
            [full_day_gap("2026-12-11")],
            [full_day_gap("2026-12-12")],
            [full_day_gap("2026-12-13")],
        ])
        current = body["weeks"]["current"]
        self.assertEqual((current["coverage_status"], current["covered_days"], current["total_m"], current["duration_s"], current["sessions"]), ("incomplete", 2, None, None, 1))
        self.assertEqual(body["weeks"]["previous"]["total_m"], 0)
        self.assertEqual(body["comparison"], {"status": "incomplete", "dynamics_available": False, "change_m": None, "change_percent": None, "unavailable_reasons": ["incomplete_coverage"]})
        self.assertEqual(body["evidence"], {"previous.total_m": []})

    def test_day_starting_at_as_of_is_not_confirmed(self):
        """as_of ровно в местную полночь среды: вторник завершён, среда ещё не началась."""
        body = self.compare([], as_of="2026-12-08T21:00:00Z")
        days = body["weeks"]["current"]["days"]
        self.assertEqual(summary(days[1]), ("rest", 0, 0, 0, []))
        self.assertEqual(summary(days[2]), ("missing", None, None, 0, []))
        self.assertEqual(days[2]["gaps"], [full_day_gap("2026-12-09")])
        self.assertEqual(body["weeks"]["current"]["covered_days"], 2)

    def test_as_of_before_both_weeks_leaves_no_published_fact(self):
        body = self.compare([], as_of="2026-11-29T12:00:00Z")
        for period in ("current", "previous"):
            week = body["weeks"][period]
            self.assertEqual((week["coverage_status"], week["covered_days"], week["total_m"], week["duration_s"], week["sessions"]), ("incomplete", 0, None, None, 0))
            self.assertEqual([day["state"] for day in week["days"]], ["missing"] * 7)
            self.assertEqual([day["gaps"] for day in week["days"]], [[full_day_gap(day["date"])] for day in week["days"]])
        self.assertEqual(body["evidence"], {})
        self.assertEqual(body["comparison"]["unavailable_reasons"], ["incomplete_coverage"])

    def test_as_of_is_returned_in_utc(self):
        self.assertEqual(self.compare([], as_of="2026-12-18T15:00:00+03:00")["as_of"], "2026-12-18T12:00:00Z")


class CoverageTests(WeeksTestCase):
    def test_known_activity_on_uncovered_day_is_partial(self):
        coverage = [
            {"from": "2026-11-30T00:00:00+03:00", "until": "2026-12-09T00:00:00+03:00", "status": "complete"},
            {"from": "2026-12-10T00:00:00+03:00", "until": "2026-12-14T00:00:00+03:00", "status": "complete"},
        ]
        with_activity = self.compare([activity("wednesday", "2026-12-09T04:00:00Z", 5000, 1800)], coverage=coverage)
        wednesday = with_activity["weeks"]["current"]["days"][2]
        self.assertEqual(summary(wednesday), ("partial", None, None, 1, ["wednesday"]))
        self.assertEqual(wednesday["gaps"], [full_day_gap("2026-12-09")])
        self.assertEqual(with_activity["weeks"]["current"]["covered_days"], 6)

        without_activity = self.compare([], coverage=coverage)
        self.assertEqual(summary(without_activity["weeks"]["current"]["days"][2]), ("missing", None, None, 0, []))

    def test_several_gaps_and_overlapping_intervals(self):
        body = self.compare([
            activity("tuesday", "2026-12-08T08:00:00Z", 5000, 1800),
            activity("saturday", "2026-12-12T08:00:00Z", 6000, 1800),
        ], coverage=[
            {"from": "2026-12-10T06:00:00+03:00", "until": "2026-12-12T00:00:00+03:00", "status": "complete"},
            {"from": "2026-11-30T00:00:00+03:00", "until": "2026-12-08T06:00:00+03:00", "status": "complete"},
            {"from": "2026-12-09T12:00:00+03:00", "until": "2026-12-11T00:00:00+03:00", "status": "complete"},
            {"from": "2026-12-08T12:00:00+03:00", "until": "2026-12-08T18:00:00+03:00", "status": "complete"},
            {"from": "2026-12-08T21:00:00+03:00", "until": "2026-12-09T12:00:00+03:00", "status": "complete"},
        ])
        days = body["weeks"]["current"]["days"]
        self.assertEqual([day["state"] for day in days], ["rest", "partial", "rest", "rest", "rest", "partial", "missing"])
        self.assertEqual(days[1]["gaps"], [gap("2026-12-08T06:00:00+03:00", "2026-12-08T12:00:00+03:00"), gap("2026-12-08T18:00:00+03:00", "2026-12-08T21:00:00+03:00")])
        self.assertEqual(summary(days[1]), ("partial", None, None, 1, ["tuesday"]))
        self.assertEqual(summary(days[5]), ("partial", None, None, 1, ["saturday"]))
        self.assertEqual(days[5]["gaps"], [gap("2026-12-12T00:00:00+03:00", "2026-12-13T00:00:00+03:00")])
        self.assertEqual(summary(days[6]), ("missing", None, None, 0, []))
        self.assertEqual(body["weeks"]["previous"]["coverage_status"], "complete")
        self.assertEqual((body["weeks"]["current"]["covered_days"], body["weeks"]["current"]["sessions"]), (4, 2))

    def test_interval_without_complete_status_is_not_confirmed(self):
        body = self.compare([], coverage=[{"from": "2026-11-30T00:00:00+03:00", "until": "2026-12-14T00:00:00+03:00", "status": "partial"}])
        self.assertEqual([day["state"] for day in body["weeks"]["current"]["days"]], ["missing"] * 7)
        self.assertEqual(body["evidence"], {})

    def test_no_coverage_keeps_known_sessions(self):
        body = self.compare([activity("tuesday", "2026-12-08T04:00:00Z", 5000, 1800)], coverage=[])
        current = body["weeks"]["current"]
        self.assertEqual([day["state"] for day in current["days"]], ["missing", "partial", "missing", "missing", "missing", "missing", "missing"])
        self.assertEqual((current["coverage_status"], current["covered_days"], current["total_m"], current["duration_s"], current["sessions"]), ("incomplete", 0, None, None, 1))
        self.assertEqual(body["comparison"]["unavailable_reasons"], ["incomplete_coverage"])


class NullMetricTests(WeeksTestCase):
    def test_null_distance_in_previous_week_hides_only_previous_total(self):
        body = self.compare([
            activity("prev", "2026-12-02T05:00:00Z", None, 1800),
            activity("curr", "2026-12-08T04:00:00Z", 7000, 2520),
        ])
        previous = body["weeks"]["previous"]
        self.assertEqual((previous["coverage_status"], previous["covered_days"], previous["total_m"], previous["duration_s"], previous["sessions"]), ("complete", 7, None, 1800, 1))
        self.assertEqual(body["weeks"]["current"]["total_m"], 7000)
        self.assertEqual(body["comparison"], {"status": "incomplete", "dynamics_available": False, "change_m": None, "change_percent": None, "unavailable_reasons": ["unknown_distance"]})
        self.assertEqual(body["evidence"], {"current.total_m": ["curr"]})

    def test_null_distance_and_duration(self):
        body = self.compare([activity("gym", "2026-12-08T04:00:00Z", None, None)])
        self.assertEqual(summary(body["weeks"]["current"]["days"][1]), ("partial", None, None, 1, ["gym"]))
        current = body["weeks"]["current"]
        self.assertEqual((current["coverage_status"], current["covered_days"], current["total_m"], current["duration_s"], current["sessions"]), ("complete", 7, None, None, 1))

    def test_null_distance_on_gapped_day_lists_both_reasons(self):
        body = self.compare(
            [activity("wednesday", "2026-12-09T04:00:00Z", None, 1800)],
            coverage=[{"from": "2026-11-30T00:00:00+03:00", "until": "2026-12-09T12:00:00+03:00", "status": "complete"}],
        )
        self.assertEqual(body["comparison"]["unavailable_reasons"], ["incomplete_coverage", "unknown_distance"])
        self.assertEqual(body["evidence"], {"previous.total_m": []})

    def test_unknown_duration_keeps_distance_and_dynamics(self):
        body = self.compare([
            activity("no-time", "2026-12-08T04:00:00Z", 7000, None),
            activity("prev", "2026-12-01T05:00:00Z", 5000, 1800),
        ])
        self.assertEqual(summary(body["weeks"]["current"]["days"][1]), ("active", 7000, None, 1, ["no-time"]))
        self.assertEqual((body["weeks"]["current"]["total_m"], body["weeks"]["current"]["duration_s"]), (7000, None))
        self.assertEqual((body["comparison"]["change_m"], body["comparison"]["change_percent"]), (2000, 40.0))


class ComparisonTests(WeeksTestCase):
    def test_zero_week_against_zero_week(self):
        body = self.compare([])
        self.assertEqual(body["comparison"], {"status": "complete", "dynamics_available": True, "change_m": 0, "change_percent": None, "unavailable_reasons": []})
        self.assertEqual(body["evidence"], {"current.total_m": [], "previous.total_m": [], "comparison.change_m": []})

    def test_unchanged_week_keeps_zero_percent(self):
        body = self.compare([
            activity("curr", "2026-12-08T04:00:00Z", 5000, 1800),
            activity("prev", "2026-12-01T05:00:00Z", 5000, 1800),
        ])
        self.assertEqual((body["comparison"]["change_m"], body["comparison"]["change_percent"]), (0, 0.0))
        self.assertEqual(body["evidence"]["days.2026-12-08.change_m"], ["prev", "curr"])

    def test_integer_metrics_stay_integers(self):
        body = self.compare([
            activity("curr", "2026-12-08T04:00:00Z", 7000, 2520),
            activity("prev", "2026-12-01T05:00:00Z", 5000, 1800),
        ])
        for value in (body["weeks"]["current"]["total_m"], body["weeks"]["current"]["duration_s"], body["comparison"]["change_m"]):
            self.assertIsInstance(value, int)
        self.assertEqual(body["comparison"]["change_percent"], 40.0)

    def test_fractional_metrics_are_not_rounded(self):
        body = self.compare([
            activity("prev", "2026-12-01T05:00:00Z", 10000.5, 1800.25),
            activity("c1", "2026-12-08T04:00:00Z", 10050.25, 2000.5),
            activity("c2", "2026-12-09T04:00:00Z", 3010.5, 600.75),
        ])
        current = body["weeks"]["current"]
        self.assertEqual((current["total_m"], current["duration_s"]), (13060.75, 2601.25))
        self.assertEqual(body["comparison"]["change_m"], 3060.25)
        self.assertEqual(body["comparison"]["change_percent"], 100 * 3060.25 / 10000.5)
        self.assertNotEqual(body["comparison"]["change_percent"], round(body["comparison"]["change_percent"], 2))


class FilteringAndOrderTests(WeeksTestCase):
    def test_other_sport_and_source_are_ignored(self):
        body = self.compare([
            activity("bike", "2026-12-08T04:00:00Z", 9000, 900, sport="bike"),
            activity("other", "2026-12-08T05:00:00Z", 9000, 900, sport="other"),
            activity("alien", "2026-12-08T06:00:00Z", 9000, 900, source="garmin"),
            activity("run", "2026-12-08T07:00:00Z", 3000, 900),
        ])
        current = body["weeks"]["current"]
        self.assertEqual(summary(current["days"][1]), ("active", 3000, 900, 1, ["run"]))
        self.assertEqual([item["id"] for item in current["activities"]], ["run"])
        self.assertEqual(body["evidence"], {
            "current.total_m": ["run"],
            "previous.total_m": [],
            "comparison.change_m": ["run"],
            "days.2026-12-08.change_m": ["run"],
        })
        for alien_id in ("bike", "other", "alien"):
            self.assertNotIn(f'"{alien_id}"', json.dumps(body["evidence"]))
            self.assertNotIn(f'"id": "{alien_id}"', json.dumps(body))

    def test_result_does_not_depend_on_input_order(self):
        activities = [
            activity("tie-b", "2026-12-08T04:00:00Z", 1000, 100),
            activity("late", "2026-12-10T04:00:00Z", 3000, 300),
            activity("prev", "2026-12-01T05:00:00Z", 4000, 400),
            activity("tie-a", "2026-12-08T04:00:00Z", 2000, 200),
            activity("early", "2026-12-08T03:00:00Z", 5000, 500),
        ]
        ordered = self.compare(activities)
        self.assertEqual([item["id"] for item in ordered["weeks"]["current"]["activities"]], ["early", "tie-a", "tie-b", "late"])
        self.assertEqual(ordered["weeks"]["current"]["days"][1]["activity_ids"], ["early", "tie-a", "tie-b"])
        self.assertEqual(ordered["evidence"]["comparison.change_m"], ["prev", "early", "tie-a", "tie-b", "late"])
        generator = random.Random(2026)
        for _ in range(25):
            shuffled = activities[:]
            generator.shuffle(shuffled)
            self.assertEqual(self.compare(shuffled), ordered)

    def test_input_is_not_mutated(self):
        arguments = {
            "coverage": [{"from": "2026-12-08T12:00:00+03:00", "until": "2026-12-14T00:00:00+03:00", "status": "complete"}, FULL_COVERAGE[0]],
            "activities": [activity("late", "2026-12-10T04:00:00Z", 3000, 300), activity("early", "2026-12-08T03:00:00Z", 5000, 500)],
        }
        snapshot = copy.deepcopy(arguments)
        self.compare(arguments["activities"], coverage=arguments["coverage"])
        self.assertEqual(arguments, snapshot)

    def test_result_is_plain_json(self):
        body = self.compare([activity("curr", "2026-12-08T04:00:00Z", 7000.5, 2520)], as_of="2026-12-18T12:00:00.500000Z")
        self.assertEqual(json.loads(json.dumps(body, allow_nan=False)), body)


class InvalidInputTests(WeeksTestCase):
    def assert_invalid(self, field, value, reason=None, **overrides):
        activities = overrides.pop("activities", [])
        with self.assertRaises(InvalidInputError) as caught:
            self.compare(activities, **overrides)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertEqual((caught.exception.field, caught.exception.value, caught.exception.reason), (field, value, reason))
        return str(caught.exception)

    def test_week_must_be_monday(self):
        for week in ("2026-12-08", "2026-12-13", "2026-12-31"):
            with self.subTest(week=week):
                message = self.assert_invalid("week", week, "not_monday", week=week)
                self.assertEqual(message, "Параметр week должен быть понедельником в формате YYYY-MM-DD")

    def test_week_must_be_calendar_date(self):
        for week in ("2026-12-7", "20261207", "2026-W50-1", "2026-13-01", "2026-02-29", "12/07/2026", "2026-12-07T00:00:00", ""):
            with self.subTest(week=week):
                self.assert_invalid("week", week, "invalid_format", week=week)

    def test_sport_must_be_run_or_bike(self):
        for sport in ("swim", "Run", "", "other"):
            with self.subTest(sport=sport):
                message = self.assert_invalid("sport", sport, None, sport=sport)
                self.assertEqual(message, "Поддерживаются только виды спорта run и bike")

    def test_timezone_must_be_iana_zone(self):
        for zone in ("Mars/Olympus", "", "Europe/Moscow ", "../etc/passwd"):
            with self.subTest(zone=zone):
                self.assert_invalid("timezone", zone, None, profile={"user_id": "demo-user", "timezone": zone})

    def test_timestamps_need_zone(self):
        self.assert_invalid("as_of", "2026-12-18T12:00:00", None, as_of="2026-12-18T12:00:00")
        self.assert_invalid("as_of", "вчера", None, as_of="вчера")
        coverage = [{"from": "2026-11-30T00:00:00", "until": "2026-12-14T00:00:00+03:00", "status": "complete"}]
        self.assert_invalid("coverage.from", "2026-11-30T00:00:00", None, coverage=coverage)
        naive = [activity("naive", "2026-12-08T04:00:00", 5000, 1800)]
        self.assert_invalid("started_at_utc", "2026-12-08T04:00:00", None, activities=naive)


