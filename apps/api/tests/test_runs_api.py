"""HTTP-контракт запусков объяснений M4 (RP-21) на живом uvicorn: демо in-memory и PostgreSQL.

Сервер слушает 127.0.0.1 на свободном порту в отдельном потоке, запросы идут через urllib.
Демо-класс работает без базы (in-memory хранилище), PostgreSQL-класс — на `PostgresRunStore`.
"""

import json
import socket
import threading
import time
import unittest
import urllib.error
import urllib.request
from uuid import UUID

import uvicorn

from apps.api.main import create_app
from apps.api.tests.test_api import free_port
from packages.agents.orchestrator import RunOrchestrator, default_weeks_provider
from packages.storage.repository import Repository
from packages.storage.run_store import InMemoryRunStore, PostgresRunStore
from packages.storage.tests.support import DatabaseTestCase, TestDatabase
from packages.sync.service import SyncService
from packages.sync.tests.support import synthetic_command


def parse_sse(body: bytes) -> list[dict]:
    """Разбор `text/event-stream`: список кадров `{"id", "event", "data"}` по порядку."""
    events = []
    for block in body.decode("utf-8").strip().split("\n\n"):
        if not block.strip():
            continue
        frame: dict = {"data": None}
        for line in block.split("\n"):
            if line.startswith("id: "):
                frame["id"] = int(line[4:])
            elif line.startswith("event: "):
                frame["event"] = line[7:]
            elif line.startswith("data: "):
                frame["data"] = json.loads(line[6:])
        events.append(frame)
    return events


class LiveRunsServer:
    """Живой uvicorn на свободном порту; общий для демо- и PostgreSQL-классов."""

    @classmethod
    def start(cls, app) -> None:
        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.app = app
        config = uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="warning", access_log=False)
        cls.server = uvicorn.Server(config)
        cls.failures: list[BaseException] = []

        def serve() -> None:
            try:
                cls.server.run()
            except BaseException as error:  # noqa: BLE001 — сбой потока падает с тестом
                cls.failures.append(error)

        cls.thread = threading.Thread(target=serve, daemon=True)
        cls.thread.start()
        deadline = time.monotonic() + 10
        while True:
            try:
                with socket.create_connection(("127.0.0.1", cls.port), timeout=0.2):
                    break
            except OSError:
                if cls.failures or time.monotonic() > deadline:
                    raise AssertionError(f"Сервер запусков не запустился: {cls.failures}") from None
                time.sleep(0.05)

    @classmethod
    def stop(cls) -> None:
        cls.server.should_exit = True
        cls.thread.join(timeout=10)

    def call(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        """(статус, заголовки, разобранный JSON или None, сырое тело)."""
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            response = urllib.request.urlopen(req, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read()
            try:
                parsed = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                parsed = None
            return response.status, dict(response.headers), parsed, raw

    def poll_run(self, run_id: str) -> dict:
        """Опрос запуска до выхода из `queued`/`running`; возвращает ресурс запуска."""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            status, _, body, _ = self.call("GET", f"/api/v1/runs/{run_id}")
            self.assertEqual(status, 200)
            if body["run"]["state"] not in ("queued", "running"):
                return body["run"]
            time.sleep(0.05)
        self.fail(f"запуск {run_id} не завершился")


class RunsApiDemoTests(LiveRunsServer, unittest.TestCase):
    """Демо без базы: in-memory хранилище, источник `demo` работает, `garmin` даёт 503."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.store = InMemoryRunStore()
        cls.orchestrator = RunOrchestrator(cls.store, weeks_provider=default_weeks_provider())
        cls.start(create_app(run_store=cls.store, orchestrator=cls.orchestrator))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.stop()

    def test_demo_run_completes_and_streams_events(self) -> None:
        status, _, body, _ = self.call(
            "POST", "/api/v1/runs", {"source": "demo", "sport": "run", "week": "2026-12-07"}
        )
        self.assertEqual(status, 202)
        run_id = body["run"]["id"]
        run = self.poll_run(run_id)
        self.assertEqual((run["state"], run["outcome"], run["answer_source"], run["template"]),
                         ("completed", "answer", "template", "increase"))
        self.assertEqual((run["facts"]["current_m"], run["facts"]["previous_m"], run["facts"]["change_m"]),
                         (36000, 31000, 5000))
        self.assertEqual(run["evidence"]["thursday_delta_m"], ["demo:current:4"])
        self.assertEqual(run["metrics"]["model_requests"], 0)
        self.assertLessEqual(run["metrics"]["data_reads"], 4)

        status, _, _, raw = self.call("GET", f"/api/v1/runs/{run_id}/events")
        self.assertEqual(status, 200)
        events = parse_sse(raw)
        self.assertEqual([event["id"] for event in events], list(range(1, len(events) + 1)))
        kinds = [event["event"] for event in events]
        self.assertEqual((kinds[0], kinds[-1]), ("started", "done"))
        self.assertIn("result", kinds)
        result_event = next(event for event in events if event["event"] == "result")
        self.assertEqual(result_event["data"]["state"], "completed")
        self.assertEqual(result_event["data"]["facts"]["change_m"], 5000)

    def test_sse_reconnect_with_last_event_id_has_no_duplicates(self) -> None:
        status, _, body, _ = self.call(
            "POST", "/api/v1/runs", {"source": "demo", "sport": "run", "week": "2026-12-07"}
        )
        run_id = body["run"]["id"]
        self.poll_run(run_id)
        _, _, _, raw = self.call("GET", f"/api/v1/runs/{run_id}/events")
        events = parse_sse(raw)
        self.assertGreaterEqual(len(events), 4)
        cut = events[len(events) // 2]["id"]

        _, _, _, replay_raw = self.call(
            "GET", f"/api/v1/runs/{run_id}/events", headers={"Last-Event-ID": str(cut)}
        )
        replay = parse_sse(replay_raw)
        self.assertTrue(replay)
        self.assertEqual([event["id"] for event in replay], [event["id"] for event in events if event["id"] > cut])

    def test_partial_run_lists_gaps_without_model(self) -> None:
        status, _, body, _ = self.call(
            "POST", "/api/v1/runs", {"source": "demo", "sport": "run", "week": "2026-10-19"}
        )
        self.assertEqual(status, 202)
        run = self.poll_run(body["run"]["id"])
        self.assertEqual((run["state"], run["outcome"]), ("partial", "gaps"))
        self.assertNotIn("change_m", run["facts"])
        self.assertNotIn("current_m", run["facts"])
        self.assertEqual(run["metrics"]["model_requests"], 0)

    def test_missing_week_is_needs_input(self) -> None:
        status, _, body, _ = self.call("POST", "/api/v1/runs", {"source": "demo", "sport": "run"})
        self.assertEqual(status, 202)
        run = self.poll_run(body["run"]["id"])
        self.assertEqual((run["state"], run["outcome"]), ("needs_input", "clarification"))
        self.assertEqual(run["clarification"]["missing"], ["week"])

    def test_unknown_run_is_404(self) -> None:
        status, _, body, _ = self.call("GET", "/api/v1/runs/00000000-0000-4000-8000-000000000001")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "run_not_found")
        status, _, body, _ = self.call("GET", "/api/v1/runs/not-a-uuid")
        self.assertEqual((status, body["error"]["code"]), (404, "run_not_found"))

    def test_invalid_sport_and_source_are_422_or_404(self) -> None:
        status, _, body, _ = self.call("POST", "/api/v1/runs", {"source": "demo", "sport": "swim", "week": "2026-12-07"})
        self.assertEqual((status, body["error"]["code"]), (422, "invalid_sport"))
        status, _, body, _ = self.call("POST", "/api/v1/runs", {"source": "unknown", "sport": "run", "week": "2026-12-07"})
        self.assertEqual((status, body["error"]["code"]), (404, "source_not_found"))
        status, _, body, _ = self.call("POST", "/api/v1/runs", {"sport": "run", "week": "2026-12-07"})
        self.assertEqual((status, body["error"]["code"]), (422, "invalid_source"))

    def test_garmin_without_storage_is_503_but_demo_works(self) -> None:
        status, _, body, _ = self.call(
            "POST", "/api/v1/runs", {"source": "garmin", "sport": "run", "week": "2026-12-07"}
        )
        self.assertEqual((status, body["error"]["code"]), (503, "storage_unavailable"))
        status, _, body, _ = self.call("POST", "/api/v1/runs", {"source": "demo", "sport": "run", "week": "2026-12-07"})
        self.assertEqual(status, 202)

    def test_feedback_round_trip_and_replacement(self) -> None:
        status, _, body, _ = self.call(
            "POST", "/api/v1/runs", {"source": "demo", "sport": "run", "week": "2026-12-07"}
        )
        run_id = body["run"]["id"]
        self.poll_run(run_id)

        status, _, body, _ = self.call("POST", f"/api/v1/runs/{run_id}/feedback", {"helpful": True})
        self.assertEqual(status, 200)
        self.assertEqual((body["feedback"]["helpful"], body["feedback"]["reason"]), (True, None))

        status, _, body, _ = self.call("POST", f"/api/v1/runs/{run_id}/feedback", {"helpful": False, "reason": "wrong_number"})
        self.assertEqual(status, 200)
        self.assertEqual((body["feedback"]["helpful"], body["feedback"]["reason"]), (False, "wrong_number"))

        status, _, body, _ = self.call("POST", f"/api/v1/runs/{run_id}/feedback", {"helpful": False, "reason": "unclear_explanation"})
        self.assertEqual(status, 200)
        self.assertEqual(body["feedback"]["reason"], "unclear_explanation")

        status, _, body, _ = self.call("GET", f"/api/v1/runs/{run_id}")
        self.assertEqual(body["run"]["feedback"]["reason"], "unclear_explanation")

        status, _, body, _ = self.call("POST", f"/api/v1/runs/{run_id}/feedback", {"helpful": False})
        self.assertEqual((status, body["error"]["code"]), (422, "invalid_feedback"))
        self.assertEqual(body["error"]["details"], {"field": "reason"})
        status, _, body, _ = self.call("POST", f"/api/v1/runs/{run_id}/feedback", {"reason": "wrong_number"})
        self.assertEqual((status, body["error"]["code"]), (422, "invalid_feedback"))
        self.assertEqual(body["error"]["details"], {"field": "helpful"})


class RunsApiPostgresTests(LiveRunsServer, DatabaseTestCase):
    """Запуски поверх PostgreSQL: персистентность, оценка и ошибки состояний."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.database = TestDatabase()
        cls.addClassCleanup(cls.database.close)
        cls.repo = Repository(cls.database.url)
        cls.service = SyncService(cls.repo, command=synthetic_command("multipage"))
        cls.addClassCleanup(cls.service.shutdown)
        cls.store = PostgresRunStore(cls.database.url)
        cls.orchestrator = RunOrchestrator(cls.store, weeks_provider=default_weeks_provider(cls.repo))
        cls.addClassCleanup(cls.orchestrator.shutdown)
        cls.start(create_app(repository=cls.repo, sync_service=cls.service, run_store=cls.store, orchestrator=cls.orchestrator))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.stop()

    def setUp(self) -> None:
        self.database.reset()
        # Запуски демо-источника не связаны с sources: каскад от users их не стирает.
        with self.database.open() as conn:
            conn.execute("DELETE FROM runs")

    def test_demo_run_persists_with_feedback_in_postgres(self) -> None:
        status, _, body, _ = self.call(
            "POST", "/api/v1/runs", {"source": "demo", "sport": "run", "week": "2026-12-07"}
        )
        self.assertEqual(status, 202)
        run_id = body["run"]["id"]
        run = self.poll_run(run_id)
        self.assertEqual(run["state"], "completed")
        self.assertEqual(run["facts"]["current_m"], 36000)

        status, _, body, _ = self.call("POST", f"/api/v1/runs/{run_id}/feedback", {"helpful": False, "reason": "missing_activity"})
        self.assertEqual(status, 200)
        status, _, body, _ = self.call("GET", f"/api/v1/runs/{run_id}")
        self.assertEqual((body["run"]["feedback"]["helpful"], body["run"]["feedback"]["reason"]),
                         (False, "missing_activity"))

    def test_garmin_run_without_snapshot_fails_as_unavailable(self) -> None:
        status, _, body, _ = self.call(
            "POST", "/api/v1/runs", {"source": "garmin", "sport": "run", "week": "2026-12-07"}
        )
        self.assertEqual(status, 202)
        run = self.poll_run(body["run"]["id"])
        self.assertEqual((run["state"], run["outcome"]), ("failed", "unavailable"))
        self.assertEqual(run["error"]["code"], "source_unavailable")

    def test_garmin_run_links_source_and_cascades_on_delete(self) -> None:
        source = self.repo.get_or_create_source("garmin")
        status, _, body, _ = self.call(
            "POST", "/api/v1/runs", {"source": "garmin", "sport": "run", "week": "2026-12-07"}
        )
        self.assertEqual(status, 202)
        run_id = body["run"]["id"]
        run = self.poll_run(run_id)
        self.assertEqual((run["state"], run["outcome"]), ("failed", "unavailable"))
        # Запуск привязан к внутреннему идентификатору источника PostgreSQL.
        with self.database.open() as conn:
            row = conn.execute("SELECT source_id FROM runs WHERE id = %s", (UUID(run_id),)).fetchone()
        self.assertEqual(row["source_id"], source.id)

        self.assertTrue(self.repo.delete_source(source.id))

        status, _, body, _ = self.call("GET", f"/api/v1/runs/{run_id}")
        self.assertEqual((status, body["error"]["code"]), (404, "run_not_found"))


if __name__ == "__main__":
    unittest.main()
