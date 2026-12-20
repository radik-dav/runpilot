"""Оркестрация импорта на настоящей PostgreSQL и синтетическом Garmin MCP stdio-сервере."""

import threading
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from packages.integrations.models import NormalizedActivity
from packages.storage.errors import SourceNotActive
from packages.storage.tests.support import BASE_MOMENT, count
from packages.sync.errors import ConnectorNotConfigured
from packages.sync.service import SyncService
from packages.sync.tests.support import SyncServiceTestCase, synthetic_command


class ControlledClient:
    """Управляемый источник для проверки повторного запуска, отключения и удаления посреди чтения."""

    gate = threading.Event()
    first_page_written = threading.Event()
    calls: list[tuple[int, int]] = []
    distance_m: Decimal | None = Decimal("10000.00")
    captured_env: dict[str, str] | None = None

    @classmethod
    def reset(cls) -> None:
        cls.gate = threading.Event()
        cls.first_page_written = threading.Event()
        cls.calls = []
        cls.distance_m = Decimal("10000.00")
        cls.captured_env = None

    def __init__(self, command: list[str], *, timeout: float, env: dict[str, str]) -> None:
        ControlledClient.captured_env = env

    def __enter__(self) -> "ControlledClient":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def get_activities(self, start: int, limit: int) -> list[dict[str, Any]]:
        ControlledClient.calls.append((start, limit))
        if start == 0:
            record = NormalizedActivity(
                external_id="900000000001",
                started_at=BASE_MOMENT,
                sport="run",
                distance_m=ControlledClient.distance_m,
                duration_s=Decimal("3000.00"),
            )
            ControlledClient.first_page_written.set()
            return [{
                "activityId": int(record.external_id),
                "startTimeGmt": record.started_at.isoformat(),
                "activityType": {"typeKey": "running"},
                "distance": float(record.distance_m) if record.distance_m is not None else None,
                "duration": 3000.0,
            }]
        ControlledClient.gate.wait(timeout=10)
        return []


class SyncServiceTests(SyncServiceTestCase):
    def test_start_without_command_does_not_touch_storage(self) -> None:
        service = SyncService(self.repo, command=None, environ={})
        with self.assertRaises(ConnectorNotConfigured):
            service.start()
        self.assertEqual(count(self.database, "sources"), 0)
        self.assertEqual(count(self.database, "syncs"), 0)

    def test_complete_multipage_import_confirms_coverage(self) -> None:
        service = self.make_service("multipage")
        sync = service.start()
        self.wait_done(service, sync.id)

        finished = self.repo.get_sync(sync.id)
        assert finished is not None
        self.assertEqual(finished.state, "complete")
        self.assertEqual(finished.finished_at.tzinfo, timezone.utc)
        self.assertEqual((finished.records_received, finished.records_saved, finished.offset_count), (45, 45, 45))
        self.assertTrue(finished.coverage_confirmed)
        self.assertEqual(finished.covered_from, datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(finished.covered_until, sync.started_at)
        self.assertEqual((finished.error_code, finished.diagnostics), (None, []))
        self.assertEqual(count(self.database, "activities"), 45)

        source = self.repo.get_source(sync.source_id)
        assert source is not None
        self.assertEqual(source.last_success_at, finished.finished_at)

    def test_repeat_after_complete_creates_new_sync_without_duplicates(self) -> None:
        service = self.make_service("main")
        first = service.start()
        self.wait_done(service, first.id)
        first_done = self.repo.get_sync(first.id)
        assert first_done is not None
        # Запись 900000000005 без startTimeGmt сохраняется по зоне профиля Europe/Moscow.
        self.assertEqual(first_done.state, "partial")
        self.assertEqual(first_done.diagnostics, [{"code": "local_time_assumed", "page": 1, "count": 1}])
        before_rows = self.repo.activities_in_window(
            first.source_id, starts_at=BASE_MOMENT, ends_at=BASE_MOMENT.replace(year=2027)
        )
        before = next(row for row in before_rows if row.external_id == "900000000001")

        second = service.start()
        self.assertNotEqual(second.id, first.id)
        self.wait_done(service, second.id)

        self.assertEqual(count(self.database, "activities"), 8)
        after_rows = self.repo.activities_in_window(
            first.source_id, starts_at=BASE_MOMENT, ends_at=BASE_MOMENT.replace(year=2027)
        )
        after = next(row for row in after_rows if row.external_id == "900000000001")
        self.assertEqual(after.id, before.id)

    def test_changed_distance_keeps_local_id(self) -> None:
        ControlledClient.reset()
        ControlledClient.gate.set()
        service = SyncService(self.repo, command=["controlled"], client_factory=ControlledClient)
        self.services.append(service)

        first = service.start()
        self.wait_done(service, first.id)
        [before] = self.repo.activities_in_window(
            first.source_id, starts_at=BASE_MOMENT, ends_at=BASE_MOMENT.replace(year=2027)
        )

        ControlledClient.distance_m = Decimal("12345.67")
        second = service.start()
        self.wait_done(service, second.id)
        [after] = self.repo.activities_in_window(
            first.source_id, starts_at=BASE_MOMENT, ends_at=BASE_MOMENT.replace(year=2027)
        )
        self.assertEqual(after.id, before.id)
        self.assertEqual(after.distance_m, Decimal("12345.67"))

    def test_reimport_with_gmt_refines_started_at_and_keeps_local_id(self) -> None:
        class LocalThenGmtClient:
            with_gmt = False

            def __init__(self, *args: object, **kwargs: object) -> None:
                pass

            def __enter__(self) -> "LocalThenGmtClient":
                return self

            def __exit__(self, *exc: object) -> None:
                return None

            def get_activities(self, start: int, limit: int) -> list[dict[str, Any]]:
                if start:
                    return []
                record: dict[str, Any] = {
                    "activityId": 930000000001,
                    "activityType": {"typeKey": "running"},
                    "distance": 5000.0,
                    "duration": 1500.0,
                }
                if LocalThenGmtClient.with_gmt:
                    record["startTimeGmt"] = "2026-12-17T07:00:00Z"
                else:
                    record["startTimeLocal"] = "2026-12-17T09:00:00"
                return [record]

        service = SyncService(self.repo, command=["local-time"], client_factory=LocalThenGmtClient)
        self.services.append(service)

        first = service.start()
        self.wait_done(service, first.id)
        first_done = self.repo.get_sync(first.id)
        assert first_done is not None
        self.assertEqual(first_done.state, "partial")
        self.assertEqual(first_done.diagnostics, [{"code": "local_time_assumed", "page": 1, "count": 1}])
        [before] = self.repo.activities_in_window(
            first.source_id, starts_at=BASE_MOMENT, ends_at=BASE_MOMENT.replace(year=2027)
        )
        self.assertEqual(before.started_at, datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc))

        LocalThenGmtClient.with_gmt = True
        second = service.start()
        self.wait_done(service, second.id)
        second_done = self.repo.get_sync(second.id)
        assert second_done is not None
        self.assertEqual(second_done.state, "complete")
        self.assertEqual(second_done.diagnostics, [])
        [after] = self.repo.activities_in_window(
            second.source_id, starts_at=BASE_MOMENT, ends_at=BASE_MOMENT.replace(year=2027)
        )
        self.assertEqual(after.id, before.id)
        self.assertEqual(after.started_at, datetime(2026, 12, 17, 7, 0, tzinfo=timezone.utc))

    def test_partial_page_limit_confirms_coverage(self) -> None:
        class LongHistoryClient:
            def __init__(self, *args: object, **kwargs: object) -> None:
                pass

            def __enter__(self) -> "LongHistoryClient":
                return self

            def __exit__(self, *exc: object) -> None:
                return None

            def get_activities(self, start: int, limit: int) -> list[dict[str, Any]]:
                return [
                    {
                        "activityId": 920000000000 + start + index,
                        "startTimeGmt": f"2026-12-{1 + (start + index) // 24:02d}T{(start + index) % 24:02d}:00:00Z",
                        "activityType": {"typeKey": "running"},
                        "distance": 5000.0,
                        "duration": 1500.0,
                    }
                    for index in range(limit)
                ]

        service = SyncService(self.repo, command=["long"], client_factory=LongHistoryClient)
        self.services.append(service)
        sync = service.start()
        self.wait_done(service, sync.id)

        finished = self.repo.get_sync(sync.id)
        assert finished is not None
        self.assertEqual(finished.state, "partial")
        self.assertEqual((finished.records_received, finished.records_saved), (400, 400))
        self.assertTrue(finished.coverage_confirmed)
        self.assertEqual(finished.diagnostics, [{"code": "page_limit_reached", "page": 20}])

    def test_partial_in_page_duplicate_keeps_coverage(self) -> None:
        service = self.make_service("duplicate")
        sync = service.start()
        self.wait_done(service, sync.id)

        finished = self.repo.get_sync(sync.id)
        assert finished is not None
        self.assertEqual(finished.state, "partial")
        self.assertEqual((finished.records_received, finished.records_saved, finished.in_page_duplicates), (60, 59, 1))
        self.assertTrue(finished.coverage_confirmed)
        self.assertEqual(finished.diagnostics, [{"code": "duplicate_record", "page": 1, "count": 1}])

    def test_partial_overlap_withdraws_coverage(self) -> None:
        service = self.make_service("overlap")
        sync = service.start()
        self.wait_done(service, sync.id)

        finished = self.repo.get_sync(sync.id)
        assert finished is not None
        self.assertEqual(finished.state, "partial")
        self.assertEqual((finished.records_received, finished.records_saved, finished.duplicates_skipped), (60, 58, 2))
        self.assertFalse(finished.coverage_confirmed)
        self.assertEqual(self.repo.confirmed_coverage(sync.source_id), [])
        self.assertEqual(finished.diagnostics, [{"code": "page_overlap", "page": 2, "count": 2}])

    def test_partial_repeated_page_counts_received_and_withdraws_coverage(self) -> None:
        service = self.make_service("repeat")
        sync = service.start()
        self.wait_done(service, sync.id)

        finished = self.repo.get_sync(sync.id)
        assert finished is not None
        self.assertEqual(finished.state, "partial")
        self.assertEqual(
            (finished.offset_count, finished.records_received, finished.records_saved, finished.duplicates_skipped),
            (40, 40, 20, 20),
        )
        self.assertFalse(finished.coverage_confirmed)
        self.assertEqual(finished.diagnostics, [{"code": "page_repeated", "page": 2, "count": 20}])

    def test_failed_scenarios_expose_category_and_keep_clean_pages(self) -> None:
        cases = {
            "auth_error": ("auth_error", 40),
            "timeout": ("timeout", 20),
            "failure": ("rate_limited", 20),
            "protocol_error": ("protocol_error", 20),
        }
        for scenario, (category, saved) in cases.items():
            with self.subTest(scenario=scenario):
                self.database.reset()
                service = self.make_service(scenario)
                sync = service.start()
                self.wait_done(service, sync.id)

                finished = self.repo.get_sync(sync.id)
                assert finished is not None
                self.assertEqual(finished.state, "failed")
                self.assertEqual(finished.error_code, category)
                self.assertEqual(finished.records_saved, saved)
                self.assertTrue(finished.coverage_confirmed)
                self.assertEqual(finished.diagnostics, [])
                source = self.repo.get_source(sync.source_id)
                assert source is not None
                self.assertIsNone(source.last_success_at)

    def test_failed_after_success_keeps_last_success_time(self) -> None:
        ok_service = self.make_service("multipage")
        first = ok_service.start()
        self.wait_done(ok_service, first.id)
        ok_source = self.repo.get_source(first.source_id)
        assert ok_source is not None and ok_source.last_success_at is not None

        fail_service = self.make_service("auth_error")
        second = fail_service.start()
        self.wait_done(fail_service, second.id)
        source = self.repo.get_source(first.source_id)
        assert source is not None
        self.assertEqual(source.last_success_at, ok_source.last_success_at)
        # Сбойный импорт повторно прочитал первые 40 из 45 занятий: дублей нет.
        self.assertEqual(count(self.database, "activities"), 45)

    def test_repeat_while_running_returns_same_sync(self) -> None:
        ControlledClient.reset()
        service = SyncService(self.repo, command=["controlled"], client_factory=ControlledClient)
        self.services.append(service)

        first = service.start()
        self.assertTrue(ControlledClient.first_page_written.wait(timeout=5))
        second = service.start()
        self.assertEqual(second.id, first.id)
        self.assertEqual(count(self.database, "syncs"), 1)

        ControlledClient.gate.set()
        self.wait_done(service, first.id)
        self.assertEqual(ControlledClient.calls, [(0, 20), (1, 20)])

    def test_disconnect_interrupts_running_sync_and_keeps_history(self) -> None:
        ControlledClient.reset()
        service = SyncService(self.repo, command=["controlled"], client_factory=ControlledClient)
        self.services.append(service)

        sync = service.start()
        self.assertTrue(ControlledClient.first_page_written.wait(timeout=5))
        ControlledClient.gate.set()
        self.assertTrue(service.disconnect(sync.source_id))
        self.wait_done(service, sync.id)

        interrupted = self.repo.get_sync(sync.id)
        assert interrupted is not None
        self.assertEqual((interrupted.state, interrupted.error_code), ("interrupted", "source_disconnected"))
        self.assertEqual(interrupted.records_saved, 1)
        source = self.repo.get_source(sync.source_id)
        assert source is not None
        self.assertEqual(source.state, "disconnected")
        self.assertEqual(count(self.database, "activities"), 1)
        with self.assertRaises(SourceNotActive):
            service.start()

    def test_disconnect_on_last_page_keeps_interrupted_state(self) -> None:
        ControlledClient.reset()
        ControlledClient.gate.set()
        service: SyncService

        class DisconnectOnEmptyClient(ControlledClient):
            def get_activities(self, start: int, limit: int) -> list[dict[str, Any]]:
                if start > 0:
                    service.disconnect(self_source_id)
                return super().get_activities(start, limit)

        service = SyncService(self.repo, command=["controlled"], client_factory=DisconnectOnEmptyClient)
        self.services.append(service)
        sync = service.start()
        self_source_id = sync.source_id
        self.wait_done(service, sync.id)

        finished = self.repo.get_sync(sync.id)
        assert finished is not None
        self.assertEqual((finished.state, finished.error_code), ("interrupted", "source_disconnected"))
        self.assertEqual(finished.records_saved, 1)

    def test_delete_removes_source_syncs_and_activities(self) -> None:
        service = self.make_service("main")
        sync = service.start()
        self.wait_done(service, sync.id)

        self.assertTrue(service.delete(sync.source_id))
        self.assertIsNone(self.repo.get_source(sync.source_id))
        self.assertIsNone(self.repo.get_sync(sync.id))
        self.assertEqual(count(self.database, "activities"), 0)
        self.assertFalse(service.delete(sync.source_id))

    def test_recover_marks_running_interrupted_after_restart(self) -> None:
        source = self.repo.get_or_create_source("garmin")
        stale, _ = self.repo.start_sync(source.id)

        restarted = self.make_service("multipage")
        self.assertEqual(restarted.recover(), 1)
        recovered = self.repo.get_sync(stale.id)
        assert recovered is not None
        self.assertEqual((recovered.state, recovered.error_code), ("interrupted", "process_restarted"))

        fresh = restarted.start()
        self.assertNotEqual(fresh.id, stale.id)
        self.wait_done(restarted, fresh.id)

    def test_connector_receives_minimal_environment(self) -> None:
        ControlledClient.reset()
        ControlledClient.gate.set()
        environ = {
            "PATH": "/usr/bin:/bin",
            "GARMIN_MCP_BIN": "/opt/synthetic",
            "RUNPILOT_DB_URL": self.database.url,
            "RUNPILOT_GARMIN_MCP_COMMAND": "controlled",
        }
        service = SyncService(
            self.repo, command=["controlled"], environ=environ, client_factory=ControlledClient
        )
        self.services.append(service)
        sync = service.start()
        self.wait_done(service, sync.id)
        self.assertEqual(ControlledClient.captured_env, {"PATH": "/usr/bin:/bin", "GARMIN_MCP_BIN": "/opt/synthetic"})


if __name__ == "__main__":
    unittest.main()
