import unittest
from collections.abc import Mapping, Sequence
from typing import Any

from packages.integrations.synthetic import SyntheticGarminBackend, load_fixture_page
from packages.integrations.traverse import traverse_activities


class DictSource:
    def __init__(self, pages: dict[int, Any]) -> None:
        self.pages = pages
        self.calls: list[tuple[int, int]] = []

    def get_activities(self, start: int, limit: int) -> Sequence[Mapping[str, Any]]:
        self.calls.append((start, limit))
        value = self.pages[start]
        if isinstance(value, Exception):
            raise value
        return value


class TraverseTests(unittest.TestCase):
    def test_main_fixture_traversal(self) -> None:
        backend = SyntheticGarminBackend("main")
        result = traverse_activities(backend)
        self.assertEqual([(c.start, c.limit, c.received) for c in result.calls], [(0, 20, 8), (8, 20, 0)])
        self.assertEqual(len(result.activities), 7)
        self.assertTrue(result.partial)
        self.assertEqual(result.coverage, "partial")
        self.assertEqual([d.code for d in result.diagnostics], ["MISSING_UTC_TIME"])
        self.assertEqual(result.diagnostics[0].external_id, "900000000005")

    def test_empty_first_page(self) -> None:
        backend = SyntheticGarminBackend("empty")
        result = traverse_activities(backend)
        self.assertEqual(len(result.calls), 1)
        self.assertFalse(result.partial)
        self.assertEqual(result.coverage, "complete")
        self.assertEqual(result.activities, [])

    def test_repeated_page_stops_without_duplicates(self) -> None:
        backend = SyntheticGarminBackend("repeat")
        result = traverse_activities(backend)
        self.assertEqual([(c.start, c.limit) for c in result.calls], [(0, 20), (20, 20)])
        self.assertEqual(len(result.activities), 20)
        self.assertEqual(result.duplicates_skipped, 20)
        self.assertTrue(result.partial)
        self.assertIn("REPEATED_PAGE", [d.code for d in result.diagnostics])

    def test_partial_overlap_advances_by_received_count_and_marks_partial(self) -> None:
        backend = SyntheticGarminBackend("overlap")
        result = traverse_activities(backend)
        self.assertEqual(
            [(c.start, c.limit) for c in result.calls],
            [(0, 20), (20, 20), (27, 20), (47, 20), (60, 20)],
        )
        returned_ids = {activity.external_id for activity in result.activities}
        self.assertEqual(len(returned_ids), 58)
        self.assertNotIn("910000000025", returned_ids)
        self.assertNotIn("910000000026", returned_ids)
        self.assertEqual(result.duplicates_skipped, 2)
        self.assertTrue(result.partial)
        self.assertEqual(result.coverage, "partial")
        overlap_diagnostics = [d for d in result.diagnostics if d.code == "OVERLAPPING_PAGE"]
        self.assertEqual(len(overlap_diagnostics), 1)
        self.assertEqual(overlap_diagnostics[0].page, 2)
        self.assertEqual(overlap_diagnostics[0].start, 20)

    def test_short_overlap_marks_partial_even_when_source_ends(self) -> None:
        first = [dict(load_fixture_page()[0], activityId=index) for index in range(20)]
        second = [dict(load_fixture_page()[0], activityId=index) for index in (18, 19, 20)]
        source = DictSource({0: first, 20: second, 23: []})
        result = traverse_activities(source)
        self.assertEqual(source.calls, [(0, 20), (20, 20), (23, 20)])
        self.assertEqual(len(result.activities), 21)
        self.assertTrue(result.partial)
        self.assertIn("OVERLAPPING_PAGE", [d.code for d in result.diagnostics])

    def test_source_failure_preserves_previous_pages_and_marks_partial(self) -> None:
        backend = SyntheticGarminBackend("failure")
        source = DictSource({0: backend.get_activities(0, 20), 20: RuntimeError("synthetic boom")})
        result = traverse_activities(source)
        self.assertEqual(source.calls, [(0, 20), (20, 20)])
        self.assertEqual(len(result.activities), 20)
        self.assertTrue(result.partial)
        self.assertEqual([d.code for d in result.diagnostics], ["SOURCE_ERROR"])
        self.assertNotIn("synthetic boom", result.diagnostics[0].message)

    def test_page_limit_marks_partial(self) -> None:
        backend = SyntheticGarminBackend("limit")
        result = traverse_activities(backend, max_pages=3)
        self.assertEqual([(c.start, c.limit) for c in result.calls], [(0, 20), (20, 20), (40, 20)])
        self.assertEqual(len(result.activities), 60)
        self.assertTrue(result.partial)
        self.assertEqual([d.code for d in result.diagnostics], ["PAGE_LIMIT_REACHED"])

    def test_old_record_does_not_stop_traversal_before_order_is_verified(self) -> None:
        older = dict(load_fixture_page()[0], activityId=1, startTimeGmt="2020-01-01T00:00:00.0")
        newer = dict(load_fixture_page()[0], activityId=2, startTimeGmt="2026-12-14T04:30:00.0")
        source = DictSource({0: [older], 1: [newer], 2: []})
        result = traverse_activities(source)
        self.assertEqual(source.calls, [(0, 20), (1, 20), (2, 20)])
        self.assertEqual([a.external_id for a in result.activities], ["1", "2"])
        self.assertFalse(result.partial)

    def test_invalid_limit_rejected_before_source_call(self) -> None:
        source = DictSource({0: []})
        for limit in (0, 51, -1, True):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                traverse_activities(source, limit=limit)
        self.assertEqual(source.calls, [])


if __name__ == "__main__":
    unittest.main()
