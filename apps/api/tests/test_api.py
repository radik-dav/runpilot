"""Сквозные проверки HTTP-контракта `docs/contracts/weeks.md` на настоящем сервере uvicorn.

Сервер слушает 127.0.0.1 на свободном порту в отдельном потоке, запросы идут через urllib.
"""

import asyncio
import json
import socket
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Request
from fastapi.exceptions import RequestValidationError
import uvicorn

from apps.api.errors import missing_parameter
from apps.api.main import create_app, utc_now
from packages.activities.demo import summary

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "docs" / "contracts" / "fixtures"
DEMO_PROFILE = {"user_id": "demo-user", "timezone": "Europe/Moscow"}
VALID_QUERY = {"source": "demo", "sport": "run", "week": "2026-12-07"}


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def demo_fixtures() -> list[dict]:
    """Фикстуры недель демо-профиля: все, кроме `timezone-change.json`."""
    return [load(path) for path in sorted((FIXTURES / "weeks").glob("*.json")) if load(path)["input"]["profile"] == DEMO_PROFILE]


def weeks_query(**change) -> str:
    """Строка запроса `/api/v1/weeks`; `change` подменяет или добавляет параметры."""
    return urllib.parse.urlencode({**VALID_QUERY, **change}, doseq=True)


class LiveServerCase(unittest.TestCase):
    """Один сервер uvicorn на класс тестов."""

    now = datetime.now(timezone.utc)

    @classmethod
    def setUpClass(cls):
        cls.failures: list[BaseException] = []
        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.app = create_app()
        # Момент запроса задаётся тестом и читается сервером при обращении.
        cls.app.dependency_overrides[utc_now] = lambda: cls.now
        config = uvicorn.Config(cls.app, host="127.0.0.1", port=cls.port, log_level="warning", access_log=False)
        cls.server = uvicorn.Server(config)

        def serve():
            try:
                cls.server.run()
            except BaseException as error:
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
                    raise AssertionError(f"Сервер не запустился на порту {cls.port}: {cls.failures}") from None
                time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(timeout=10)
        if cls.thread.is_alive():
            raise AssertionError("Сервер не остановился за 10 секунд")

    def fetch(self, path: str, headers: dict | None = None):
        """(статус, заголовки, тело); ответ с ошибкой HTTP — не исключение."""
        try:
            response = urllib.request.urlopen(urllib.request.Request(self.base + path, headers=headers or {}), timeout=10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, response.headers, response.read()

    def get(self, path: str):
        """(статус, разобранный JSON)."""
        status, _, body = self.fetch(path)
        return status, json.loads(body)

    def set_moment(self, as_of: str) -> None:
        type(self).now = datetime.fromisoformat(as_of)


class WeeksContractTests(LiveServerCase):
    def assert_envelope(self, status: int, body: dict, code: str, details: dict) -> None:
        """Тело — ровно конверт `{"error": {...}}` с заданными кодом и details."""
        self.assertEqual(status, 422)
        self.assertEqual(set(body), {"error"})
        error = body["error"]
        self.assertEqual(set(error), {"code", "message", "details"})
        self.assertEqual((error["code"], error["details"]), (code, details))
        self.assertTrue(error["message"].strip())

    def test_demo_fixture_is_returned_as_is(self):
        fixtures = demo_fixtures()
        self.assertEqual(len(fixtures), 8)
        for fixture in fixtures:
            with self.subTest(fixture=fixture["meta"]["id"]):
                self.set_moment(fixture["input"]["as_of"])
                status, body = self.get(f"/api/v1/weeks?{urllib.parse.urlencode(fixture['request'])}")
                expected = fixture["expected"]
                self.assertEqual((status, body), (expected["status"], expected["body"]))
                # Строгая сверка типов: целые метрики не должны становиться дробными.
                self.assertEqual(json.dumps(body, sort_keys=True), json.dumps(expected["body"], sort_keys=True))

    def test_error_fixtures_are_returned_as_is(self):
        paths = sorted((FIXTURES / "errors").glob("*.json"))
        self.assertEqual(len(paths), 5)
        for path in paths:
            fixture = load(path)
            with self.subTest(fixture=fixture["meta"]["id"]):
                query = urllib.parse.urlencode(fixture["request"]["query"])
                status, body = self.get(fixture["request"]["path"] + (f"?{query}" if query else ""))
                if fixture["meta"]["id"] == "error-503-source-unavailable":
                    # Отсутствие хранилища возвращает storage_unavailable даже для корректного источника Garmin.
                    self.assertEqual(status, 503)
                    self.assertEqual(body["error"]["code"], "storage_unavailable")
                    self.assertEqual(body["error"]["details"], {"retryable": True})
                else:
                    self.assertEqual((status, body), (fixture["expected"]["status"], fixture["expected"]["body"]))

    def test_missing_or_empty_parameter_gives_envelope_422(self):
        no_source = {"sport": "run", "week": "2026-12-07"}
        cases = [
            ("нет source", no_source, "invalid_source", {"field": "source"}),
            ("нет sport", {"source": "demo", "week": "2026-12-07"}, "invalid_sport", {"field": "sport", "allowed": ["run", "bike"]}),
            ("нет week", {"source": "demo", "sport": "run"}, "invalid_week", {"field": "week", "reason": "invalid_format"}),
            ("нет week и sport", {"source": "demo"}, "invalid_week", {"field": "week", "reason": "invalid_format"}),
            ("нет source и week", {"sport": "run"}, "invalid_source", {"field": "source"}),
            ("нет параметров", {}, "invalid_source", {"field": "source"}),
            ("source пуст", {"source": "", **no_source}, "invalid_source", {"field": "source", "value": ""}),
            ("source из пробелов", {"source": "  ", **no_source}, "invalid_source", {"field": "source", "value": "  "}),
        ]
        for name, query, code, details in cases:
            with self.subTest(case=name):
                status, body = self.get(f"/api/v1/weeks?{urllib.parse.urlencode(query)}")
                self.assert_envelope(status, body, code, details)

    def test_error_precedence(self):
        """Из нескольких проблем в ответе одна, в порядке контракта: источник, неделя, вид спорта."""
        cases = [
            (weeks_query(source="garmin", sport="swim", week="2026-12-08"), 503, "storage_unavailable"),
            (weeks_query(source="unknown-source", sport="swim", week="2026-12-08"), 404, "source_not_found"),
            (weeks_query(source="", sport="swim", week="2026-12-08"), 422, "invalid_source"),
            (weeks_query(source="  ", sport="swim", week="2026-12-08"), 422, "invalid_source"),
            # Источник — раньше отсутствующих недели и вида спорта.
            ("source=garmin&sport=swim", 503, "storage_unavailable"),
            ("source=unknown-source&week=2026-12-08", 404, "source_not_found"),
            ("source=&sport=swim", 422, "invalid_source"),
            # Неделя раньше вида спорта — и для неверных значений, и для отсутствующих параметров.
            (weeks_query(sport="swim", week="2026-12-08"), 422, "invalid_week"),
            (weeks_query(sport="swim", week=""), 422, "invalid_week"),
            ("source=demo&sport=swim", 422, "invalid_week"),
            ("source=demo", 422, "invalid_week"),
        ]
        for query, status, code in cases:
            with self.subTest(query=query):
                received, body = self.get(f"/api/v1/weeks?{query}")
                self.assertEqual((received, body["error"]["code"]), (status, code))

    def test_unexpected_validation_error_gives_first_field_envelope(self):
        """Ошибка валидации по незнакомому полю даёт конверт первого по контракту поля, а не сбой."""
        request = Request({"type": "http", "method": "GET", "path": "/api/v1/weeks", "query_string": b"", "headers": []})
        error = RequestValidationError([{"loc": ("query", "unexpected"), "msg": "Field required", "type": "missing", "input": None}])
        response = asyncio.run(missing_parameter(request, error))
        self.assertEqual(response.status_code, 422)
        self.assertEqual(json.loads(response.body), {
            "error": {"code": "invalid_source", "message": "Параметр source обязателен и не должен быть пустым", "details": {"field": "source"}},
        })

    def test_week_without_fixture_has_no_data(self):
        # 1999-01-04 — фикстуры нет; 2026-03-02 — фикстура другого профиля (America/New_York).
        for week in ("1999-01-04", "2026-03-02"):
            with self.subTest(week=week):
                self.set_moment("2026-12-18T12:00:00Z")
                status, body = self.get(f"/api/v1/weeks?{weeks_query(week=week)}")
                self.assertEqual(status, 200)
                for role in ("current", "previous"):
                    summary = body["weeks"][role]
                    self.assertEqual([day["state"] for day in summary["days"]], ["missing"] * 7)
                    self.assertTrue(all(day["gaps"] for day in summary["days"]))
                    self.assertEqual([summary[name] for name in ("covered_days", "sessions", "total_m", "duration_s", "activities")],
                                     [0, 0, None, None, []])
                self.assertEqual(
                    body["comparison"],
                    {"status": "incomplete", "dynamics_available": False, "change_m": None, "change_percent": None,
                     "unavailable_reasons": ["incomplete_coverage"]},
                )
                self.assertEqual(body["evidence"], {})

    def test_as_of_is_the_request_moment_in_utc(self):
        self.set_moment("2026-09-09T15:00:00+03:00")
        status, body = self.get(f"/api/v1/weeks?{weeks_query(week='2026-09-07')}")
        self.assertEqual((status, body["as_of"]), (200, "2026-09-09T12:00:00Z"))

    def test_as_of_defaults_to_the_real_clock(self):
        self.app.dependency_overrides.clear()
        try:
            before = datetime.now(timezone.utc)
            status, body = self.get(f"/api/v1/weeks?{weeks_query()}")
            after = datetime.now(timezone.utc)
        finally:
            self.app.dependency_overrides[utc_now] = lambda: type(self).now
        as_of = datetime.fromisoformat(body["as_of"].replace("Z", "+00:00"))
        self.assertEqual(status, 200)
        self.assertLessEqual(before, as_of)
        self.assertLessEqual(as_of, after)

    def test_activity_card_equals_element_of_weeks_response(self):
        for fixture in demo_fixtures():
            self.set_moment(fixture["input"]["as_of"])
            _, body = self.get(f"/api/v1/weeks?{urllib.parse.urlencode(fixture['request'])}")
            for activity in [item for week in body["weeks"].values() for item in week["activities"]]:
                with self.subTest(fixture=fixture["meta"]["id"], activity=activity["id"]):
                    self.assertEqual(self.get(activity["url"]), (200, activity))

    def test_unknown_activity_is_not_disclosed(self):
        # demo:tz:prev:1 существует только в фикстуре другого профиля.
        for activity_id in ("demo:tz:prev:1", "garmin:1", "missing"):
            with self.subTest(activity_id=activity_id):
                status, body = self.get(f"/api/v1/activities/{urllib.parse.quote(activity_id)}")
                self.assertEqual((status, body), (404, {
                    "error": {"code": "activity_not_found", "message": "Занятие не найдено или недоступно в текущем профиле",
                              "details": {"activity_id": activity_id}},
                }))


class LegacyAndStaticTests(LiveServerCase):
    def test_legacy_week_route_is_unchanged(self):
        for sport in ("run", "bike"):
            with self.subTest(sport=sport):
                self.assertEqual(self.get(f"/api/week?sport={sport}"), (200, summary(sport)))
        self.assertEqual(self.get("/api/week"), (200, summary("run")))
        # Ошибки прежнего маршрута остаются в виде FastAPI, даже если источник в адресе недоступен.
        status, body = self.get("/api/week?sport=swim&source=garmin")
        self.assertEqual(status, 422)
        self.assertIn("detail", body)
        self.assertNotIn("error", body)
        # Корневой путь /api без завершающего слэша не должен попадать в SPA fallback.
        self.assertEqual(self.get("/api")[0], 404)

    def test_spa_is_served_with_build_on_disk_and_legacy_unchanged(self):
        build = REPO_ROOT / "apps" / "web" / "build"
        self.assertTrue((build / "index.html").is_file(), "нет apps/web/build/index.html — сначала npm run build")
        self.assertTrue((build / "_app").is_dir(), "нет apps/web/build/_app/ — сначала npm run build")

        status, headers, body = self.fetch("/")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "text/html")
        self.assertIn(b"/_app/", body)

        # SPA fallback: клиентские маршруты без расширения отдают index.html.
        for path in ("/weeks", "/sources"):
            with self.subTest(path=path):
                status, headers, body = self.fetch(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers.get_content_type(), "text/html")
                self.assertIn(b"/_app/", body)

        # Статический ассет сборки отдаётся как файл с верным типом.
        asset = next((p for p in (build / "_app").rglob("*.js")), None)
        self.assertIsNotNone(asset, "в build/_app/ нет JS-файлов")
        status, headers, _ = self.fetch(f"/{asset.relative_to(build)}")
        self.assertEqual(status, 200)
        self.assertIn(headers.get_content_type(), ("text/javascript", "application/javascript"))

        # Прежняя страница одной недели не меняется.
        for path in ("/legacy", "/legacy/"):
            with self.subTest(path=path):
                status, _, body = self.fetch(path)
                self.assertEqual((status, b"/api/week" in body), (200, True))

    def test_client_files_are_revalidated_and_api_is_untouched(self):
        """Страницы — с Cache-Control: no-cache и 304 по ETag; ответы API — без заголовка."""
        for path in ("/", "/legacy", "/legacy/"):
            with self.subTest(path=path):
                status, headers, _ = self.fetch(path)
                self.assertEqual((status, headers.get("cache-control")), (200, "no-cache"))
                self.assertTrue(headers.get("etag"))
                # Файл не изменился: условный запрос даёт 304 без тела и с тем же заголовком.
                status, headers, body = self.fetch(path, {"If-None-Match": headers["etag"]})
                self.assertEqual((status, body), (304, b""))
                self.assertEqual(headers.get("cache-control"), "no-cache")

        for path, expected in (
            ("/api/week?sport=bike", 200),
            ("/api/v1/weeks?source=demo&sport=run&week=2026-12-07", 200),
            ("/api/v1/activities/demo:current:2", 200),
            ("/api/v1/weeks?source=garmin&sport=run&week=2026-12-07", 503),
        ):
            with self.subTest(path=path):
                status, headers, _ = self.fetch(path)
                self.assertEqual(status, expected)
                self.assertIsNone(headers.get("cache-control"))

    def test_documentation_lists_both_apis(self):
        status, body = self.get("/openapi.json")
        self.assertEqual(status, 200)
        self.assertTrue({"/api/week", "/api/v1/weeks", "/api/v1/activities/{activity_id}"} <= set(body["paths"]))


if __name__ == "__main__":
    unittest.main()
