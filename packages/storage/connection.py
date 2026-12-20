"""Соединение с PostgreSQL: сессия в UTC, ошибка подключения — категорией без адреса базы."""

from typing import Any

import psycopg

from .errors import StorageUnavailable, connection_problem

SESSION_OPTIONS = "-c timezone=UTC"


def connect(db_url: str, **kwargs: Any) -> psycopg.Connection[Any]:
    """Открывает соединение; `kwargs` передаются в `psycopg.connect` (например, `autocommit`, `row_factory`)."""
    try:
        return psycopg.connect(db_url, options=SESSION_OPTIONS, **kwargs)
    except (psycopg.OperationalError, psycopg.ProgrammingError) as exc:
        # Неверный адрес и сбой подключения: текст ошибки не повторяем и не связываем с новой —
        # libpq и psycopg цитируют в нём адрес базы вместе с паролем.
        problem = connection_problem(exc)
    raise StorageUnavailable(problem)
