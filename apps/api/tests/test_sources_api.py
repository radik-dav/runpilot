"""HTTP-контракт источников и импортов M2 на живом uvicorn, PostgreSQL и синтетическом MCP."""

import json
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import uvicorn

from apps.api.main import create_app, utc_now
from apps.api.tests.test_api import free_port, load
from packages.storage.connection import connect
from packages.storage.models import ActivityRecord, CoverageInterval
from packages.storage.repository import Repository
from packages.storage.tests.support import DatabaseTestCase, TestDatabase
from packages.sync.service import SyncService
from packages.sync.tests.support import synthetic_command

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "docs" / "contracts" / "fixtures"
LOCAL_USER_ID = UUID("00000000-0000-4000-8000-000000000001")


class SourcesApiTests(DatabaseTestCase):
    now = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.database = TestDatabase()
        cls.addClassCleanup(cls.database.close)
        cls.repo = Repository(cls.database.url)
        cls.service = SyncService(cls.repo, command=synthetic_command("multipage"))
        cls.addClassCleanup(cls.service.shutdown)

        cls.failures: list[BaseException] = []
        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.app = create_app(repository=cls.repo, sync_service=cls.service)
        cls.app.dependency_overrides[utc_now] = lambda: cls.now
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
                if cls.failures or time.monotonic() > deadline:
                    raise AssertionError("Сервер источников не запустился") from None
                time.sleep(0.05)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.should_exit = True
        cls.thread.join(timeout=10)

    def setUp(self) -> None:
        self.database.reset()

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict | None]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            response = urllib.request.urlopen(req, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None

    def seed_sync(self, fixture_name: str) -> dict:
        """Записывает синтетический импорт из фикстуры в базу с её точными метками времени."""
        fixture = load(FIXTURES / "syncs" / f"{fixture_name}.json")
        sync = fixture["expected"]["body"]["sync"]
        source = self.repo.get_or_create_source("garmin")
        started = datetime.fromisoformat(sync["started_at"].replace("Z", "+00:00"))
        finished = datetime.fromisoformat(sync["finished_at"].replace("Z", "+00:00"))
        cov = sync["coverage"]
        with connect(self.database.url, row_factory=__import__("psycopg").rows.dict_row) as conn:
            conn.execute("DELETE FROM syncs WHERE id = %s", (UUID(sync["id"]),))
            conn.execute(
                "INSERT INTO syncs (id, user_id, source_id, state, started_at, finished_at, offset_count, "
                "records_received, records_saved, duplicates_skipped, in_page_duplicates, records_skipped, "
                "covered_from, covered_until, coverage_confirmed, error_code, diagnostics) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    UUID(sync["id"]), LOCAL_USER_ID, source.id, sync["state"], started, finished,
                    sync["offset"], sync["received"], sync["saved"], sync["skipped_duplicate"], 0,
                    sync["skipped_invalid"],
                    datetime.fromisoformat(cov["from"].replace("Z", "+00:00")) if cov else None,
                    datetime.fromisoformat(cov["until"].replace("Z", "+00:00")) if cov else None,
                    cov is not None, sync["error_code"], json.dumps(sync["diagnostics"]),
                ),
            )
            if sync["state"] in ("complete", "partial"):
                conn.execute("UPDATE sources SET last_success_at = %s WHERE id = %s", (finished, source.id))
        return sync

    def assert_matches_fixture(self, status: int, body: dict | None, fixture_name: str) -> None:
        fixture = load(FIXTURES / f"{fixture_name}.json")
        self.assertEqual(status, fixture["expected"]["status"])
        self.assertEqual(json.dumps(body, sort_keys=True), json.dumps(fixture["expected"]["body"], sort_keys=True))

    def test_sources_and_syncs_match_contract_fixtures(self) -> None:
        status, body = self.request("GET", "/api/v1/sources")
        self.assert_matches_fixture(status, body, "sources/sources-empty")

        missing_fixture = load(FIXTURES / "source-errors/404-source-not-found.json")
        status, body = self.request("GET", missing_fixture["request"]["path"])
        self.assert_matches_fixture(status, body, "source-errors/404-source-not-found")

        self.seed_sync("sync-complete")
        for fixture_name in ("syncs/sync-complete", "sources/source-active", "sources/sources-active"):
            with self.subTest(fixture=fixture_name):
                path = load(FIXTURES / f"{fixture_name}.json")["request"]["path"]
                status, body = self.request("GET", path)
                self.assert_matches_fixture(status, body, fixture_name)

        self.database.reset()
        for name in (
            "sync-partial-page-limit", "sync-partial-skipped-records", "sync-partial-repeated-page",
            "sync-partial-overlapping-page", "sync-failed-timeout", "sync-failed-auth",
            "sync-interrupted-disconnected", "sync-interrupted-restarted",
        ):
            with self.subTest(sync=name):
                self.database.reset()
                self.seed_sync(name)
                status, body = self.request("GET", load(FIXTURES / f"syncs/{name}.json")["request"]["path"])
                self.assert_matches_fixture(status, body, f"syncs/{name}")

    def test_source_error_fixtures_match_contract(self) -> None:
        self.seed_sync("sync-complete")
        source = self.repo.get_source_by_provider("garmin")
        assert source is not None
        with connect(self.database.url) as conn:
            conn.execute("UPDATE sources SET state = 'disconnected' WHERE id = %s", (source.id,))
        for name in ("404-source-not-found", "404-sync-not-found", "409-source-disconnected"):
            fixture = load(FIXTURES / f"source-errors/{name}.json")
            req = fixture["request"]
            path = req["path"] + (f"?{urllib.parse.urlencode(req.get('query', {}))}" if req.get("query") else "")
            with self.subTest(fixture=name):
                status, body = self.request(req["method"], path, req.get("body"))
                self.assert_matches_fixture(status, body, f"source-errors/{name}")

        for name in ("422-confirmation-required-missing", "422-confirmation-required-mismatch"):
            fixture = load(FIXTURES / f"source-errors/{name}.json")
            req = fixture["request"]
            with self.subTest(fixture=name):
                status, body = self.request(req["method"], req["path"], req.get("body"))
                self.assert_matches_fixture(status, body, f"source-errors/{name}")

        missing_sync = load(FIXTURES / "source-errors/404-sync-not-found.json")
        status, body = self.request("GET", missing_sync["request"]["path"])
        self.assert_matches_fixture(status, body, "source-errors/404-sync-not-found")

    def test_snapshot_weeks_and_activity_match_fixture(self) -> None:
        fixture = load(FIXTURES / "weeks/garmin-snapshot.json")
        self.seed_sync("sync-complete")
        source = self.repo.get_source_by_provider("garmin")
        assert source is not None
        records = [
            ActivityRecord(
                external_id=activity["id"],
                started_at=datetime.fromisoformat(activity["started_at_utc"].replace("Z", "+00:00")),
                sport=activity["sport"],
                distance_m=Decimal(activity["distance_m"]),
                duration_s=Decimal(activity["duration_s"]),
            )
            for activity in fixture["input"]["activities"]
        ]
        sync, _ = self.repo.start_sync(source.id)
        self.repo.write_page(sync.id, activities=records, received=4)
        self.repo.finish_sync(sync.id, state="complete")
        interval = fixture["input"]["coverage"][0]
        with connect(self.database.url) as conn:
            conn.execute(
                "UPDATE syncs SET covered_from = %s, covered_until = %s WHERE id = %s",
                (
                    datetime.fromisoformat(interval["from"].replace("Z", "+00:00")),
                    datetime.fromisoformat(interval["until"].replace("Z", "+00:00")),
                    sync.id,
                ),
            )

        query = urllib.parse.urlencode(fixture["request"])
        status, body = self.request("GET", f"/api/v1/weeks?{query}")
        self.assertEqual(status, fixture["expected"]["status"])
        # Локальные UUID выдаёт база: сверяем снимок целиком, подставив фактические ID по времени старта.
        expected = json.loads(json.dumps(fixture["expected"]["body"]))
        actual_by_start = {
            (activity["started_at_utc"], activity["sport"]): activity
            for week in body["weeks"].values()
            for activity in week["activities"]
        }
        id_map: dict[str, str] = {}
        for week in expected["weeks"].values():
            for activity in week["activities"]:
                actual = actual_by_start[(activity["started_at_utc"], activity["sport"])]
                id_map[activity["id"]] = actual["id"]
                activity["id"] = actual["id"]
                activity["url"] = actual["url"]
            for day in week["days"]:
                day["activity_ids"] = [id_map[activity_id] for activity_id in day["activity_ids"]]
        expected["evidence"] = {
            key: [id_map[activity_id] for activity_id in ids]
            for key, ids in expected["evidence"].items()
        }
        self.assertEqual(json.dumps(body, sort_keys=True), json.dumps(expected, sort_keys=True))

        for activity in body["weeks"]["current"]["activities"]:
            status, card = self.request("GET", activity["url"])
            self.assertEqual((status, card), (200, activity))

    def test_snapshot_survives_later_failure_with_zero_saved_records(self) -> None:
        source = self.repo.get_or_create_source("garmin")
        first, _ = self.repo.start_sync(source.id)
        self.repo.write_page(
            first.id,
            activities=[
                ActivityRecord(
                    external_id="900000000001",
                    started_at=datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc),
                    sport="run",
                    distance_m=Decimal("8000.00"),
                    duration_s=Decimal("2700.00"),
                )
            ],
            received=1,
        )
        self.repo.finish_sync(first.id, state="failed", error_code="timeout")

        second, _ = self.repo.start_sync(source.id)
        self.repo.finish_sync(second.id, state="failed", error_code="auth_error")

        status, body = self.request("GET", "/api/v1/weeks?source=garmin&sport=run&week=2026-01-05")
        self.assertEqual(status, 200)
        self.assertEqual(body["weeks"]["current"]["sessions"], 1)
        self.assertEqual(body["weeks"]["current"]["days"][0]["state"], "partial")
        self.assertEqual(body["comparison"]["status"], "incomplete")

    def test_missing_week_parameter_checks_snapshot_before_week(self) -> None:
        self.repo.get_or_create_source("garmin")
        status, body = self.request("GET", "/api/v1/weeks?source=garmin&sport=run")
        self.assertEqual((status, body["error"]["code"]), (503, "source_unavailable"))

        source = self.repo.get_source_by_provider("garmin")
        assert source is not None
        sync, _ = self.repo.start_sync(source.id)
        self.repo.write_page(
            sync.id,
            activities=[
                ActivityRecord(
                    external_id="900000000001",
                    started_at=datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc),
                    sport="run",
                    distance_m=Decimal("8000.00"),
                    duration_s=Decimal("2700.00"),
                )
            ],
            received=1,
        )
        self.repo.finish_sync(sync.id, state="complete")
        status, body = self.request("GET", "/api/v1/weeks?source=garmin&sport=run")
        self.assertEqual((status, body["error"]["code"]), (422, "invalid_week"))

    def test_live_import_poll_snapshot_disconnect_and_delete(self) -> None:
        status, body = self.request("POST", "/api/v1/sources/garmin/sync")
        self.assertEqual((status, body["sync"]["state"]), (202, "running"))
        sync_id = body["sync"]["id"]

        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            _, current = self.request("GET", f"/api/v1/syncs/{sync_id}")
            if current["sync"]["state"] != "running":
                break
            time.sleep(0.1)
        self.assertEqual(current["sync"]["state"], "complete")
        self.assertEqual(current["sync"]["saved"], 45)
        self.assertIsNotNone(current["sync"]["coverage"])

        status, body = self.request("GET", "/api/v1/weeks?source=garmin&sport=run&week=2026-12-07")
        self.assertEqual(status, 200)
        self.assertEqual(body["weeks"]["current"]["sessions"], 0)
        self.assertEqual(body["weeks"]["current"]["coverage_status"], "complete")

        status, body = self.request("POST", "/api/v1/sources/garmin/disconnect")
        self.assertEqual((status, body["source"]["state"]), (200, "disconnected"))
        status, _ = self.request("POST", "/api/v1/sources/garmin/sync")
        self.assertEqual(status, 409)

        status, body = self.request("DELETE", "/api/v1/sources/garmin", {"source": "wrong"})
        self.assertEqual((status, body["error"]["code"]), (422, "confirmation_required"))
        status, body = self.request("DELETE", "/api/v1/sources/garmin", {"source": "garmin"})
        self.assertEqual((status, body), (204, None))
        status, _ = self.request("GET", f"/api/v1/syncs/{sync_id}")
        self.assertEqual(status, 404)
        status, _ = self.request("GET", "/api/v1/weeks?source=garmin&sport=run&week=2026-12-07")
        self.assertEqual(status, 503)

    def test_unconfigured_connector_and_unavailable_storage(self) -> None:
        unconfigured = SyncService(self.repo, command=None, environ={})
        original = self.app.state.sync_service
        self.app.state.sync_service = unconfigured
        try:
            status, body = self.request("POST", "/api/v1/sources/garmin/sync")
            self.assertEqual((status, body["error"]["code"]), (503, "source_unavailable"))
            self.assertEqual(body["error"]["details"]["reason"], "connector_not_configured")
            self.assertEqual(self.repo.list_sources(), [])
        finally:
            self.app.state.sync_service = original

        broken_repo = Repository("postgresql://runpilot:runpilot@127.0.0.1:1/none")
        self.app.state.repository = broken_repo
        try:
            for path in (
                "/api/v1/sources",
                "/api/v1/sources/garmin",
                "/api/v1/syncs/00000000-0000-4000-8000-000000000001",
                "/api/v1/weeks?source=garmin&sport=run&week=2026-12-07",
            ):
                with self.subTest(path=path):
                    status, body = self.request("GET", path)
                    self.assert_matches_fixture(status, body, "source-errors/503-storage-unavailable-sources")
            status, body = self.request("GET", "/api/v1/weeks?source=demo&sport=run&week=2026-12-07")
            self.assertEqual(status, 200)
        finally:
            self.app.state.repository = self.repo


if __name__ == "__main__":
    unittest.main()
