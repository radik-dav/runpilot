"""Репозиторий: локальный пользователь, источники, отключение и каскадное удаление."""

import os
import unittest
from datetime import timedelta, timezone
from unittest.mock import patch
from uuid import UUID, uuid4

from packages.storage import (
    LOCAL_USER_ID,
    CoverageInterval,
    Repository,
    SourceNotActive,
    StorageValidationError,
    SyncNotRunning,
)
from packages.storage.tests.support import (
    BASE_MOMENT,
    RepositoryTestCase,
    count,
    record,
    started_sync,
)

OTHER_USER_ID = UUID("00000000-0000-4000-8000-000000000002")


class LocalUserTests(RepositoryTestCase):
    def test_local_user_is_created_once_with_configured_zone(self) -> None:
        first = self.repo.ensure_local_user()
        second = self.repo.ensure_local_user()
        self.assertEqual(first, second)
        self.assertEqual(first.id, LOCAL_USER_ID)
        self.assertEqual((first.timezone, first.locale), ("Europe/Moscow", "ru"))
        self.assertEqual(first.created_at.tzinfo, timezone.utc)
        self.assertRows("users", 1)

    def test_zone_follows_repository_setting_and_keeps_creation_time(self) -> None:
        first = self.repo.ensure_local_user()
        moved = Repository(self.database.url, timezone="America/New_York").ensure_local_user()
        self.assertEqual(moved.timezone, "America/New_York")
        self.assertEqual(moved.created_at, first.created_at)
        self.assertRows("users", 1)

    def test_from_env_reads_profile_zone(self) -> None:
        environment = {"RUNPILOT_DB_URL": self.database.url, "RUNPILOT_TIMEZONE": "Europe/Berlin"}
        with patch.dict(os.environ, environment, clear=True):
            user = Repository.from_env().ensure_local_user()
        self.assertEqual(user.timezone, "Europe/Berlin")

    def test_unknown_zone_is_rejected_before_touching_database(self) -> None:
        with self.assertRaises(StorageValidationError):
            Repository(self.database.url, timezone="Mars/Olympus")
        self.assertRows("users", 0)

    def test_creating_a_source_creates_the_local_user(self) -> None:
        self.repo.get_or_create_source("garmin")
        self.assertEqual(self.repo.ensure_local_user().id, LOCAL_USER_ID)
        self.assertRows("users", 1)


class SourceTests(RepositoryTestCase):
    def test_get_or_create_is_idempotent(self) -> None:
        first = self.repo.get_or_create_source("garmin")
        second = self.repo.get_or_create_source("garmin")
        self.assertEqual(first, second)
        self.assertEqual((first.state, first.account_ref, first.last_success_at), ("active", "local", None))
        self.assertEqual(first.created_at.tzinfo, timezone.utc)
        self.assertRows("sources", 1)

    def test_disconnected_source_is_returned_without_reactivation(self) -> None:
        source = self.repo.get_or_create_source("garmin")
        self.repo.disconnect_source(source.id)
        again = self.repo.get_or_create_source("garmin")
        self.assertEqual(again.id, source.id)
        self.assertEqual(again.state, "disconnected")
        self.assertRows("sources", 1)

    def test_each_provider_is_a_separate_source(self) -> None:
        garmin = self.repo.get_or_create_source("garmin")
        coros = self.repo.get_or_create_source("coros")
        self.assertNotEqual(garmin.id, coros.id)
        self.assertEqual([source.provider for source in self.repo.list_sources()], ["garmin", "coros"])

    def test_get_source_returns_none_for_unknown_source(self) -> None:
        source = self.repo.get_or_create_source("garmin")
        self.assertEqual(self.repo.get_source(source.id), source)
        self.assertIsNone(self.repo.get_source(uuid4()))

    def test_empty_provider_is_rejected(self) -> None:
        for provider in ("", " ", None):
            with self.subTest(provider=provider), self.assertRaises(StorageValidationError):
                self.repo.get_or_create_source(provider)
        self.assertRows("sources", 0)

    def test_sources_of_another_profile_stay_invisible(self) -> None:
        source = self.repo.get_or_create_source("garmin")
        with self.database.open() as conn:
            conn.execute(
                "INSERT INTO users (id, timezone, locale, created_at) VALUES (%s, 'UTC', 'en', now())",
                (OTHER_USER_ID,),
            )
            conn.execute("UPDATE sources SET user_id = %s WHERE id = %s", (OTHER_USER_ID, source.id))
        self.assertIsNone(self.repo.get_source(source.id))
        self.assertEqual(self.repo.list_sources(), [])
        self.assertFalse(self.repo.delete_source(source.id))

    def test_latest_sync_is_the_most_recently_started(self) -> None:
        source, first = started_sync(self.repo)
        self.repo.finish_sync(first.id, state="complete")
        second, started = self.repo.start_sync(source.id)
        self.assertTrue(started)
        self.assertEqual(self.repo.latest_sync(source.id).id, second.id)
        self.assertIsNone(self.repo.latest_sync(uuid4()))


class SourceControlTests(RepositoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.source, self.sync = started_sync(self.repo)

    def test_disconnect_interrupts_running_import_and_keeps_history(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(1)], received=1)
        self.assertTrue(self.repo.disconnect_source(self.source.id))
        self.assertEqual(self.repo.get_source(self.source.id).state, "disconnected")
        interrupted = self.repo.get_sync(self.sync.id)
        self.assertEqual((interrupted.state, interrupted.error_code), ("interrupted", "source_disconnected"))
        self.assertIsNotNone(interrupted.finished_at)
        self.assertRows("activities", 1)
        self.assertEqual(
            self.repo.confirmed_coverage(self.source.id),
            [CoverageInterval(BASE_MOMENT, self.sync.started_at)],
        )
        self.assertIsNone(self.repo.get_source(self.source.id).last_success_at)

    def test_page_after_disconnect_is_not_written(self) -> None:
        self.repo.disconnect_source(self.source.id)
        with self.assertRaises(SyncNotRunning):
            self.repo.write_page(self.sync.id, activities=[record(2)], received=1)
        self.assertFalse(self.repo.finish_sync(self.sync.id, state="complete"))
        self.assertRows("activities", 0)

    def test_disconnect_of_unknown_source_returns_false(self) -> None:
        self.assertFalse(self.repo.disconnect_source(uuid4()))

    def test_disconnect_is_idempotent(self) -> None:
        self.assertTrue(self.repo.disconnect_source(self.source.id))
        self.assertTrue(self.repo.disconnect_source(self.source.id))
        self.assertEqual(self.repo.get_source(self.source.id).state, "disconnected")

    def test_import_does_not_start_on_disconnected_or_unknown_source(self) -> None:
        self.repo.disconnect_source(self.source.id)
        imports_before = count(self.database, "syncs")
        for source_id in (self.source.id, uuid4()):
            with self.subTest(source_id=source_id), self.assertRaises(SourceNotActive):
                self.repo.start_sync(source_id)
        self.assertRows("syncs", imports_before)

    def test_delete_removes_imports_and_activities_of_the_source_only(self) -> None:
        self.repo.write_page(self.sync.id, activities=[record(1), record(2)], received=2)
        other, other_sync = started_sync(self.repo, "coros")
        self.repo.write_page(other_sync.id, activities=[record(3)], received=1)

        self.assertTrue(self.repo.delete_source(self.source.id))

        self.assertIsNone(self.repo.get_source(self.source.id))
        self.assertIsNone(self.repo.get_sync(self.sync.id))
        self.assertRows("syncs", 1)
        self.assertRows("activities", 1)
        window = self.repo.activities_in_window(
            other.id, starts_at=BASE_MOMENT - timedelta(days=1), ends_at=BASE_MOMENT + timedelta(days=1)
        )
        self.assertEqual([activity.external_id for activity in window], [record(3).external_id])

    def test_delete_of_unknown_source_returns_false(self) -> None:
        self.assertFalse(self.repo.delete_source(uuid4()))

    def test_delete_stops_further_page_writes(self) -> None:
        self.repo.delete_source(self.source.id)
        with self.assertRaises(SyncNotRunning):
            self.repo.write_page(self.sync.id, activities=[record(1)], received=1)
        self.assertFalse(self.repo.finish_sync(self.sync.id, state="complete"))
        self.assertRows("activities", 0)
        self.assertRows("syncs", 0)


if __name__ == "__main__":
    unittest.main()
