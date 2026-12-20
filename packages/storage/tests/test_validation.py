"""Проверки записи срабатывают до соединения с базой: адрес ниже недоступен, ошибок подключения нет."""

import unittest
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from psycopg.conninfo import make_conninfo

from packages.storage import Repository, StorageUnavailable, StorageValidationError, connect
from packages.storage.errors import connection_problem
from packages.storage.tests.support import (
    SENTINELS,
    UNREACHABLE_URL,
    BASE_MOMENT,
    DatabaseTestCase,
    admin_db_url,
    record,
)


class WritePageValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        # База по адресу недоступна: проверка, не вызвавшая StorageValidationError, падает как StorageUnavailable.
        self.repo = Repository(UNREACHABLE_URL)
        self.sync_id = uuid4()

    def write_page(self, **changes: object) -> None:
        params: dict[str, object] = {"activities": [record(1)], "received": 1}
        params.update(changes)
        self.repo.write_page(self.sync_id, **params)  # type: ignore[arg-type]

    def assert_invalid(self, **changes: object) -> None:
        with self.assertRaises(StorageValidationError):
            self.write_page(**changes)

    def test_sport_must_be_run_bike_or_other(self) -> None:
        self.assert_invalid(activities=[record(1, sport="swim")])

    def test_started_at_must_carry_a_zone(self) -> None:
        self.assert_invalid(activities=[record(1, started_at=datetime(2026, 12, 1, 6, 0))])
        self.assert_invalid(activities=[record(1, started_at="2026-12-01T06:00:00Z")])

    def test_metrics_must_be_non_negative_decimals(self) -> None:
        for field in ("distance_m", "duration_s"):
            for value in (Decimal("-0.01"), Decimal("NaN"), Decimal("Infinity"), 1000.5, "-1"):
                with self.subTest(field=field, value=value):
                    self.assert_invalid(activities=[record(1, **{field: value})])

    def test_external_id_must_be_a_non_empty_string(self) -> None:
        self.assert_invalid(activities=[record(1, external_id="")])
        self.assert_invalid(activities=[object()])

    def test_external_id_must_be_unique_within_page(self) -> None:
        self.assert_invalid(activities=[record(1), record(1)])

    def test_counts_must_be_non_negative_integers(self) -> None:
        for field in ("received", "duplicates_skipped", "records_skipped"):
            for value in (-1, 1.5, True, "1", None):
                with self.subTest(field=field, value=value):
                    self.assert_invalid(**{field: value})

    def test_second_record_error_leaves_no_connection_attempt(self) -> None:
        # Ошибка во второй записи страницы находится до записи первой: соединение не открывается.
        self.assert_invalid(activities=[record(1), record(2, sport="swim")])


class FinishSyncValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Repository(UNREACHABLE_URL)
        self.sync_id = uuid4()

    def test_state_must_be_final(self) -> None:
        for state in ("running", "done", ""):
            with self.subTest(state=state), self.assertRaises(StorageValidationError):
                self.repo.finish_sync(self.sync_id, state=state)

    def test_error_code_must_be_text(self) -> None:
        with self.assertRaises(StorageValidationError):
            self.repo.finish_sync(self.sync_id, state="failed", error_code="")

    def test_diagnostics_must_be_json_objects(self) -> None:
        for diagnostics in ("code", ["page_limit_reached"], [1], [["code"]], [{"code": {1, 2}}], [{"x": float("nan")}]):
            with self.subTest(diagnostics=diagnostics), self.assertRaises(StorageValidationError):
                self.repo.finish_sync(self.sync_id, state="partial", diagnostics=diagnostics)


class WindowValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Repository(UNREACHABLE_URL)

    def test_window_bounds_must_carry_a_zone(self) -> None:
        naive = datetime(2026, 12, 1)
        with self.assertRaises(StorageValidationError):
            self.repo.activities_in_window(uuid4(), starts_at=naive, ends_at=BASE_MOMENT)
        with self.assertRaises(StorageValidationError):
            self.repo.activities_in_window(uuid4(), starts_at=BASE_MOMENT, ends_at=naive)


class ConnectionProblemTests(unittest.TestCase):
    def assert_safe(self, exc: StorageUnavailable) -> None:
        for sentinel in SENTINELS:
            self.assertNotIn(sentinel, str(exc))
            self.assertNotIn(sentinel, repr(exc))
        self.assertIsNone(exc.__cause__)
        self.assertIsNone(exc.__context__)

    def test_unreachable_server_is_reported_by_category(self) -> None:
        with self.assertRaises(StorageUnavailable) as caught:
            connect(UNREACHABLE_URL)
        self.assertEqual(str(caught.exception), "сервер не отвечает: соединение отклонено")
        self.assert_safe(caught.exception)

    def test_repository_wraps_connection_failure(self) -> None:
        with self.assertRaises(StorageUnavailable) as caught:
            Repository(UNREACHABLE_URL).get_source(uuid4())
        self.assert_safe(caught.exception)

    def test_malformed_url_is_not_echoed(self) -> None:
        for url in ("sentinel-password", "postgresql://"):
            with self.subTest(url=url), self.assertRaises(StorageUnavailable) as caught:
                connect(url)
            self.assert_safe(caught.exception)

    def test_category_is_recognised_without_returning_text(self) -> None:
        class FakeError(Exception):
            pass

        error = FakeError(
            'connection to server at "10.0.0.1", port 5433 failed: FATAL:  password authentication failed'
        )
        self.assertEqual(connection_problem(error), "ошибка аутентификации")
        self.assertEqual(connection_problem(FakeError("something new")), "соединение с базой не установлено")


class ConnectionProblemOnDatabaseTests(DatabaseTestCase):
    """Категории на настоящем сервере; без базы класс пропускается."""

    def test_wrong_password_is_authentication_problem(self) -> None:
        url = make_conninfo(admin_db_url(), password="sentinel-wrong-password")
        with self.assertRaises(StorageUnavailable) as caught:
            connect(url)
        self.assertEqual(str(caught.exception), "ошибка аутентификации")
        self.assertNotIn("sentinel-wrong-password", str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)

    def test_missing_database_is_named_as_such(self) -> None:
        url = make_conninfo(admin_db_url(), dbname="runpilot_test_absent")
        with self.assertRaises(StorageUnavailable) as caught:
            connect(url)
        self.assertEqual(str(caught.exception), "база или роль не существует")

    def test_successful_connection_keeps_utc_session(self) -> None:
        with connect(admin_db_url(), autocommit=True) as conn:
            self.assertEqual(conn.execute("SHOW timezone").fetchone()[0], "UTC")


if __name__ == "__main__":
    unittest.main()
