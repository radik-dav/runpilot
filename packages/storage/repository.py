"""Репозиторий RunPilot: каждая операция — одно соединение и одна транзакция PostgreSQL.

Репозиторий работает от имени локального пользователя: до входа и разделения профилей (этап M6)
профиль один. Соединение открывается на операцию, поэтому репозиторий безопасен для нескольких потоков.
"""

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from json import dumps
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .config import DEFAULT_TIMEZONE, db_url, profile_timezone
from .connection import connect
from .errors import SourceNotActive, StorageNotConfigured, StorageValidationError, SyncNotRunning
from .models import (
    ERROR_PROCESS_RESTARTED,
    ERROR_SOURCE_DISCONNECTED,
    FINISHED_SYNC_STATES,
    LOCAL_ACCOUNT_REF,
    LOCAL_LOCALE,
    LOCAL_USER_ID,
    SPORTS,
    SUCCESSFUL_SYNC_STATES,
    Activity,
    ActivityRecord,
    CoverageInterval,
    Source,
    Sync,
    User,
)

_SOURCE_COLUMNS = "id, provider, account_ref, state, last_success_at, created_at"
_ACTIVITY_COLUMNS = (
    "id, source_id, external_id, started_at, sport, distance_m, duration_s, created_at, updated_at"
)
_RUNNING_INDEX = "syncs_one_running_idx"

_UPSERT_USER = """
INSERT INTO users (id, timezone, locale, created_at)
VALUES (%s, %s, %s, %s)
ON CONFLICT (id) DO UPDATE SET timezone = EXCLUDED.timezone
WHERE users.timezone IS DISTINCT FROM EXCLUDED.timezone
"""

_UPSERT_ACTIVITY = """
INSERT INTO activities (
    user_id, source_id, external_id, started_at, sport, distance_m, duration_s, created_at, updated_at
)
VALUES (
    %(user_id)s, %(source_id)s, %(external_id)s, %(started_at)s, %(sport)s,
    %(distance_m)s, %(duration_s)s, %(now)s, %(now)s
)
ON CONFLICT (source_id, external_id) DO UPDATE SET
    started_at = EXCLUDED.started_at,
    sport = EXCLUDED.sport,
    distance_m = EXCLUDED.distance_m,
    duration_s = EXCLUDED.duration_s,
    updated_at = EXCLUDED.updated_at
WHERE (activities.started_at, activities.sport, activities.distance_m, activities.duration_s)
    IS DISTINCT FROM (EXCLUDED.started_at, EXCLUDED.sport, EXCLUDED.distance_m, EXCLUDED.duration_s)
"""

# Счётчики и смещение растут, нижняя граница — минимум по времени старта. Подтверждение держится,
# пока нет дублей и пропусков из-за времени или идентификатора и пока есть сам интервал.
_ADVANCE_SYNC = """
UPDATE syncs SET
    offset_count = offset_count + %(received)s,
    records_received = records_received + %(received)s,
    records_saved = records_saved + %(saved)s,
    duplicates_skipped = duplicates_skipped + %(duplicates)s,
    in_page_duplicates = in_page_duplicates + %(in_page_duplicates)s,
    records_skipped = records_skipped + %(skipped)s,
    covered_from = LEAST(covered_from, %(oldest)s::timestamptz),
    coverage_confirmed = (
        duplicates_skipped + %(duplicates)s = 0
        AND records_skipped + %(skipped)s = 0
        AND COALESCE(LEAST(covered_from, %(oldest)s::timestamptz) < covered_until, false)
    )
WHERE id = %(sync_id)s AND state = 'running'
RETURNING *
"""

_FINISH_SYNC = """
UPDATE syncs
SET state = %(state)s, finished_at = %(finished_at)s, error_code = %(error_code)s, diagnostics = %(diagnostics)s
WHERE id = %(sync_id)s AND state = 'running'
RETURNING source_id
"""


def utc_now() -> datetime:
    """Момент операции в UTC; все времена записей ставит приложение, а не база."""
    return datetime.now(timezone.utc)


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StorageValidationError(f"{field} должен быть непустой строкой")
    return value.strip()


def _require_count(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StorageValidationError(f"{field} должен быть неотрицательным целым")
    return value


def _require_instant(value: object, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise StorageValidationError(f"{field} должен быть датой и временем с зоной")
    return value


def _require_metric(value: object, field: str, external_id: str) -> Decimal | None:
    if value is None:
        return None
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise StorageValidationError(
            f"{field} занятия {external_id} должен быть неотрицательным Decimal или NULL"
        )
    return value


def _activity_rows(
    activities: Sequence[ActivityRecord],
) -> list[tuple[str, datetime, str, Decimal | None, Decimal | None]]:
    rows: list[tuple[str, datetime, str, Decimal | None, Decimal | None]] = []
    seen: set[str] = set()
    for index, activity in enumerate(activities):
        external_id = _require_text(getattr(activity, "external_id", None), f"external_id записи {index}")
        if external_id in seen:
            raise StorageValidationError(f"в странице повторяется внешний идентификатор {external_id}")
        seen.add(external_id)
        started_at = _require_instant(
            getattr(activity, "started_at", None), f"started_at занятия {external_id}"
        )
        sport = getattr(activity, "sport", None)
        if sport not in SPORTS:
            raise StorageValidationError(
                f"спорт занятия {external_id} должен быть одним из: {', '.join(SPORTS)}"
            )
        rows.append(
            (
                external_id,
                started_at,
                sport,
                _require_metric(getattr(activity, "distance_m", None), "distance_m", external_id),
                _require_metric(getattr(activity, "duration_s", None), "duration_s", external_id),
            )
        )
    return rows


def _diagnostics_json(diagnostics: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    items = list(diagnostics)
    if not all(isinstance(item, Mapping) and all(isinstance(key, str) for key in item) for item in items):
        raise StorageValidationError("диагностики должны быть списком объектов со строковыми ключами")
    try:
        dumps(items, allow_nan=False)
    except (TypeError, ValueError):
        raise StorageValidationError("диагностики должны быть списком JSON-сериализуемых объектов") from None
    return items


def _user(row: dict[str, Any]) -> User:
    return User(id=row["id"], timezone=row["timezone"], locale=row["locale"], created_at=row["created_at"])


def _source(row: dict[str, Any]) -> Source:
    return Source(
        id=row["id"],
        provider=row["provider"],
        account_ref=row["account_ref"],
        state=row["state"],
        last_success_at=row["last_success_at"],
        created_at=row["created_at"],
    )


def _sync(row: dict[str, Any]) -> Sync:
    return Sync(
        id=row["id"],
        source_id=row["source_id"],
        state=row["state"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        offset_count=row["offset_count"],
        records_received=row["records_received"],
        records_saved=row["records_saved"],
        duplicates_skipped=row["duplicates_skipped"],
        in_page_duplicates=row["in_page_duplicates"],
        records_skipped=row["records_skipped"],
        covered_from=row["covered_from"],
        covered_until=row["covered_until"],
        coverage_confirmed=row["coverage_confirmed"],
        error_code=row["error_code"],
        diagnostics=row["diagnostics"],
    )


def _activity(row: dict[str, Any]) -> Activity:
    return Activity(
        id=row["id"],
        source_id=row["source_id"],
        external_id=row["external_id"],
        started_at=row["started_at"],
        sport=row["sport"],
        distance_m=row["distance_m"],
        duration_s=row["duration_s"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class Repository:
    """Данные локального профиля; `timezone` — зона профиля, она записывается при первом обращении."""

    def __init__(self, db_url: str, *, timezone: str = DEFAULT_TIMEZONE) -> None:
        if not db_url:
            raise StorageNotConfigured("не задан адрес базы")
        try:
            ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise StorageValidationError(f"неизвестный часовой пояс {timezone!r}") from None
        self._db_url = db_url
        self._timezone = timezone

    @classmethod
    def from_env(cls) -> "Repository | None":
        """Репозиторий по `RUNPILOT_DB_URL` и `RUNPILOT_TIMEZONE`; без адреса базы — `None`."""
        url = db_url()
        return None if url is None else cls(url, timezone=profile_timezone())

    @contextmanager
    def _transaction(self) -> Iterator[psycopg.Connection[Any]]:
        with connect(self._db_url, row_factory=dict_row) as conn:
            yield conn

    def _ensure_local_user(self, conn: psycopg.Connection[Any]) -> None:
        conn.execute(_UPSERT_USER, (LOCAL_USER_ID, self._timezone, LOCAL_LOCALE, utc_now()))

    def ensure_local_user(self) -> User:
        """Создаёт локального пользователя, если его нет; зона записи следует настройке `RUNPILOT_TIMEZONE`."""
        with self._transaction() as conn:
            self._ensure_local_user(conn)
            row = conn.execute("SELECT * FROM users WHERE id = %s", (LOCAL_USER_ID,)).fetchone()
        return _user(row)

    def get_or_create_source(self, provider: str) -> Source:
        """Источник по провайдеру; существующий возвращается в любом состоянии и не активируется заново."""
        provider = _require_text(provider, "provider")
        with self._transaction() as conn:
            self._ensure_local_user(conn)
            row = conn.execute(
                "INSERT INTO sources (user_id, provider, account_ref, state, created_at) "
                f"VALUES (%s, %s, %s, 'active', %s) ON CONFLICT (user_id, provider, account_ref) DO NOTHING "
                f"RETURNING {_SOURCE_COLUMNS}",
                (LOCAL_USER_ID, provider, LOCAL_ACCOUNT_REF, utc_now()),
            ).fetchone()
            if row is None:
                row = conn.execute(
                    f"SELECT {_SOURCE_COLUMNS} FROM sources WHERE user_id = %s AND provider = %s AND account_ref = %s",
                    (LOCAL_USER_ID, provider, LOCAL_ACCOUNT_REF),
                ).fetchone()
        return _source(row)

    def get_source(self, source_id: UUID) -> Source | None:
        with self._transaction() as conn:
            row = conn.execute(
                f"SELECT {_SOURCE_COLUMNS} FROM sources WHERE id = %s AND user_id = %s",
                (source_id, LOCAL_USER_ID),
            ).fetchone()
        return None if row is None else _source(row)

    def get_source_by_provider(self, provider: str) -> Source | None:
        """Источник локального профиля по ключу провайдера (`garmin`) или `None`, если записи ещё нет."""
        provider = _require_text(provider, "provider")
        with self._transaction() as conn:
            row = conn.execute(
                f"SELECT {_SOURCE_COLUMNS} FROM sources "
                "WHERE user_id = %s AND provider = %s AND account_ref = %s",
                (LOCAL_USER_ID, provider, LOCAL_ACCOUNT_REF),
            ).fetchone()
        return None if row is None else _source(row)

    def list_sources(self) -> list[Source]:
        with self._transaction() as conn:
            rows = conn.execute(
                f"SELECT {_SOURCE_COLUMNS} FROM sources WHERE user_id = %s ORDER BY created_at, id",
                (LOCAL_USER_ID,),
            ).fetchall()
        return [_source(row) for row in rows]

    def get_sync(self, sync_id: UUID) -> Sync | None:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM syncs WHERE id = %s AND user_id = %s", (sync_id, LOCAL_USER_ID)
            ).fetchone()
        return None if row is None else _sync(row)

    def latest_sync(self, source_id: UUID) -> Sync | None:
        """Последний импорт источника по времени запуска или `None`, если чтение ещё не запускалось."""
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM syncs WHERE source_id = %s AND user_id = %s ORDER BY started_at DESC LIMIT 1",
                (source_id, LOCAL_USER_ID),
            ).fetchone()
        return None if row is None else _sync(row)

    def start_sync(self, source_id: UUID) -> tuple[Sync, bool]:
        """Начинает импорт активного источника; возвращает импорт и признак того, что он начат.

        Если источник уже импортируется, возвращается выполняемый импорт с признаком `False`.
        Гонку двух сессий закрывает частичный уникальный индекс `syncs_one_running_idx`.
        """
        now = utc_now()
        with self._transaction() as conn:
            try:
                with conn.transaction():
                    row = conn.execute(
                        "INSERT INTO syncs (id, user_id, source_id, state, started_at, covered_until) "
                        "SELECT %s, s.user_id, s.id, 'running', %s, %s FROM sources s "
                        "WHERE s.id = %s AND s.user_id = %s AND s.state = 'active' RETURNING *",
                        (uuid4(), now, now, source_id, LOCAL_USER_ID),
                    ).fetchone()
                    if row is None:
                        raise SourceNotActive("источник отключён или не найден: импорт не начат")
            except UniqueViolation as exc:
                if exc.diag.constraint_name != _RUNNING_INDEX:
                    raise
                row = conn.execute(
                    "SELECT * FROM syncs WHERE source_id = %s AND state = 'running'", (source_id,)
                ).fetchone()
                return _sync(row), False
        return _sync(row), True

    def write_page(
        self,
        sync_id: UUID,
        *,
        activities: Sequence[ActivityRecord],
        received: int,
        duplicates_skipped: int = 0,
        records_skipped: int = 0,
        in_page_duplicates: int = 0,
    ) -> Sync:
        """Записывает страницу и прогресс импорта одной транзакцией и возвращает обновлённый импорт.

        `received` — сколько записей получено (на столько растёт смещение), `duplicates_skipped` —
        повторы и пересечения страниц, `records_skipped` — из-за времени или идентификатора,
        `in_page_duplicates` — повторы внутри одной страницы. Первые два вида пропусков
        снимают подтверждение покрытия до конца импорта, дубль внутри страницы — нет.
        Ошибка не оставляет ни занятий, ни сдвига счётчиков.
        """
        rows = _activity_rows(activities)
        params: dict[str, Any] = {
            "sync_id": sync_id,
            "received": _require_count(received, "received"),
            "saved": len(rows),
            "duplicates": _require_count(duplicates_skipped, "duplicates_skipped"),
            "in_page_duplicates": _require_count(in_page_duplicates, "in_page_duplicates"),
            "skipped": _require_count(records_skipped, "records_skipped"),
            "oldest": min((row[1] for row in rows), default=None),
        }
        now = utc_now()
        with self._transaction() as conn:
            sync = conn.execute(_ADVANCE_SYNC, params).fetchone()
            if sync is None:
                raise SyncNotRunning(f"импорт {sync_id} не выполняется: страница не записана")
            with conn.cursor() as cursor:
                cursor.executemany(_UPSERT_ACTIVITY, [
                    {
                        "user_id": sync["user_id"],
                        "source_id": sync["source_id"],
                        "external_id": external_id,
                        "started_at": started_at,
                        "sport": sport,
                        "distance_m": distance_m,
                        "duration_s": duration_s,
                        "now": now,
                    }
                    for external_id, started_at, sport, distance_m, duration_s in rows
                ])
        return _sync(sync)

    def finish_sync(
        self,
        sync_id: UUID,
        *,
        state: str,
        error_code: str | None = None,
        diagnostics: Sequence[Mapping[str, Any]] = (),
    ) -> bool:
        """Переводит выполняемый импорт в конечное состояние; `False`, если он уже не выполняется.

        При `complete` и `partial` в той же транзакции обновляется время последнего успешного
        обновления источника. Диагностики замещают сохранённый список.
        """
        if state not in FINISHED_SYNC_STATES:
            raise StorageValidationError(f"состояние {state!r} не является конечным состоянием импорта")
        error_code = None if error_code is None else _require_text(error_code, "error_code")
        payload = Jsonb(_diagnostics_json(diagnostics))
        finished_at = utc_now()
        with self._transaction() as conn:
            row = conn.execute(
                _FINISH_SYNC,
                {
                    "state": state,
                    "finished_at": finished_at,
                    "error_code": error_code,
                    "diagnostics": payload,
                    "sync_id": sync_id,
                },
            ).fetchone()
            if row is None:
                return False
            if state in SUCCESSFUL_SYNC_STATES:
                conn.execute(
                    "UPDATE sources SET last_success_at = %s WHERE id = %s", (finished_at, row["source_id"])
                )
        return True

    def interrupt_after_restart(self) -> int:
        """Отмечает все выполняемые импорты как `interrupted` с кодом `process_restarted`; возвращает их число."""
        with self._transaction() as conn:
            cursor = conn.execute(
                "UPDATE syncs SET state = 'interrupted', error_code = %s, finished_at = %s WHERE state = 'running'",
                (ERROR_PROCESS_RESTARTED, utc_now()),
            )
        return cursor.rowcount

    def disconnect_source(self, source_id: UUID) -> bool:
        """Отключает источник: выполняемый импорт прерывается (`source_disconnected`), история сохраняется."""
        with self._transaction() as conn:
            found = conn.execute(
                "UPDATE sources SET state = 'disconnected' WHERE id = %s AND user_id = %s RETURNING id",
                (source_id, LOCAL_USER_ID),
            ).fetchone()
            if found is None:
                return False
            conn.execute(
                "UPDATE syncs SET state = 'interrupted', error_code = %s, finished_at = %s "
                "WHERE source_id = %s AND state = 'running'",
                (ERROR_SOURCE_DISCONNECTED, utc_now(), source_id),
            )
        return True

    def delete_source(self, source_id: UUID) -> bool:
        """Удаляет источник вместе с импортами и занятиями (каскад внешних ключей); `False`, если не найден."""
        with self._transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM sources WHERE id = %s AND user_id = %s", (source_id, LOCAL_USER_ID)
            )
        return cursor.rowcount == 1

    def get_activity(self, activity_id: UUID) -> Activity | None:
        """Занятие локального профиля по идентификатору."""
        with self._transaction() as conn:
            row = conn.execute(
                f"SELECT {_ACTIVITY_COLUMNS} FROM activities WHERE id = %s AND user_id = %s",
                (activity_id, LOCAL_USER_ID),
            ).fetchone()
        return None if row is None else _activity(row)

    def has_activities(self, source_id: UUID) -> bool:
        """Есть ли у источника хотя бы одно сохранённое занятие (снимок для обзора недель)."""
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT 1 AS present FROM activities WHERE source_id = %s AND user_id = %s LIMIT 1",
                (source_id, LOCAL_USER_ID),
            ).fetchone()
        return row is not None

    def confirmed_coverage(self, source_id: UUID) -> list[CoverageInterval]:
        """Объединение подтверждённых интервалов импортов источника: слитые, без пересечений, по порядку."""
        with self._transaction() as conn:
            rows = conn.execute(
                "SELECT covered_from, covered_until FROM syncs "
                "WHERE source_id = %s AND user_id = %s AND coverage_confirmed "
                "AND covered_from IS NOT NULL AND covered_until IS NOT NULL AND covered_from < covered_until "
                "ORDER BY covered_from, covered_until",
                (source_id, LOCAL_USER_ID),
            ).fetchall()
        merged: list[CoverageInterval] = []
        for row in rows:
            start, end = row["covered_from"], row["covered_until"]
            if merged and start <= merged[-1].covered_until:
                last = merged[-1]
                merged[-1] = CoverageInterval(last.covered_from, max(last.covered_until, end))
            else:
                merged.append(CoverageInterval(start, end))
        return merged

    def activities_in_window(
        self, source_id: UUID, *, starts_at: datetime, ends_at: datetime
    ) -> list[Activity]:
        """Занятия источника с началом в полуинтервале `[starts_at, ends_at)` по UTC, по времени старта."""
        _require_instant(starts_at, "starts_at")
        _require_instant(ends_at, "ends_at")
        with self._transaction() as conn:
            rows = conn.execute(
                f"SELECT {_ACTIVITY_COLUMNS} FROM activities "
                "WHERE user_id = %s AND source_id = %s AND started_at >= %s AND started_at < %s "
                "ORDER BY started_at, external_id",
                (LOCAL_USER_ID, source_id, starts_at, ends_at),
            ).fetchall()
        return [_activity(row) for row in rows]
