"""Обвязка тестов хранилища: своя база на класс тестов и пропуск с сообщением без PostgreSQL."""

import atexit
import os
import secrets
import sys
import threading
import unittest
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from packages.storage.connection import connect
from packages.storage.errors import StorageUnavailable
from packages.storage.migrate import MIGRATIONS_DIR, apply_migrations
from packages.storage.models import ActivityRecord, Source, Sync
from packages.storage.repository import Repository

TEST_DB_URL_ENV = "RUNPILOT_TEST_DB_URL"
DB_PASSWORD_ENV = "RUNPILOT_DB_PASSWORD"
START_DATABASE_HINT = "docker compose up -d"
BASE_MOMENT = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
# Ничего не слушает: соединение отклоняется сразу, пароль-метка ищется в сообщениях об ошибках.
UNREACHABLE_URL = "postgresql://runpilot:sentinel-password@127.0.0.1:1/none"
SENTINELS = ("sentinel-password", "127.0.0.1", "/none")

_status: tuple[bool, str] | None = None
_skipped: list[tuple[str, int]] = []


def admin_db_url() -> str:
    """Адрес административной базы тестов — `postgres` с правом создавать базы."""
    if url := os.environ.get(TEST_DB_URL_ENV, "").strip():
        return url
    password = quote(os.environ.get(DB_PASSWORD_ENV, "").strip() or "runpilot", safe="")
    return f"postgresql://runpilot:{password}@127.0.0.1:5433/postgres"


def database_status() -> tuple[bool, str]:
    """Доступна ли база тестов и, если нет, по какой причине; проверяется один раз за процесс."""
    global _status
    if _status is None:
        try:
            with connect(admin_db_url(), autocommit=True, connect_timeout=3) as conn:
                conn.execute("SELECT 1")
        except StorageUnavailable as exc:
            _status = (False, str(exc))
        else:
            _status = (True, "")
    return _status


def require_database(cls: type[unittest.TestCase]) -> None:
    """Пропускает класс тестов целиком, если база недоступна, и учитывает число пропущенных тестов."""
    available, reason = database_status()
    if not available:
        total = sum(1 for _ in unittest.defaultTestLoader.loadTestsFromTestCase(cls))
        _skipped.append((cls.__name__, total))
        raise unittest.SkipTest(f"нужна PostgreSQL: {reason}")


@atexit.register
def _report_skipped() -> None:
    if not _skipped:
        return
    total = sum(count for _, count in _skipped)
    classes = ", ".join(f"{name} ({count})" for name, count in _skipped)
    print(
        f"\nТесты хранилища пропущены, всего {total}: {_status[1] if _status else ''}.",
        f"Классы: {classes}.",
        f"Поднимите базу командой `{START_DATABASE_HINT}` или задайте {TEST_DB_URL_ENV} "
        "— адрес административной базы postgres с правом создавать базы.",
        sep="\n",
        file=sys.stderr,
    )


class TestDatabase:
    """База `runpilot_test_<случайный суффикс>`; миграции применяются при создании, `close()` её удаляет."""

    def __init__(self, *, migrate: bool = True) -> None:
        self.name = f"runpilot_test_{secrets.token_hex(6)}"
        with connect(admin_db_url(), autocommit=True) as admin:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(self.name)))
        self.url = make_conninfo(admin_db_url(), dbname=self.name)
        try:
            if migrate:
                self.apply_migrations()
        except BaseException:
            self.close()
            raise

    def apply_migrations(self, directory: Path = MIGRATIONS_DIR) -> list[str]:
        with connect(self.url, autocommit=True) as conn:
            return apply_migrations(conn, directory)

    def open(self) -> psycopg.Connection[Any]:
        """Соединение с базой теста для проверок напрямую SQL."""
        return connect(self.url, autocommit=True, row_factory=dict_row)

    def reset(self) -> None:
        """Очищает данные между тестами: удаляет пользователя, зависимые записи уходят каскадом."""
        with self.open() as conn:
            conn.execute("DELETE FROM users")

    def close(self) -> None:
        with connect(admin_db_url(), autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(self.name)))


def count(database: TestDatabase, table: str, **where: object) -> int:
    """Число строк таблицы в базе теста; именованные аргументы добавляют условия равенства."""
    with database.open() as conn:
        query = sql.SQL("SELECT count(*) AS total FROM {}").format(sql.Identifier(table))
        if where:
            query += sql.SQL(" WHERE ") + sql.SQL(" AND ").join(
                sql.SQL("{} = %s").format(sql.Identifier(column)) for column in where
            )
        return conn.execute(query, tuple(where.values())).fetchone()["total"]


def record(
    index: int,
    *,
    external_id: str | None = None,
    started_at: datetime = BASE_MOMENT,
    sport: str = "run",
    distance_m: Decimal | None = Decimal("10000.00"),
    duration_s: Decimal | None = Decimal("3000.00"),
) -> ActivityRecord:
    """Синтетическое занятие с идентификатором `9000000000NN`; время и метрики вымышлены."""
    return ActivityRecord(
        external_id=str(900000000000 + index) if external_id is None else external_id,
        started_at=started_at,
        sport=sport,
        distance_m=distance_m,
        duration_s=duration_s,
    )


def started_sync(repo: Repository, provider: str = "garmin") -> tuple[Source, Sync]:
    """Источник и только что начатый импорт."""
    source = repo.get_or_create_source(provider)
    sync, _ = repo.start_sync(source.id)
    return source, sync


@contextmanager
def empty_database() -> Iterator[TestDatabase]:
    """База на один тест без миграций — для проверок самого раннера."""
    database = TestDatabase(migrate=False)
    try:
        yield database
    finally:
        database.close()


@contextmanager
def scratch_migrations(files: dict[str, str]) -> Iterator[Path]:
    """Временный каталог с файлами миграций `{имя файла: SQL}`."""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="runpilot_migrations_") as temp:
        directory = Path(temp)
        for name, text in files.items():
            (directory / name).write_text(text, encoding="utf-8")
        yield directory


def run_concurrently(worker: Callable[[], None], *, sessions: int) -> None:
    """Запускает функцию в нескольких потоках одновременно; исключение потока падает с тестом."""
    barrier = threading.Barrier(sessions)
    lock = threading.Lock()
    failures: list[Exception] = []

    def session() -> None:
        try:
            barrier.wait(timeout=10)
            worker()
        except Exception as exc:
            with lock:
                failures.append(exc)

    threads = [threading.Thread(target=session) for _ in range(sessions)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    if failures:
        raise AssertionError(f"потоки завершились с ошибкой: {failures!r}")


class DatabaseTestCase(unittest.TestCase):
    """Тесты, которым нужна PostgreSQL: класс пропускается целиком, если база недоступна."""

    @classmethod
    def setUpClass(cls) -> None:
        require_database(cls)


class RepositoryTestCase(DatabaseTestCase):
    """Класс тестов с собственной базой: `self.repo` работает с ней, данные очищаются перед каждым тестом."""

    repo: Repository
    database: TestDatabase

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.database = TestDatabase()
        cls.addClassCleanup(cls.database.close)
        cls.repo = Repository(cls.database.url)

    def setUp(self) -> None:
        self.database.reset()

    def assertRows(self, table: str, expected: int, **where: object) -> None:
        self.assertEqual(count(self.database, table, **where), expected)
