import unittest
from collections.abc import Mapping, Sequence
from typing import Any

from packages.integrations.synthetic import SCENARIOS, SyntheticGarminBackend, load_fixture_page
from packages.integrations.traverse import traverse_activities


class DictSource:
    def __init__(self, pages: dict[int, Any]) -> None:
        self.pages = pages

    def get_activities(self, start: int, limit: int) -> Sequence[Mapping[str, Any]]:
        value = self.pages[start]
        if isinstance(value, Exception):
            raise value
        return value


def _records(*external_ids: int) -> list[dict[str, Any]]:
    return [dict(load_fixture_page()[0], activityId=external_id) for external_id in external_ids]


class CoverageConfirmationTests(unittest.TestCase):
    def test_flag_for_every_synthetic_scenario(self) -> None:
        expected = {
            "main": (True, False),
            "empty": (False, True),
            "repeat": (True, False),
            "overlap": (True, False),
            "failure": (True, True),
            "limit": (False, True),
            "validation": (True, False),
            "multipage": (False, True),
            "duplicate": (False, True),
            "local_time": (True, False),
            "auth_error": (True, True),
            "invalid_limit": (True, True),
            "tool_error": (True, True),
            "timeout": (True, True),
            "protocol_error": (True, True),
        }
        self.assertEqual(set(expected), set(SCENARIOS))
        for scenario, (partial, confirmed) in expected.items():
            with self.subTest(scenario=scenario):
                result = traverse_activities(SyntheticGarminBackend(scenario))
                self.assertEqual((result.partial, result.coverage_confirmed), (partial, confirmed))
                self.assertEqual(result.to_dict()["coverage_confirmed"], confirmed)

    def test_local_time_fallback_confirms_coverage(self) -> None:
        result = traverse_activities(
            SyntheticGarminBackend("local_time"), fallback_timezone="Europe/Moscow"
        )
        self.assertEqual(len(result.activities), 8)
        self.assertTrue(result.partial)
        self.assertTrue(result.coverage_confirmed)
        self.assertEqual(
            [diagnostic.code for diagnostic in result.diagnostics],
            ["LOCAL_TIME_ASSUMED"] * 8,
        )

    def test_page_limit_keeps_coverage_confirmed(self) -> None:
        result = traverse_activities(SyntheticGarminBackend("limit"), max_pages=2)
        self.assertEqual([call.start for call in result.calls], [0, 20])
        self.assertTrue(result.partial)
        self.assertTrue(result.coverage_confirmed)

    def test_skipped_record_breaks_confirmation(self) -> None:
        for label, record in (
            ("нет activityId", {"startTimeGmt": "2026-12-14T04:30:00.0"}),
            ("только местное время", dict(load_fixture_page()[4], activityId=5)),
            ("некорректное время", {"activityId": 5, "startTimeGmt": "not-a-time"}),
            ("не объект занятия", "not-an-object"),
        ):
            with self.subTest(record=label):
                result = traverse_activities(DictSource({0: [*_records(1), record], 2: []}))
                self.assertTrue(result.partial)
                self.assertFalse(result.coverage_confirmed)

    def test_invalid_metric_keeps_coverage_confirmed(self) -> None:
        record = dict(load_fixture_page()[0], activityId=1, distance=-1)
        result = traverse_activities(DictSource({0: [record], 1: []}))
        self.assertEqual([diagnostic.code for diagnostic in result.diagnostics], ["INVALID_METRIC"])
        self.assertTrue(result.partial)
        self.assertTrue(result.coverage_confirmed)
        self.assertEqual(len(result.activities), 1)

    def test_source_failure_on_first_page_leaves_no_violations(self) -> None:
        result = traverse_activities(DictSource({0: RuntimeError("synthetic boom")}))
        self.assertEqual(result.activities, [])
        self.assertTrue(result.partial)
        self.assertTrue(result.coverage_confirmed)


if __name__ == "__main__":
    unittest.main()
