"""Перевод диагностик обхода в формат контракта источников."""

import unittest

from packages.integrations.models import Diagnostic, PageBatch, TraversalResult
from packages.sync.diagnostics import completion_diagnostics, merge_diagnostics, page_diagnostics


def batch(**overrides: object) -> PageBatch:
    values: dict[str, object] = {
        "page": 2,
        "start": 20,
        "limit": 20,
        "received": 20,
        "activities": (),
        "duplicates_skipped": 0,
        "records_skipped": 0,
        "diagnostics": (),
        "records_received": 40,
        "next_offset": 40,
        "overlap_skipped": 0,
    }
    values.update(overrides)
    return PageBatch(**values)  # type: ignore[arg-type]


class PageDiagnosticsTests(unittest.TestCase):
    def test_in_page_duplicate_does_not_cancel_coverage_and_counts_once(self) -> None:
        self.assertEqual(
            page_diagnostics(batch(duplicates_skipped=2)),
            [{"code": "duplicate_record", "page": 2, "count": 2}],
        )

    def test_overlap_and_in_page_duplicates_are_separated(self) -> None:
        items = batch(
            duplicates_skipped=4,
            overlap_skipped=3,
            diagnostics=(Diagnostic("OVERLAPPING_PAGE", "overlap", page=2),),
        )
        self.assertEqual(
            page_diagnostics(items),
            [
                {"code": "page_overlap", "page": 2, "count": 3},
                {"code": "duplicate_record", "page": 2, "count": 1},
            ],
        )

    def test_invalid_metric_counts_affected_records_not_fields(self) -> None:
        items = batch(
            diagnostics=(
                Diagnostic("INVALID_METRIC", "distance", page=2, external_id="900000000001", field="distance"),
                Diagnostic("INVALID_METRIC", "duration", page=2, external_id="900000000001", field="duration"),
                Diagnostic("INVALID_METRIC", "distance", page=2, external_id="900000000002", field="distance"),
            )
        )
        self.assertEqual(
            page_diagnostics(items),
            [{"code": "invalid_metric", "page": 2, "count": 2}],
        )

    def test_skipped_records_map_to_invalid_record(self) -> None:
        items = batch(
            records_skipped=2,
            diagnostics=(
                Diagnostic("MISSING_UTC_TIME", "no time", page=2, external_id="900000000001"),
                Diagnostic("INVALID_ACTIVITY_ID", "no id", page=2),
            ),
        )
        self.assertEqual(
            page_diagnostics(items),
            [{"code": "invalid_record", "page": 2, "count": 2}],
        )


class CompletionDiagnosticsTests(unittest.TestCase):
    def test_repeated_page_reports_unrecorded_received(self) -> None:
        result = TraversalResult(
            records_received=40,
            diagnostics=[Diagnostic("REPEATED_PAGE", "repeat", page=2)],
        )
        extra, error_code, unrecorded = completion_diagnostics(result, recorded_received=20)
        self.assertEqual(extra, [{"code": "page_repeated", "page": 2, "count": 20}])
        self.assertIsNone(error_code)
        self.assertEqual(unrecorded, 20)

    def test_page_limit_has_no_count(self) -> None:
        result = TraversalResult(
            diagnostics=[Diagnostic("PAGE_LIMIT_REACHED", "limit", page=20)],
        )
        extra, error_code, unrecorded = completion_diagnostics(result, recorded_received=400)
        self.assertEqual(extra, [{"code": "page_limit_reached", "page": 20}])
        self.assertIsNone(error_code)
        self.assertEqual(unrecorded, 0)

    def test_source_error_becomes_error_code_without_diagnostic_text(self) -> None:
        result = TraversalResult(
            diagnostics=[Diagnostic("SOURCE_ERROR", "provider raw text", category="timeout", page=3)],
        )
        extra, error_code, unrecorded = completion_diagnostics(result, recorded_received=40)
        self.assertEqual(extra, [])
        self.assertEqual(error_code, "timeout")
        self.assertEqual(unrecorded, 0)

    def test_merge_keeps_contract_order(self) -> None:
        merged = merge_diagnostics(
            [[{"code": "invalid_metric", "page": 5, "count": 2}]],
            [{"code": "page_limit_reached", "page": 20}, {"code": "duplicate_record", "page": 5, "count": 1}],
        )
        self.assertEqual(
            [item["code"] for item in merged],
            ["duplicate_record", "invalid_metric", "page_limit_reached"],
        )


if __name__ == "__main__":
    unittest.main()
