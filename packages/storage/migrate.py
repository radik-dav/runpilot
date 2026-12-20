"""Раннер SQL-миграций: файлы `migrations/NNNN_имя.sql` по порядку номеров, каждый в одной транзакции.

Команда: `uv run python -m packages.storage.migrate [адрес базы]`; без аргумента адрес берётся
из `RUNPILOT_DB_URL`.
"""

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import psycopg

from .config import db_url
from .connection import connect
from .errors import MigrationError, StorageUnavailable

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"
MIGRATION_NAME = re.compile(r"\d{4}_[a-z0-9_]+\.sql")

NOT_CONFIGURED = 2
FAILED = 1

_LOCK = "hashtext('runpilot.schema_migrations')"


def migration_files(directory: Path = MIGRATIONS_DIR) -> list[Path]:
    """Файлы миграций по порядку номеров; неверное имя или повтор номера — ошибка."""
    if not directory.is_dir():
        raise MigrationError("каталог миграций не найден", str(directory))
    files = sorted(directory.glob("*.sql"))
    numbers: set[str] = set()
    for path in files:
        if MIGRATION_NAME.fullmatch(path.name) is None:
            raise MigrationError("имя файла миграции должно быть вида NNNN_имя.sql", path.name)
        number = path.name[:4]
        if number in numbers:
            raise MigrationError("номер миграции повторяется", path.name)
        numbers.add(number)
    return files


def apply_migrations(conn: psycopg.Connection[Any], directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Применяет к базе неприменённые файлы каталога и возвращает их имена.

    Соединение должно быть в `autocommit`: тогда каждый файл попадает в собственную транзакцию
    вместе со своей записью в `schema_migrations`. Консультативная блокировка не даёт двум раннерам
    выполнять каталог одновременно.
    """
    conn.execute(f"SELECT pg_advisory_lock({_LOCK})")
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        applied = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
        files = migration_files(directory)
        if unknown := sorted(applied.difference(path.name for path in files)):
            raise MigrationError("в базе есть миграции, которых нет в каталоге: " + ", ".join(unknown), unknown[0])
        applied_now: list[str] = []
        for path in files:
            if path.name in applied:
                continue
            try:
                with conn.transaction():
                    conn.execute(path.read_text(encoding="utf-8"))
                    conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            except psycopg.Error as exc:
                raise MigrationError(str(exc), path.name) from exc
            applied_now.append(path.name)
        return applied_now
    finally:
        if not conn.closed and not conn.broken:
            conn.execute(f"SELECT pg_advisory_unlock({_LOCK})")


def migrate(db_url: str, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Применяет миграции к базе по адресу и возвращает имена применённых файлов."""
    with connect(db_url, autocommit=True) as conn:
        return apply_migrations(conn, directory)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m packages.storage.migrate",
        description="Применяет SQL-миграции RunPilot к базе PostgreSQL.",
    )
    parser.add_argument("db_url", nargs="?", help="адрес базы; по умолчанию переменная окружения RUNPILOT_DB_URL")
    args = parser.parse_args(argv)
    url = args.db_url or db_url()
    if not url:
        print("RUNPILOT_DB_URL не задан: хранилище не настроено, миграции не применялись.", file=sys.stderr)
        return NOT_CONFIGURED
    try:
        applied = migrate(url)
    except StorageUnavailable as exc:
        print(f"Миграции не применялись: {exc}.", file=sys.stderr)
        return FAILED
    except (MigrationError, psycopg.Error) as exc:
        print(f"Миграции не применены: {exc}", file=sys.stderr)
        return FAILED
    if applied:
        print("Применены миграции: " + ", ".join(applied))
    else:
        print("Новых миграций нет: схема базы актуальна.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
