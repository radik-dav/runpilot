"""Хранилище запусков объяснений: протокол `RunStore` поверх PostgreSQL и в памяти.

Общие проверки поведения вынесены в `RunStoreBehaviorTests`; подклассы задают `self.store`
(`PostgresRunStore` с отдельной базой или `InMemoryRunStore` без базы).
"""

import threading
import unittest
from datetime import date, datetime, timezone
from uuid import uuid4

from packages.storage import (
    LOCAL_USER_ID,
    InMemoryRunStore,
    PostgresRunStore,
    StorageValidationError,
)
from packages.storage.tests.support import RepositoryTestCase, record

UTC = timezone.utc
MONDAY = date(2026, 12, 7)
FINISHED_AT = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


class RunStoreBehaviorTests:
    """Общие тесты протокола; `self.store` задаёт подкласс."""

    def create(self, **changes):
        params = {"source_key": "garmin", "sport": "run", "week_start": MONDAY, "state": "queued"}
        params.update(changes)
        return self.store.create_run(**params)

    def test_create_and_get_run(self) -> None:
        run = self.create()
        self.assertEqual(self.store.get_run(run.id), run)
        self.assertEqual((run.state, run.outcome, run.metrics), ("queued", None, {}))
        self.assertEqual((run.sport, run.week_start, run.timezone), ("run", MONDAY, "Europe/Moscow"))
        self.assertEqual(run.created_at.tzinfo, UTC)
        self.assertIsNone(run.started_at)
        self.assertIsNone(run.finished_at)
        self.assertEqual((run.snapshot, run.result, run.clarification), (None, None, None))

    def test_create_run_keeps_snapshot_and_result(self) -> None:
        run = self.create(
            snapshot={"version": 1},
            result={"facts": {"current_m": 36000}},
            clarification={"field": "sport"},
            metrics={"model_requests": 0},
            model="narrator",
            template_version="weekly-overview@1",
        )
        self.assertEqual(run.snapshot, {"version": 1})
        self.assertEqual(run.result, {"facts": {"current_m": 36000}})
        self.assertEqual(run.clarification, {"field": "sport"})
        self.assertEqual(run.metrics, {"model_requests": 0})
        self.assertEqual((run.model, run.template_version), ("narrator", "weekly-overview@1"))

    def test_get_run_returns_none_for_unknown_id(self) -> None:
        self.assertIsNone(self.store.get_run(uuid4()))

    def test_create_run_rejects_unknown_state(self) -> None:
        with self.assertRaises(StorageValidationError):
            self.create(state="done")

    def test_create_run_rejects_unknown_outcome(self) -> None:
        with self.assertRaises(StorageValidationError):
            self.create(outcome="summary")

    def test_create_run_rejects_unknown_timezone(self) -> None:
        with self.assertRaises(StorageValidationError):
            self.create(timezone="Mars/Olympus")

    def test_create_run_rejects_non_object_snapshot(self) -> None:
        for snapshot in ("snapshot", [1, 2], {1: "x"}):
            with self.subTest(snapshot=snapshot), self.assertRaises(StorageValidationError):
                self.create(snapshot=snapshot)

    def test_events_have_monotonic_seq(self) -> None:
        run = self.create()
        started = self.store.append_event(run.id, "started", {"sport": "run"})
        step = self.store.append_event(run.id, "step", {"index": 1})
        done = self.store.append_event(run.id, "done", {})
        self.assertEqual((started.seq, step.seq, done.seq), (1, 2, 3))
        self.assertEqual([event.seq for event in self.store.events_after(run.id)], [1, 2, 3])

    def test_events_after_returns_only_newer(self) -> None:
        run = self.create()
        for kind, payload in (("started", {}), ("step", {"i": 1}), ("result", {"x": 1}), ("done", {})):
            self.store.append_event(run.id, kind, payload)
        after = self.store.events_after(run.id, after_seq=2)
        self.assertEqual([event.seq for event in after], [3, 4])
        self.assertEqual([event.kind for event in after], ["result", "done"])
        self.assertEqual(self.store.events_after(run.id, after_seq=4), [])

    def test_events_after_unknown_run_is_empty(self) -> None:
        self.assertEqual(self.store.events_after(uuid4()), [])

    def test_append_event_rejects_unknown_kind(self) -> None:
        run = self.create()
        with self.assertRaises(StorageValidationError):
            self.store.append_event(run.id, "thinking", {})

    def test_append_event_rejects_non_object_payload(self) -> None:
        run = self.create()
        with self.assertRaises(StorageValidationError):
            self.store.append_event(run.id, "step", [1, 2])

    def test_append_event_on_unknown_run_is_rejected(self) -> None:
        with self.assertRaises(StorageValidationError):
            self.store.append_event(uuid4(), "started", {})

    def test_update_run_changes_fields_and_records_start(self) -> None:
        run = self.create()
        running = self.store.update_run(run.id, state="running")
        self.assertEqual(running.state, "running")
        self.assertIsNotNone(running.started_at)
        done = self.store.update_run(
            run.id, state="completed", outcome="answer", result={"text": "итог"}, finished_at=FINISHED_AT
        )
        self.assertEqual((done.state, done.outcome), ("completed", "answer"))
        self.assertEqual(done.result, {"text": "итог"})
        self.assertEqual(done.finished_at, FINISHED_AT)
        self.assertIsNotNone(done.started_at)

    def test_update_run_rejects_unknown_state(self) -> None:
        run = self.create()
        with self.assertRaises(StorageValidationError):
            self.store.update_run(run.id, state="done")

    def test_update_run_rejects_naive_finished_at(self) -> None:
        run = self.create()
        with self.assertRaises(StorageValidationError):
            self.store.update_run(run.id, state="completed", finished_at=datetime(2026, 12, 20, 9, 0))

    def test_update_run_on_unknown_run_is_rejected(self) -> None:
        with self.assertRaises(StorageValidationError):
            self.store.update_run(uuid4(), state="running")

    def test_interrupt_stale_runs_marks_queued_and_running(self) -> None:
        queued = self.create()
        running = self.create()
        self.store.update_run(running.id, state="running")
        done = self.create()
        self.store.update_run(done.id, state="completed", outcome="answer")

        self.assertEqual(self.store.interrupt_stale_runs(), 2)
        for run_id in (queued.id, running.id):
            interrupted = self.store.get_run(run_id)
            self.assertEqual((interrupted.state, interrupted.error_code), ("interrupted", "process_restarted"))
            self.assertIsNotNone(interrupted.finished_at)
        self.assertEqual(self.store.get_run(done.id).state, "completed")
        self.assertEqual(self.store.interrupt_stale_runs(), 0)

    def test_feedback_upsert_replaces_previous(self) -> None:
        run = self.create()
        self.assertIsNone(self.store.get_feedback(run.id))
        positive = self.store.set_feedback(run.id, helpful=True)
        self.assertEqual((positive.helpful, positive.reason), (True, None))
        negative = self.store.set_feedback(run.id, helpful=False, reason="wrong_number")
        self.assertEqual((negative.helpful, negative.reason), (False, "wrong_number"))
        self.assertEqual(self.store.get_feedback(run.id), negative)

    def test_feedback_reason_is_validated(self) -> None:
        run = self.create()
        with self.assertRaises(StorageValidationError):
            self.store.set_feedback(run.id, helpful=False)
        with self.assertRaises(StorageValidationError):
            self.store.set_feedback(run.id, helpful=False, reason="bad_reason")
        with self.assertRaises(StorageValidationError):
            self.store.set_feedback(run.id, helpful=True, reason="wrong_number")

    def test_feedback_on_unknown_run_is_rejected(self) -> None:
        with self.assertRaises(StorageValidationError):
            self.store.set_feedback(uuid4(), helpful=True)


def _append_in_threads(store, run_id, sessions: int) -> list[int]:
    """Параллельная запись событий: возвращает полученные `seq` (ошибки поднимаются)."""
    seqs: list[int] = []
    failures: list[Exception] = []
    lock = threading.Lock()

    def session() -> None:
        try:
            event = store.append_event(run_id, "step", {"n": 1})
            with lock:
                seqs.append(event.seq)
        except Exception as exc:  # noqa: BLE001 — ошибка потока падает с тестом
            with lock:
                failures.append(exc)

    threads = [threading.Thread(target=session) for _ in range(sessions)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    if failures:
        raise AssertionError(f"потоки завершились с ошибкой: {failures!r}")
    return seqs


class InMemoryRunStoreTests(RunStoreBehaviorTests, unittest.TestCase):
    def setUp(self) -> None:
        self.store = InMemoryRunStore()

    def test_parallel_events_get_distinct_seq(self) -> None:
        run = self.create()
        seqs = _append_in_threads(self.store, run.id, sessions=8)
        self.assertEqual(sorted(seqs), list(range(1, 9)))


class PostgresRunStoreTests(RunStoreBehaviorTests, RepositoryTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.store = PostgresRunStore(cls.database.url)

    def setUp(self) -> None:
        super().setUp()
        # Запуски без источника не каскадируются от users: убираем их вручную.
        with self.database.open() as conn:
            conn.execute("DELETE FROM runs")

    def test_parallel_events_get_distinct_seq(self) -> None:
        run = self.create()
        seqs = _append_in_threads(self.store, run.id, sessions=8)
        self.assertEqual(sorted(seqs), list(range(1, 9)))

    def test_delete_source_cascades_runs_events_evidence_feedback(self) -> None:
        source = self.repo.get_or_create_source("garmin")
        sync, _ = self.repo.start_sync(source.id)
        self.repo.write_page(sync.id, activities=[record(1)], received=1)
        self.repo.finish_sync(sync.id, state="complete")
        with self.database.open() as conn:
            activity_id = conn.execute("SELECT id FROM activities WHERE source_id = %s", (source.id,)).fetchone()["id"]

        run = self.store.create_run(source_key="garmin", source_id=source.id, sport="run", week_start=MONDAY)
        self.store.append_event(run.id, "started", {})
        self.store.append_event(run.id, "done", {})
        self.store.set_feedback(run.id, helpful=True)
        # Доказательства для UUID занятий PostgreSQL пишутся напрямую в таблицу.
        with self.database.open() as conn:
            conn.execute(
                "INSERT INTO evidence (run_id, user_id, activity_id, fact_key) VALUES (%s, %s, %s, %s)",
                (run.id, LOCAL_USER_ID, activity_id, "current_m"),
            )

        self.assertTrue(self.repo.delete_source(source.id))

        self.assertIsNone(self.store.get_run(run.id))
        self.assertEqual(self.store.events_after(run.id), [])
        self.assertIsNone(self.store.get_feedback(run.id))
        self.assertRows("runs", 0)
        self.assertRows("run_events", 0)
        self.assertRows("evidence", 0)
        self.assertRows("feedback", 0)
        self.assertRows("activities", 0)


if __name__ == "__main__":
    unittest.main()
