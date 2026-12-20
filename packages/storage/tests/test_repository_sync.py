"""Репозиторий: запуск импорта, страница и прогресс одной транзакцией, покрытие, завершение, чтение."""

import threading
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg

from packages.storage import (
    LOCAL_USER_ID,
    Activity,
    CoverageInterval,
    Repository,
    StorageValidationError,
    SyncNotRunning,
)
from packages.storage.tests.support import BASE_MOMENT, RepositoryTestCase, record, started_sync

OLDER = BASE_MOMENT - timedelta(days=40)
DAY = timedelta(days=1)
UTC_MIN = datetime(2000, 1, 1, tzinfo=timezone.utc)
UTC_MAX = datetime(2100, 1, 1, tzinfo=timezone.utc)


class SyncStartTests(RepositoryTestCase):
    def test_first_start_creates_running_import(self) -> None:
        source = self.repo.get_or_create_source("garmin")
        before = datetime.now(timezone.utc)
        sync, started = self.repo.start_sync(source.id)
        after = datetime.now(timezone.utc)
        self.assertTrue(started)
        self.assertEqual((sync.source_id, sync.state, sync.finished_at), (source.id, "running", None))
        self.assertLessEqual(before, sync.started_at)
        self.assertLessEqual(sync.started_at, after)
        self.assertEqual(sync.started_at.tzinfo, timezone.utc)
        self.assertEqual(sync.covered_until, sync.started_at)
        self.assertIsNone(sync.covered_from)
        self.assertFalse(sync.coverage_confirmed)
        counters = (
            sync.offset_count,
            sync.records_received,
            sync.records_saved,
            sync.duplicates_skipped,
            sync.records_skipped,
        )
        self.assertEqual(counters, (0, 0, 0, 0, 0))
        self.assertEqual((sync.error_code, sync.diagnostics), (None, []))
        self.assertEqual(self.repo.get_sync(sync.id), sync)

    def test_repeated_start_returns_running_import(self) -> None:
        source, sync = started_sync(self.repo)
        again, started = self.repo.start_sync(source.id)
        self.assertFalse(started)
        self.assertEqual(again, sync)
        self.assertRows("syncs", 1)

    def test_new_import_starts_after_previous_is_finished(self) -> None:
        source, first = started_sync(self.repo)
        self.repo.finish_sync(first.id, state="complete")
        second, started = self.repo.start_sync(source.id)
        self.assertTrue(started)
        self.assertNotEqual(second.id, first.id)
        self.assertRows("syncs", 2)

    def test_database_rejects_second_running_import(self) -> None:
        source, _ = started_sync(self.repo)
        with self.database.open() as conn:
            with self.assertRaises(psycopg.errors.UniqueViolation) as caught:
                conn.execute(
                    "INSERT INTO syncs (user_id, source_id, state, started_at) VALUES (%s, %s, 'running', now())",
                    (LOCAL_USER_ID, source.id),
                )
        self.assertEqual(caught.exception.diag.constraint_name, "syncs_one_running_idx")
        self.assertRows("syncs", 1)

    def test_concurrent_sessions_start_a_single_import(self) -> None:
        source = self.repo.get_or_create_source("garmin")
        sessions = 4
        barrier = threading.Barrier(sessions)
        outcomes: list[tuple[UUID, bool]] = []
        failures: list[Exception] = []
        lock = threading.Lock()

        def session() -> None:
            try:
                repository = Repository(self.database.url)
                barrier.wait(timeout=10)
                sync, started = repository.start_sync(source.id)
                with lock:
                    outcomes.append((sync.id, started))
            except Exception as exc:
                with lock:
                    failures.append(exc)

        threads = [threading.Thread(target=session) for _ in range(sessions)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        self.assertEqual(failures, [])
        self.assertEqual(sorted(started for _, started in outcomes), [False, False, False, True])
        self.assertEqual(len({sync_id for sync_id, _ in outcomes}), 1)
        self.assertRows("syncs", 1)


class SyncPageTests(RepositoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.source, self.sync = started_sync(self.repo)

    def stored(self) -> list[Activity]:
        return self.repo.activities_in_window(self.source.id, starts_at=UTC_MIN, ends_at=UTC_MAX)

    def test_page_writes_activities_and_progress_together(self) -> None:
        newer = BASE_MOMENT + timedelta(hours=2)
        page = [record(1, started_at=newer, sport="bike"), record(2, distance_m=None, duration_s=Decimal("4500.50"))]

        progress = self.repo.write_page(
            self.sync.id, activities=page, received=4, duplicates_skipped=1, records_skipped=1
        )

        counters = (
            progress.offset_count,
            progress.records_received,
            progress.records_saved,
            progress.duplicates_skipped,
            progress.records_skipped,
        )
        self.assertEqual(counters, (4, 4, 2, 1, 1))
        self.assertEqual(progress.state, "running")
        self.assertEqual(progress.covered_from, BASE_MOMENT)
        self.assertFalse(progress.coverage_confirmed)
        stored = self.stored()
        self.assertEqual([activity.external_id for activity in stored], [page[1].external_id, page[0].external_id])
        older, newer_stored = stored
        self.assertIsNone(older.distance_m)
        self.assertEqual(older.duration_s, Decimal("4500.50"))
        self.assertEqual(
            (newer_stored.started_at, newer_stored.sport, newer_stored.distance_m, newer_stored.duration_s),
            (newer, "bike", Decimal("10000.00"), Decimal("3000.00")),
        )
        for activity in stored:
            self.assertIsInstance(activity.id, UUID)
            self.assertEqual(activity.source_id, self.source.id)
            self.assertEqual((activity.created_at.tzinfo, activity.updated_at), (timezone.utc, activity.created_at))

    def test_invalid_record_leaves_no_activities_and_no_progress(self) -> None:
        with self.assertRaises(StorageValidationError):
            self.repo.write_page(self.sync.id, activities=[record(1), record(2, sport="swim")], received=2)
        self.assertRows("activities", 0)
        self.assertEqual(self.repo.get_sync(self.sync.id), self.sync)

    def test_database_error_in_the_middle_of_a_page_rolls_back_everything(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(9)], received=1)
        before = self.repo.get_sync(self.sync.id)
        with self.database.open() as conn:
            conn.execute(
                "CREATE FUNCTION reject_two() RETURNS trigger LANGUAGE plpgsql AS $$ "
                "BEGIN IF NEW.external_id = TG_ARGV[0] THEN "
                "RAISE check_violation USING MESSAGE = 'rejected'; END IF; "
                "RETURN NEW; END $$"
            )
            conn.execute(
                psycopg.sql.SQL(
                    "CREATE TRIGGER reject_two BEFORE INSERT OR UPDATE ON activities "
                    "FOR EACH ROW EXECUTE FUNCTION reject_two({})"
                ).format(psycopg.sql.Literal(record(2).external_id))
            )

        try:
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.repo.write_page(self.sync.id, activities=[record(1), record(2), record(3)], received=3)
        finally:
            with self.database.open() as conn:
                conn.execute("DROP TRIGGER reject_two ON activities")
                conn.execute("DROP FUNCTION reject_two()")

        self.assertEqual([activity.external_id for activity in self.stored()], [record(9).external_id])
        self.assertEqual(self.repo.get_sync(self.sync.id), before)
        self.repo.write_page(self.sync.id, activities=[record(1), record(3)], received=2)
        self.assertRows("activities", 3)

    def test_same_page_twice_keeps_record_count(self) -> None:
        page = [record(1), record(2)]
        self.repo.write_page(self.sync.id, activities=page, received=2)
        first = self.stored()
        self.repo.write_page(self.sync.id, activities=list(reversed(page)), received=2)
        self.assertEqual(self.stored(), first)
        self.assertRows("activities", 2)

    def test_changed_distance_updates_field_and_keeps_id(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(1)], received=1)
        [first] = self.stored()
        self.repo.write_page(
            self.sync.id,
            activities=[record(1, distance_m=Decimal("12345.67"), duration_s=None)],
            received=1,
        )
        [updated] = self.stored()
        self.assertEqual(updated.id, first.id)
        self.assertEqual((updated.distance_m, updated.duration_s), (Decimal("12345.67"), None))
        self.assertEqual(updated.created_at, first.created_at)
        self.assertGreater(updated.updated_at, first.updated_at)

    def test_metric_scale_is_two_decimals(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(1, distance_m=Decimal("12000.004"))], received=1)
        self.assertEqual(self.stored()[0].distance_m, Decimal("12000.00"))

    def test_activity_missing_from_later_page_is_kept(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(1), record(2)], received=1)
        self.repo.write_page(self.sync.id, activities=[record(3)], received=1)
        self.assertEqual(len(self.stored()), 3)

    def test_accepts_normalized_activity_of_integrations_package(self) -> None:
        from packages.integrations.models import NormalizedActivity

        activity = NormalizedActivity(
            external_id="900000000001",
            started_at=BASE_MOMENT,
            sport="bike",
            distance_m=Decimal("42000.00"),
            duration_s=Decimal("5400.00"),
        )
        self.repo.write_page(self.sync.id, activities=[activity], received=1)
        [stored] = self.stored()
        self.assertEqual(
            (stored.external_id, stored.sport, stored.distance_m, stored.duration_s),
            ("900000000001", "bike", Decimal("42000.00"), Decimal("5400.00")),
        )

    def test_page_is_rejected_once_import_is_not_running(self) -> None:
        self.repo.interrupt_after_restart()
        with self.assertRaises(SyncNotRunning):
            self.repo.write_page(self.sync.id, activities=[record(1)], received=1)
        self.assertRows("activities", 0)
        self.assertEqual(self.repo.get_sync(self.sync.id).records_received, 0)


class CoverageTests(RepositoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.source, self.sync = started_sync(self.repo)

    def set_bounds(
        self, sync_id: UUID, covered_from: datetime, covered_until: datetime, *, confirmed: bool = True
    ) -> None:
        with self.database.open() as conn:
            conn.execute(
                "UPDATE syncs SET covered_from = %s, covered_until = %s, coverage_confirmed = %s WHERE id = %s",
                (covered_from, covered_until, confirmed, sync_id),
            )

    def finished_import(self, covered_from: datetime, covered_until: datetime, *, confirmed: bool = True) -> None:
        sync, _ = self.repo.start_sync(self.source.id)
        self.repo.finish_sync(sync.id, state="complete")
        self.set_bounds(sync.id, covered_from, covered_until, confirmed=confirmed)

    def test_clean_pages_confirm_interval_from_oldest_activity_to_start(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(1, started_at=OLDER), record(2)], received=2)
        self.repo.write_page(self.sync.id, activities=[record(3, started_at=BASE_MOMENT - 10 * DAY)], received=1)
        current = self.repo.get_sync(self.sync.id)
        self.assertTrue(current.coverage_confirmed)
        self.assertEqual((current.covered_from, current.covered_until), (OLDER, self.sync.started_at))
        self.assertEqual(self.repo.confirmed_coverage(self.source.id), [CoverageInterval(OLDER, self.sync.started_at)])

    def test_duplicates_withdraw_confirmation_until_the_end(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(1), record(2)], received=3, duplicates_skipped=1)
        self.assertFalse(self.repo.get_sync(self.sync.id).coverage_confirmed)
        self.repo.write_page(self.sync.id, activities=[record(3)], received=1)
        self.assertFalse(self.repo.get_sync(self.sync.id).coverage_confirmed)
        self.assertEqual(self.repo.confirmed_coverage(self.source.id), [])

    def test_skipped_record_withdraws_confirmation(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(1)], received=2, records_skipped=1)
        self.assertFalse(self.repo.get_sync(self.sync.id).coverage_confirmed)
        self.assertEqual(self.repo.confirmed_coverage(self.source.id), [])

    def test_in_page_duplicate_keeps_confirmation(self) -> None:
        current = self.repo.write_page(
            self.sync.id, activities=[record(1), record(2)], received=3, in_page_duplicates=1
        )
        self.assertTrue(current.coverage_confirmed)
        self.assertEqual(current.in_page_duplicates, 1)
        self.assertEqual(self.repo.confirmed_coverage(self.source.id), [CoverageInterval(BASE_MOMENT, self.sync.started_at)])

    def test_confirmation_survives_failure_and_interruption_after_clean_pages(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(1)], received=1)
        self.repo.finish_sync(self.sync.id, state="failed", error_code="source_error")
        self.assertTrue(self.repo.get_sync(self.sync.id).coverage_confirmed)
        self.assertEqual(
            self.repo.confirmed_coverage(self.source.id),
            [CoverageInterval(BASE_MOMENT, self.sync.started_at)],
        )

        second, _ = self.repo.start_sync(self.source.id)
        day_before = BASE_MOMENT - DAY
        self.repo.write_page(second.id, activities=[record(1), record(2, started_at=day_before)], received=2)
        self.repo.interrupt_after_restart()
        self.assertTrue(self.repo.get_sync(second.id).coverage_confirmed)
        self.assertEqual(
            self.repo.confirmed_coverage(self.source.id),
            [CoverageInterval(day_before, self.repo.get_sync(second.id).covered_until)],
        )

    def test_empty_history_confirms_nothing(self) -> None:
        self.repo.finish_sync(self.sync.id, state="complete")
        finished = self.repo.get_sync(self.sync.id)
        self.assertFalse(finished.coverage_confirmed)
        self.assertIsNone(finished.covered_from)
        self.assertEqual(self.repo.confirmed_coverage(self.source.id), [])

    def test_source_coverage_merges_touching_and_overlapping_intervals(self) -> None:
        def day(offset: int) -> datetime:
            return BASE_MOMENT + offset * DAY

        self.finished_import(day(10), day(20))
        self.finished_import(day(0), day(10))
        self.finished_import(day(4), day(7))
        self.assertEqual(self.repo.confirmed_coverage(self.source.id), [CoverageInterval(day(0), day(20))])

    def test_source_coverage_keeps_disjoint_intervals_apart(self) -> None:
        def day(offset: int) -> datetime:
            return BASE_MOMENT + offset * DAY

        self.finished_import(day(8), day(20))
        self.finished_import(day(0), day(5))
        self.assertEqual(
            self.repo.confirmed_coverage(self.source.id),
            [CoverageInterval(day(0), day(5)), CoverageInterval(day(8), day(20))],
        )

    def test_source_coverage_excludes_unconfirmed_and_empty_intervals(self) -> None:
        def day(offset: int) -> datetime:
            return BASE_MOMENT + offset * DAY

        self.finished_import(day(0), day(5))
        self.finished_import(day(6), day(9), confirmed=False)
        self.finished_import(day(11), day(11))
        self.assertEqual(self.repo.confirmed_coverage(self.source.id), [CoverageInterval(day(0), day(5))])


class SyncFinishTests(RepositoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.source, self.sync = started_sync(self.repo)

    def test_complete_sets_success_time(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(1)], received=1)
        self.assertTrue(self.repo.finish_sync(self.sync.id, state="complete"))
        finished = self.repo.get_sync(self.sync.id)
        self.assertEqual((finished.state, finished.error_code), ("complete", None))
        self.assertIsNotNone(finished.finished_at)
        self.assertEqual(self.repo.get_source(self.source.id).last_success_at, finished.finished_at)

    def test_partial_sets_success_time(self) -> None:
        self.repo.finish_sync(self.sync.id, state="partial", diagnostics=[{"code": "page_limit_reached", "page": 20}])
        finished = self.repo.get_sync(self.sync.id)
        self.assertEqual(finished.state, "partial")
        self.assertEqual(finished.diagnostics, [{"code": "page_limit_reached", "page": 20}])
        self.assertEqual(self.repo.get_source(self.source.id).last_success_at, finished.finished_at)

    def test_failed_keeps_previous_success_time(self) -> None:
        self.repo.finish_sync(self.sync.id, state="complete")
        before = self.repo.get_source(self.source.id).last_success_at
        second, _ = self.repo.start_sync(self.source.id)
        self.repo.finish_sync(second.id, state="failed", error_code="auth_error")
        self.assertEqual(self.repo.get_source(self.source.id).last_success_at, before)
        self.assertEqual(self.repo.get_sync(second.id).error_code, "auth_error")

    def test_interrupted_by_restart_keeps_success_time(self) -> None:
        self.repo.finish_sync(self.sync.id, state="complete")
        before = self.repo.get_source(self.source.id).last_success_at
        second, _ = self.repo.start_sync(self.source.id)
        self.repo.interrupt_after_restart()
        self.assertEqual(self.repo.get_source(self.source.id).last_success_at, before)
        self.assertEqual(self.repo.get_sync(second.id).error_code, "process_restarted")

    def test_finish_twice_is_rejected(self) -> None:
        self.assertTrue(self.repo.finish_sync(self.sync.id, state="complete"))
        finished = self.repo.get_sync(self.sync.id)
        self.assertFalse(self.repo.finish_sync(self.sync.id, state="failed", error_code="source_error"))
        self.assertEqual(self.repo.get_sync(self.sync.id), finished)

    def test_restart_marks_running_imports_interrupted(self) -> None:
        first_source, first = self.source, self.sync
        _, second = started_sync(self.repo, "coros")
        _, done = started_sync(self.repo, "strava")
        self.repo.finish_sync(done.id, state="complete")
        finished = self.repo.get_sync(done.id)

        self.assertEqual(self.repo.interrupt_after_restart(), 2)

        for sync_id in (first.id, second.id):
            interrupted = self.repo.get_sync(sync_id)
            self.assertEqual((interrupted.state, interrupted.error_code), ("interrupted", "process_restarted"))
            self.assertIsNotNone(interrupted.finished_at)
        self.assertEqual(self.repo.get_sync(done.id), finished)
        self.assertEqual(self.repo.interrupt_after_restart(), 0)
        new, started = self.repo.start_sync(first_source.id)
        self.assertTrue(started)
        self.assertNotEqual(new.id, first.id)


class ActivityReadTests(RepositoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.source, self.sync = started_sync(self.repo)

    def test_window_is_half_open_and_ordered_by_start(self) -> None:
        start = BASE_MOMENT.replace(day=5)
        page = [
            record(1, started_at=start + timedelta(hours=2)),
            record(2, started_at=start),
            record(3, started_at=start + 2 * DAY),
            record(4, started_at=start - timedelta(microseconds=1)),
        ]
        self.repo.write_page(self.sync.id, activities=page, received=4)
        found = self.repo.activities_in_window(self.source.id, starts_at=start, ends_at=start + DAY)
        self.assertEqual([activity.external_id for activity in found], [page[1].external_id, page[0].external_id])
        self.assertEqual(found[0].started_at.tzinfo, timezone.utc)
        self.assertIsInstance(found[0].id, UUID)

    def test_window_is_scoped_to_the_source(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(1)], received=1)
        _, other_sync = started_sync(self.repo, "coros")
        self.repo.write_page(other_sync.id, activities=[record(2)], received=1)
        found = self.repo.activities_in_window(self.source.id, starts_at=UTC_MIN, ends_at=UTC_MAX)
        self.assertEqual([activity.external_id for activity in found], [record(1).external_id])

    def test_get_activity_returns_none_for_unknown_id(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(1)], received=1)
        [stored] = self.repo.activities_in_window(self.source.id, starts_at=UTC_MIN, ends_at=UTC_MAX)
        self.assertEqual(self.repo.get_activity(stored.id), stored)
        self.assertIsNone(self.repo.get_activity(uuid4()))


class DatabaseGuaranteeTests(RepositoryTestCase):
    """Ограничения базы — последний рубеж, если проверка приложения обойдена."""

    def setUp(self) -> None:
        super().setUp()
        self.source, _ = started_sync(self.repo)

    def insert_activity(self, **columns: object) -> None:
        row: dict[str, object] = {"external_id": "900000000001", "sport": "run", "distance_m": None, "duration_s": None}
        row.update(columns)
        with self.database.open() as conn:
            conn.execute(
                "INSERT INTO activities ("
                "user_id, source_id, external_id, started_at, sport, distance_m, duration_s, created_at, updated_at"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s, now(), now())",
                (
                    LOCAL_USER_ID,
                    self.source.id,
                    row["external_id"],
                    BASE_MOMENT,
                    row["sport"],
                    row["distance_m"],
                    row["duration_s"],
                ),
            )

    def check_violation(self, constraint: str, **columns: object) -> None:
        with self.assertRaises(psycopg.errors.CheckViolation) as caught:
            self.insert_activity(**columns)
        self.assertEqual(caught.exception.diag.constraint_name, constraint)

    def test_negative_metrics_are_rejected(self) -> None:
        self.check_violation("activities_distance_nonnegative", distance_m=-1)
        self.check_violation("activities_duration_nonnegative", duration_s=-0.5)

    def test_unknown_sport_is_rejected(self) -> None:
        self.check_violation("activities_sport", sport="swim")

    def test_unknown_states_are_rejected(self) -> None:
        with self.database.open() as conn:
            with self.assertRaises(psycopg.errors.CheckViolation) as caught:
                conn.execute("UPDATE sources SET state = 'paused' WHERE id = %s", (self.source.id,))
            self.assertEqual(caught.exception.diag.constraint_name, "sources_state")
            with self.assertRaises(psycopg.errors.CheckViolation) as caught:
                conn.execute(
                    "INSERT INTO syncs (user_id, source_id, state, started_at) VALUES (%s, %s, 'done', now())",
                    (LOCAL_USER_ID, self.source.id),
                )
            self.assertEqual(caught.exception.diag.constraint_name, "syncs_state")

    def test_diagnostics_must_be_an_array(self) -> None:
        with self.database.open() as conn:
            with self.assertRaises(psycopg.errors.CheckViolation) as caught:
                conn.execute(
                    "INSERT INTO syncs (user_id, source_id, state, started_at, diagnostics) "
                    "VALUES (%s, %s, 'complete', now(), '{}')",
                    (LOCAL_USER_ID, self.source.id),
                )
        self.assertEqual(caught.exception.diag.constraint_name, "syncs_diagnostics_is_array")


if __name__ == "__main__":
    unittest.main()
