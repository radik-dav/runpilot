"""Сквозные сценарии импорта, отключения и удаления Garmin на uvicorn, PostgreSQL и синтетическом MCP."""

import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone

import uvicorn

from apps.api.main import create_app, utc_now
from apps.api.tests.test_api import free_port
from packages.storage.repository import Repository
from packages.storage.tests.support import DatabaseTestCase, TestDatabase
from packages.sync.service import SyncService
from packages.sync.tests.support import synthetic_command


class EndToEndM2Tests(DatabaseTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.database = TestDatabase()
        cls.addClassCleanup(cls.database.close)
        cls.repo = Repository(cls.database.url)
        cls.service = SyncService(cls.repo, command=synthetic_command("multipage"))
        cls.addClassCleanup(cls.service.shutdown)

        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.app = create_app(repository=cls.repo, sync_service=cls.service)
        cls.app.dependency_overrides[utc_now] = lambda: datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        config = uvicorn.Config(cls.app, host="127.0.0.1", port=cls.port, log_level="warning", access_log=False)
        cls.server = uvicorn.Server(config)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        deadline = time.monotonic() + 10
        while True:
            try:
                with __import__("socket").create_connection(("127.0.0.1", cls.port), timeout=0.2):
                    break
            except OSError:
                if time.monotonic() > deadline:
                    raise AssertionError("Сквозной сервер не запустился") from None
                time.sleep(0.05)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.should_exit = True
        cls.thread.join(timeout=10)

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict | None]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, method=method)
        try:
            response = urllib.request.urlopen(req, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None

    def poll(self, sync_id: str) -> dict:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            status, body = self.call("GET", f"/api/v1/syncs/{sync_id}")
            self.assertEqual(status, 200)
            if body["sync"]["state"] != "running":
                return body["sync"]
            time.sleep(0.05)
        self.fail(f"импорт {sync_id} не завершился")

    def test_full_p2_p6_journey_without_secret_leaks(self) -> None:
        with self.assertLogs("runpilot", level="DEBUG") as logs:
            # 1. Первое чтение: 202 и опрос до complete.
            status, body = self.call("POST", "/api/v1/sources/garmin/sync")
            self.assertEqual(status, 202)
            first = self.poll(body["sync"]["id"])
            self.assertEqual((first["state"], first["saved"]), ("complete", 45))
            _, source = self.call("GET", "/api/v1/sources/garmin")
            last_success = source["source"]["last_success_at"]
            self.assertIsNotNone(last_success)

            # 2. Повторное чтение сохраняет число записей.
            status, body = self.call("POST", "/api/v1/sources/garmin/sync")
            self.assertEqual(status, 202)
            second = self.poll(body["sync"]["id"])
            self.assertEqual((second["state"], second["saved"]), ("complete", 45))
            _, source = self.call("GET", "/api/v1/sources/garmin")
            self.assertEqual(len(source["source"]["coverage"]), 1)
            last_success = source["source"]["last_success_at"]

            # 3. Сбой источника виден по коду, время успеха не меняется, снимок доступен.
            self.app.state.sync_service = SyncService(self.repo, command=synthetic_command("failure"))
            status, body = self.call("POST", "/api/v1/sources/garmin/sync")
            self.assertEqual(status, 202)
            failed = self.poll(body["sync"]["id"])
            self.assertEqual((failed["state"], failed["error_code"]), ("failed", "rate_limited"))
            self.assertNotIn("Повторите позже", json.dumps(failed))
            _, source = self.call("GET", "/api/v1/sources/garmin")
            self.assertEqual(source["source"]["last_success_at"], last_success)
            status, _ = self.call("GET", "/api/v1/weeks?source=garmin&sport=run&week=2026-12-07")
            self.assertEqual(status, 200)

            # 4. Повтор после сбоя снова завершается успешно.
            self.app.state.sync_service = SyncService(self.repo, command=synthetic_command("multipage"))
            status, body = self.call("POST", "/api/v1/sources/garmin/sync")
            self.assertEqual(status, 202)
            retried = self.poll(body["sync"]["id"])
            self.assertEqual(retried["state"], "complete")

            # 5. Перезапуск процесса отмечает незавершённый импорт interrupted.
            stored = self.repo.get_source_by_provider("garmin")
            assert stored is not None
            stale, _ = self.repo.start_sync(stored.id)
            restarted_service = SyncService(self.repo, command=synthetic_command("multipage"))
            self.app.state.sync_service = restarted_service
            self.assertEqual(restarted_service.recover(), 1)
            _, body = self.call("GET", f"/api/v1/syncs/{stale.id}")
            self.assertEqual((body["sync"]["state"], body["sync"]["error_code"]), ("interrupted", "process_restarted"))

            # 6. Отключение сохраняет историю и снимок, но запрещает новое чтение.
            status, body = self.call("POST", "/api/v1/sources/garmin/disconnect")
            self.assertEqual((status, body["source"]["state"]), (200, "disconnected"))
            status, _ = self.call("GET", "/api/v1/weeks?source=garmin&sport=run&week=2026-12-07")
            self.assertEqual(status, 200)
            status, body = self.call("POST", "/api/v1/sources/garmin/sync")
            self.assertEqual((status, body["error"]["code"]), (409, "source_disconnected"))

            # 7. Удаление с подтверждением стирает историю и снимок.
            status, _ = self.call("DELETE", "/api/v1/sources/garmin", {"source": "garmin"})
            self.assertEqual(status, 204)
            status, body = self.call("GET", "/api/v1/weeks?source=garmin&sport=run&week=2026-12-07")
            self.assertEqual((status, body["error"]["code"]), (503, "source_unavailable"))
            status, _ = self.call("GET", f"/api/v1/syncs/{first['id']}")
            self.assertEqual(status, 404)

        joined = "\n".join(logs.output)
        for forbidden in ("runpilot:runpilot@", "postgresql://", "Synthetic Record", "Повторите позже", "rate limit"):
            self.assertNotIn(forbidden, joined)
        self.app.state.sync_service = self.service


if __name__ == "__main__":
    unittest.main()
