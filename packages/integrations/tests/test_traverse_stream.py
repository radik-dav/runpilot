import unittest
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from packages.integrations.models import PageBatch
from packages.integrations.synthetic import (
    SCENARIOS,
    LoggedSource,
    SyntheticGarminBackend,
    check_stream,
    load_fixture_page,
)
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


def _records(*external_ids: int) -> list[dict[str, Any]]:
    return [dict(load_fixture_page()[0], activityId=external_id) for external_id in external_ids]


class Collector:
    """Обработчик страниц: складывает пакеты и пишет факт вызова в журнал порядка."""

    def __init__(self, log: list[str] | None = None) -> None:
        self.log = log if log is not None else []
        self.batches: list[PageBatch] = []

    def __call__(self, batch: PageBatch) -> None:
        self.log.append(f"page:{batch.page}")
        self.batches.append(batch)


class PageHandlerOrderTests(unittest.TestCase):
    def test_handler_runs_after_page_and_before_next_request(self) -> None:
        log: list[str] = []
        handler = Collector(log)
        result = traverse_activities(LoggedSource(SyntheticGarminBackend("multipage"), log), on_page=handler)
        self.assertEqual(log, ["fetch:0", "page:1", "fetch:20", "page:2", "fetch:40", "page:3", "fetch:45"])
        self.assertEqual([batch.page for batch in handler.batches], [1, 2, 3])
        self.assertEqual(len(result.activities), 45)

    def test_empty_page_is_not_passed_to_handler(self) -> None:
        handler = Collector()
        result = traverse_activities(SyntheticGarminBackend("empty"), on_page=handler)
        self.assertEqual(handler.batches, [])
        self.assertEqual(len(result.calls), 1)

    def test_repeated_page_is_not_passed_to_handler(self) -> None:
        handler = Collector()
        result = traverse_activities(SyntheticGarminBackend("repeat"), on_page=handler)
        self.assertEqual([batch.page for batch in handler.batches], [1])
        self.assertEqual(len(result.activities), 20)
        self.assertEqual(result.duplicates_skipped, 20)

    def test_failed_page_is_not_passed_to_handler(self) -> None:
        handler = Collector()
        source = DictSource({0: _records(*range(1, 21)), 20: OSError("synthetic boom")})
        result = traverse_activities(source, on_page=handler)
        self.assertEqual([batch.page for batch in handler.batches], [1])
        self.assertEqual([diagnostic.code for diagnostic in result.diagnostics], ["SOURCE_ERROR"])

    def test_result_is_the_same_with_and_without_handler(self) -> None:
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                plain = traverse_activities(SyntheticGarminBackend(scenario))
                streamed = traverse_activities(SyntheticGarminBackend(scenario), on_page=Collector())
                self.assertEqual(streamed.to_dict(), plain.to_dict())


class HandlerFailureTests(unittest.TestCase):
    def test_handler_exception_stops_traversal_and_reaches_caller(self) -> None:
        log: list[str] = []
        boom = RuntimeError("synthetic storage failure")
        seen: list[int] = []

        def handler(batch: PageBatch) -> None:
            log.append(f"page:{batch.page}")
            seen.append(batch.page)
            if batch.page == 2:
                raise boom

        with self.assertRaises(RuntimeError) as ctx:
            traverse_activities(LoggedSource(SyntheticGarminBackend("multipage"), log), on_page=handler)
        self.assertIs(ctx.exception, boom)
        self.assertEqual(seen, [1, 2])
        self.assertEqual(log, ["fetch:0", "page:1", "fetch:20", "page:2"])

    def test_handler_exception_on_first_page_requests_nothing_more(self) -> None:
        boom = ValueError("synthetic handler failure")
        source = DictSource({0: _records(1), 1: []})

        def handler(batch: PageBatch) -> None:
            raise boom

        with self.assertRaises(ValueError) as ctx:
            traverse_activities(source, on_page=handler)
        self.assertIs(ctx.exception, boom)
        self.assertEqual(source.calls, [(0, 20)])


class PageBatchTests(unittest.TestCase):
    def test_batch_fields_of_clean_pages(self) -> None:
        handler = Collector()
        traverse_activities(SyntheticGarminBackend("multipage"), on_page=handler)
        first, second, third = handler.batches
        self.assertEqual((first.page, first.start, first.limit, first.received), (1, 0, 20, 20))
        self.assertIsInstance(first.activities, tuple)
        self.assertEqual([activity.external_id for activity in first.activities[:2]], ["910000000000", "910000000001"])
        self.assertEqual((first.duplicates_skipped, first.records_skipped, first.diagnostics), (0, 0, ()))
        self.assertEqual((first.records_received, first.next_offset), (20, 20))
        self.assertEqual(
            (second.page, second.start, second.received, second.records_received, second.next_offset),
            (2, 20, 20, 40, 40),
        )
        self.assertEqual(
            (third.received, len(third.activities), third.records_received, third.next_offset),
            (5, 5, 45, 45),
        )

    def test_batch_carries_duplicates_and_page_diagnostics(self) -> None:
        handler = Collector()
        result = traverse_activities(SyntheticGarminBackend("overlap"), on_page=handler)
        second = handler.batches[1]
        self.assertEqual(
            (second.start, second.received, len(second.activities), second.duplicates_skipped),
            (20, 7, 5, 2),
        )
        self.assertEqual([diagnostic.code for diagnostic in second.diagnostics], ["OVERLAPPING_PAGE"])
        self.assertEqual([activity for batch in handler.batches for activity in batch.activities], result.activities)

    def test_batch_counts_records_skipped_with_diagnostics(self) -> None:
        page = [
            *_records(1, 2),
            dict(load_fixture_page()[4], activityId=3),
            {"activityId": "abc", "startTimeGmt": "2026-12-14T04:30:00.0"},
            "not-an-object",
            dict(load_fixture_page()[0], activityId=4, distance=-1),
        ]
        handler = Collector()
        result = traverse_activities(DictSource({0: page, 6: []}), on_page=handler)
        (batch,) = handler.batches
        self.assertEqual([activity.external_id for activity in batch.activities], ["1", "2", "4"])
        self.assertEqual((batch.received, batch.duplicates_skipped, batch.records_skipped), (6, 0, 3))
        self.assertEqual(
            [diagnostic.code for diagnostic in batch.diagnostics],
            ["MISSING_UTC_TIME", "INVALID_ACTIVITY_ID", "INVALID_RECORD", "INVALID_METRIC"],
        )
        self.assertEqual((batch.records_received, batch.next_offset), (6, 6))
        self.assertTrue(result.partial)
        self.assertFalse(result.coverage_confirmed)


class InPageDuplicateTests(unittest.TestCase):
    def test_duplicate_id_inside_page_is_passed_and_kept_once(self) -> None:
        handler = Collector()
        result = traverse_activities(DictSource({0: _records(1, 2, 1, 3, 2, 1), 6: []}), on_page=handler)
        (batch,) = handler.batches
        self.assertEqual([activity.external_id for activity in batch.activities], ["1", "2", "3"])
        self.assertEqual([activity.external_id for activity in result.activities], ["1", "2", "3"])
        self.assertEqual((batch.received, batch.duplicates_skipped, batch.records_skipped), (6, 3, 0))
        self.assertEqual((result.records_received, result.duplicates_skipped, result.next_offset), (6, 3, 6))
        self.assertEqual(result.diagnostics, [])
        self.assertFalse(result.partial)
        self.assertTrue(result.coverage_confirmed)

    def test_first_occurrence_wins_even_when_it_is_skipped(self) -> None:
        page = [dict(load_fixture_page()[4], activityId=7), *_records(7)]
        result = traverse_activities(DictSource({0: page, 2: []}))
        self.assertEqual(result.activities, [])
        self.assertEqual(result.duplicates_skipped, 1)
        self.assertEqual([diagnostic.code for diagnostic in result.diagnostics], ["MISSING_UTC_TIME"])
        self.assertFalse(result.coverage_confirmed)

    def test_duplicates_against_earlier_pages_still_mark_partial(self) -> None:
        source = DictSource({0: _records(1, 2, 3), 3: _records(3, 4, 4), 6: []})
        handler = Collector()
        result = traverse_activities(source, on_page=handler)
        self.assertEqual([activity.external_id for activity in result.activities], ["1", "2", "3", "4"])
        self.assertEqual(result.duplicates_skipped, 2)
        self.assertEqual(handler.batches[1].duplicates_skipped, 2)
        self.assertEqual([diagnostic.code for diagnostic in result.diagnostics], ["OVERLAPPING_PAGE"])
        self.assertTrue(result.partial)
        self.assertFalse(result.coverage_confirmed)


class StreamInvariantTests(unittest.TestCase):
    def test_stream_check_accepts_real_stream_and_rejects_late_handler(self) -> None:
        log: list[str] = []
        handler = Collector(log)
        result = traverse_activities(LoggedSource(SyntheticGarminBackend("multipage"), log), on_page=handler)
        self.assertEqual(check_stream(result, handler.batches, log), [])
        late_handler = ["fetch:0", "fetch:20", "fetch:40", "fetch:45", "page:1", "page:2", "page:3"]
        self.assertTrue(check_stream(result, handler.batches, late_handler))

    def test_stream_check_rejects_wrong_counters_and_truncated_stream(self) -> None:
        handler = Collector()
        result = traverse_activities(SyntheticGarminBackend("multipage"), on_page=handler)
        first, second, third = handler.batches
        self.assertTrue(check_stream(result, [first, replace(second, records_received=20), third], handler.log))
        self.assertTrue(check_stream(result, [first], handler.log))


if __name__ == "__main__":
    unittest.main()
