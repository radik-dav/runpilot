"""Хранилище запусков объяснений: общий протокол `RunStore` поверх PostgreSQL и в памяти.

`PostgresRunStore` хранит запуски, события, доказательства и оценки в базе и работает
от имени локального пользователя. `InMemoryRunStore` — то же поведение без `RUNPILOT_DB_URL`
для демо: запуски живут в памяти процесса и теряются при перезапуске. Обе реализации
проверяют состояния, исходы, виды событий и причины оценки до записи (`StorageValidationError`).
"""

import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime
from json import dumps
from typing import Any, Protocol
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .config import DEFAULT_TIMEZONE
from .connection import connect
from .errors import StorageNotConfigured, StorageValidationError
from .models import (
    ACTIVE_RUN_STATES,
    ERROR_PROCESS_RESTARTED,
    FEEDBACK_REASONS,
    LOCAL_LOCALE,
    LOCAL_USER_ID,
    RUN_EVENT_KINDS,
    RUN_OUTCOMES,
    RUN_STATES,
    Run,
    RunEvent,
    RunFeedback,
)
from .repository import _UPSERT_USER, _require_instant, _require_text, utc_now


def _require_run_state(value: object) -> str:
    if value not in RUN_STATES:
        raise StorageValidationError(f"состояние запуска должно быть одним из: {', '.join(RUN_STATES)}")
    return value


def _require_outcome(value: object) -> str | None:
    if value is not None and value not in RUN_OUTCOMES:
        raise StorageValidationError(f"исход запуска должен быть одним из: {', '.join(RUN_OUTCOMES)}")
    return value


def _require_event_kind(value: object) -> str:
    if value not in RUN_EVENT_KINDS:
        raise StorageValidationError(f"вид события должен быть одним из: {', '.join(RUN_EVENT_KINDS)}")
    return value


def _require_timezone(value: object) -> str:
    value = _require_text(value, "timezone")
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise StorageValidationError(f"неизвестный часовой пояс {value!r}") from None
    return value


def _require_week_start(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime) or not isinstance(value, date):
        raise StorageValidationError("week_start должен быть календарной датой или NULL")
    return value


def _optional_text(value: object, field: str) -> str | None:
    if value is None:
        return None
    return _require_text(value, field)


def _require_json_object(value: object, field: str) -> dict[str, Any]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise StorageValidationError(f"{field} должен быть объектом со строковыми ключами")
    try:
        dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        raise StorageValidationError(f"{field} должен быть JSON-сериализуемым объектом") from None
    return dict(value)


def _optional_json_object(value: object, field: str) -> dict[str, Any] | None:
    if value is None:
        return None
    return _require_json_object(value, field)


def _require_feedback(helpful: object, reason: object) -> tuple[bool, str | None]:
    if not isinstance(helpful, bool):
        raise StorageValidationError("helpful должен быть булевым значением")
    if helpful:
        if reason is not None:
            raise StorageValidationError("при положительной оценке причина должна отсутствовать")
        return True, None
    if reason not in FEEDBACK_REASONS:
        raise StorageValidationError(
            f"причина отрицательной оценки должна быть одной из: {', '.join(FEEDBACK_REASONS)}"
        )
    return False, reason


def _run(row: dict[str, Any]) -> Run:
    return Run(
        id=row["id"],
        source_id=row["source_id"],
        source_key=row["source_key"],
        sport=row["sport"],
        week_start=row["week_start"],
        timezone=row["timezone"],
        state=row["state"],
        outcome=row["outcome"],
        question=row["question"],
        snapshot=row["snapshot"],
        result=row["result"],
        model=row["model"],
        template_version=row["template_version"],
        error_code=row["error_code"],
        clarification=row["clarification"],
        metrics=row["metrics"],
        created_at=row["created_at"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
    )


def _run_event(row: dict[str, Any]) -> RunEvent:
    return RunEvent(
        run_id=row["run_id"],
        seq=row["seq"],
        kind=row["kind"],
        payload=row["payload"],
        created_at=row["created_at"],
    )


def _run_feedback(row: dict[str, Any]) -> RunFeedback:
    return RunFeedback(
        run_id=row["run_id"],
        helpful=row["helpful"],
        reason=row["reason"],
        updated_at=row["updated_at"],
    )


class RunStore(Protocol):
    """Протокол хранилища запусков; `PostgresRunStore` и `InMemoryRunStore` реализуют его одинаково.

    Все чтения ограничены локальным пользователем (`LOCAL_USER_ID`). `append_event` присваивает
    `seq` атомарно как `max(seq) + 1` в пределах запуска, `update_run` при переходе в `running`
    ставит `started_at`, если его ещё нет.
    """

    def create_run(
        self,
        *,
        source_key: str,
        source_id: UUID | None = None,
        sport: str | None = None,
        week_start: date | None = None,
        timezone: str = DEFAULT_TIMEZONE,
        state: str = "queued",
        outcome: str | None = None,
        question: str | None = None,
        snapshot: Mapping[str, Any] | None = None,
        result: Mapping[str, Any] | None = None,
        model: str | None = None,
        template_version: str | None = None,
        error_code: str | None = None,
        clarification: Mapping[str, Any] | None = None,
        metrics: Mapping[str, Any] | None = None,
    ) -> Run: ...

    def get_run(self, run_id: UUID) -> Run | None: ...

    def append_event(self, run_id: UUID, kind: str, payload: Mapping[str, Any]) -> RunEvent: ...

    def events_after(self, run_id: UUID, after_seq: int = 0) -> list[RunEvent]: ...

    def update_run(
        self,
        run_id: UUID,
        *,
        state: str,
        outcome: str | None = None,
        result: Mapping[str, Any] | None = None,
        snapshot: Mapping[str, Any] | None = None,
        error_code: str | None = None,
        metrics: Mapping[str, Any] | None = None,
        finished_at: datetime | None = None,
        model: str | None = None,
        template_version: str | None = None,
        clarification: Mapping[str, Any] | None = None,
        evidence: Mapping[str, list[str]] | None = None,
    ) -> Run: ...

    def set_feedback(self, run_id: UUID, *, helpful: bool, reason: str | None = None) -> RunFeedback: ...

    def get_feedback(self, run_id: UUID) -> RunFeedback | None: ...

    def interrupt_stale_runs(self) -> int: ...


class PostgresRunStore:
    """Запуски объяснений в PostgreSQL; каждое обращение — своё соединение и транзакция."""

    def __init__(self, db_url: str, *, timezone: str = DEFAULT_TIMEZONE) -> None:
        if not db_url:
            raise StorageNotConfigured("не задан адрес базы")
        _require_timezone(timezone)
        self._db_url = db_url
        self._timezone = timezone

    @contextmanager
    def _transaction(self) -> Iterator[psycopg.Connection[Any]]:
        with connect(self._db_url, row_factory=dict_row) as conn:
            yield conn

    def _ensure_local_user(self, conn: psycopg.Connection[Any]) -> None:
        conn.execute(_UPSERT_USER, (LOCAL_USER_ID, self._timezone, LOCAL_LOCALE, utc_now()))

    def create_run(
        self,
        *,
        source_key: str,
        source_id: UUID | None = None,
        sport: str | None = None,
        week_start: date | None = None,
        timezone: str = DEFAULT_TIMEZONE,
        state: str = "queued",
        outcome: str | None = None,
        question: str | None = None,
        snapshot: Mapping[str, Any] | None = None,
        result: Mapping[str, Any] | None = None,
        model: str | None = None,
        template_version: str | None = None,
        error_code: str | None = None,
        clarification: Mapping[str, Any] | None = None,
        metrics: Mapping[str, Any] | None = None,
    ) -> Run:
        source_key = _require_text(source_key, "source_key")
        timezone = _require_timezone(timezone)
        state = _require_run_state(state)
        outcome = _require_outcome(outcome)
        sport = _optional_text(sport, "sport")
        week_start = _require_week_start(week_start)
        question = _optional_text(question, "question")
        snapshot = _optional_json_object(snapshot, "snapshot")
        result = _optional_json_object(result, "result")
        model = _optional_text(model, "model")
        template_version = _optional_text(template_version, "template_version")
        error_code = _optional_text(error_code, "error_code")
        clarification = _optional_json_object(clarification, "clarification")
        metrics = _require_json_object({} if metrics is None else metrics, "metrics")
        run_id = uuid4()
        created_at = utc_now()
        with self._transaction() as conn:
            self._ensure_local_user(conn)
            row = conn.execute(
                "INSERT INTO runs (id, user_id, source_id, source_key, sport, week_start, timezone, state, "
                "outcome, question, snapshot, result, model, template_version, error_code, clarification, "
                "metrics, created_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
                (
                    run_id,
                    LOCAL_USER_ID,
                    source_id,
                    source_key,
                    sport,
                    week_start,
                    timezone,
                    state,
                    outcome,
                    question,
                    Jsonb(snapshot) if snapshot is not None else None,
                    Jsonb(result) if result is not None else None,
                    model,
                    template_version,
                    error_code,
                    Jsonb(clarification) if clarification is not None else None,
                    Jsonb(metrics),
                    created_at,
                ),
            ).fetchone()
        return _run(row)

    def get_run(self, run_id: UUID) -> Run | None:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM runs WHERE id = %s AND user_id = %s", (run_id, LOCAL_USER_ID)
            ).fetchone()
        return None if row is None else _run(row)

    def append_event(self, run_id: UUID, kind: str, payload: Mapping[str, Any]) -> RunEvent:
        kind = _require_event_kind(kind)
        payload = _require_json_object(payload, "payload")
        created_at = utc_now()
        with self._transaction() as conn:
            locked = conn.execute(
                "SELECT id FROM runs WHERE id = %s AND user_id = %s FOR UPDATE",
                (run_id, LOCAL_USER_ID),
            ).fetchone()
            if locked is None:
                raise StorageValidationError(f"запуск {run_id} не найден")
            row = conn.execute(
                "INSERT INTO run_events (run_id, user_id, seq, kind, payload, created_at) "
                "SELECT %(run_id)s, %(user_id)s, COALESCE(MAX(seq), 0) + 1, %(kind)s, %(payload)s, %(created_at)s "
                "FROM run_events WHERE run_id = %(run_id)s "
                "RETURNING run_id, seq, kind, payload, created_at",
                {
                    "run_id": run_id,
                    "user_id": LOCAL_USER_ID,
                    "kind": kind,
                    "payload": Jsonb(payload),
                    "created_at": created_at,
                },
            ).fetchone()
        return _run_event(row)

    def events_after(self, run_id: UUID, after_seq: int = 0) -> list[RunEvent]:
        with self._transaction() as conn:
            rows = conn.execute(
                "SELECT run_id, seq, kind, payload, created_at FROM run_events "
                "WHERE run_id = %s AND user_id = %s AND seq > %s ORDER BY seq",
                (run_id, LOCAL_USER_ID, after_seq),
            ).fetchall()
        return [_run_event(row) for row in rows]

    def update_run(
        self,
        run_id: UUID,
        *,
        state: str,
        outcome: str | None = None,
        result: Mapping[str, Any] | None = None,
        snapshot: Mapping[str, Any] | None = None,
        error_code: str | None = None,
        metrics: Mapping[str, Any] | None = None,
        finished_at: datetime | None = None,
        model: str | None = None,
        template_version: str | None = None,
        clarification: Mapping[str, Any] | None = None,
        evidence: Mapping[str, list[str]] | None = None,
    ) -> Run:
        state = _require_run_state(state)
        outcome = _require_outcome(outcome)
        sets = [
            "state = %(state)s",
            "started_at = CASE WHEN %(state)s = 'running' THEN COALESCE(started_at, %(now)s) ELSE started_at END",
        ]
        params: dict[str, Any] = {"state": state, "now": utc_now(), "run_id": run_id}
        if outcome is not None:
            sets.append("outcome = %(outcome)s")
            params["outcome"] = outcome
        if result is not None:
            sets.append("result = %(result)s")
            params["result"] = Jsonb(_require_json_object(result, "result"))
        if snapshot is not None:
            sets.append("snapshot = %(snapshot)s")
            params["snapshot"] = Jsonb(_require_json_object(snapshot, "snapshot"))
        if error_code is not None:
            sets.append("error_code = %(error_code)s")
            params["error_code"] = _require_text(error_code, "error_code")
        if metrics is not None:
            sets.append("metrics = %(metrics)s")
            params["metrics"] = Jsonb(_require_json_object(metrics, "metrics"))
        if finished_at is not None:
            sets.append("finished_at = %(finished_at)s")
            params["finished_at"] = _require_instant(finished_at, "finished_at")
        if model is not None:
            sets.append("model = %(model)s")
            params["model"] = _require_text(model, "model")
        if template_version is not None:
            sets.append("template_version = %(template_version)s")
            params["template_version"] = _require_text(template_version, "template_version")
        if clarification is not None:
            sets.append("clarification = %(clarification)s")
            params["clarification"] = Jsonb(_require_json_object(clarification, "clarification"))
        with self._transaction() as conn:
            row = conn.execute(
                f"UPDATE runs SET {', '.join(sets)} WHERE id = %(run_id)s AND user_id = %(user_id)s RETURNING *",
                {**params, "user_id": LOCAL_USER_ID},
            ).fetchone()
            if row is None:
                raise StorageValidationError(f"запуск {run_id} не найден")
            if evidence is not None:
                conn.execute("DELETE FROM evidence WHERE run_id = %s AND user_id = %s", (run_id, LOCAL_USER_ID))
                for fact_key, activity_ids in evidence.items():
                    for activity_id in activity_ids:
                        try:
                            local_id = UUID(activity_id)
                        except ValueError:
                            # Строковые идентификаторы демо-занятий хранятся в runs.result.
                            continue
                        conn.execute(
                            "INSERT INTO evidence (run_id, user_id, activity_id, fact_key) "
                            "SELECT %s, %s, a.id, %s FROM activities a "
                            "WHERE a.id = %s AND a.user_id = %s ON CONFLICT DO NOTHING",
                            (run_id, LOCAL_USER_ID, _require_text(fact_key, "fact_key"), local_id, LOCAL_USER_ID),
                        )
        return _run(row)

    def set_feedback(self, run_id: UUID, *, helpful: bool, reason: str | None = None) -> RunFeedback:
        helpful, reason = _require_feedback(helpful, reason)
        updated_at = utc_now()
        with self._transaction() as conn:
            row = conn.execute(
                "INSERT INTO feedback (run_id, user_id, helpful, reason, updated_at) "
                "SELECT r.id, r.user_id, %(helpful)s, %(reason)s, %(updated_at)s "
                "FROM runs r WHERE r.id = %(run_id)s AND r.user_id = %(user_id)s "
                "ON CONFLICT (run_id) DO UPDATE SET "
                "helpful = EXCLUDED.helpful, reason = EXCLUDED.reason, updated_at = EXCLUDED.updated_at "
                "RETURNING run_id, helpful, reason, updated_at",
                {
                    "run_id": run_id,
                    "user_id": LOCAL_USER_ID,
                    "helpful": helpful,
                    "reason": reason,
                    "updated_at": updated_at,
                },
            ).fetchone()
        if row is None:
            raise StorageValidationError(f"запуск {run_id} не найден")
        return _run_feedback(row)

    def get_feedback(self, run_id: UUID) -> RunFeedback | None:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT run_id, helpful, reason, updated_at FROM feedback "
                "WHERE run_id = %s AND user_id = %s",
                (run_id, LOCAL_USER_ID),
            ).fetchone()
        return None if row is None else _run_feedback(row)

    def interrupt_stale_runs(self) -> int:
        """Переводит зависшие `queued`/`running` в `interrupted` с кодом `process_restarted`; возвращает число."""
        with self._transaction() as conn:
            cursor = conn.execute(
                "UPDATE runs SET state = 'interrupted', error_code = %s, finished_at = %s "
                "WHERE state IN ('queued', 'running') AND user_id = %s",
                (ERROR_PROCESS_RESTARTED, utc_now(), LOCAL_USER_ID),
            )
        return cursor.rowcount


class InMemoryRunStore:
    """Запуски объяснений в памяти процесса — для демо без `RUNPILOT_DB_URL`; потокобезопасно."""

    def __init__(self) -> None:
        self._runs: dict[UUID, Run] = {}
        self._events: dict[UUID, list[RunEvent]] = {}
        self._feedback: dict[UUID, RunFeedback] = {}
        self._lock = threading.Lock()

    def create_run(
        self,
        *,
        source_key: str,
        source_id: UUID | None = None,
        sport: str | None = None,
        week_start: date | None = None,
        timezone: str = DEFAULT_TIMEZONE,
        state: str = "queued",
        outcome: str | None = None,
        question: str | None = None,
        snapshot: Mapping[str, Any] | None = None,
        result: Mapping[str, Any] | None = None,
        model: str | None = None,
        template_version: str | None = None,
        error_code: str | None = None,
        clarification: Mapping[str, Any] | None = None,
        metrics: Mapping[str, Any] | None = None,
    ) -> Run:
        run = Run(
            id=uuid4(),
            source_id=source_id,
            source_key=_require_text(source_key, "source_key"),
            sport=_optional_text(sport, "sport"),
            week_start=_require_week_start(week_start),
            timezone=_require_timezone(timezone),
            state=_require_run_state(state),
            outcome=_require_outcome(outcome),
            question=_optional_text(question, "question"),
            snapshot=_optional_json_object(snapshot, "snapshot"),
            result=_optional_json_object(result, "result"),
            model=_optional_text(model, "model"),
            template_version=_optional_text(template_version, "template_version"),
            error_code=_optional_text(error_code, "error_code"),
            clarification=_optional_json_object(clarification, "clarification"),
            metrics=_require_json_object({} if metrics is None else metrics, "metrics"),
            created_at=utc_now(),
            started_at=None,
            finished_at=None,
        )
        with self._lock:
            self._runs[run.id] = run
            self._events[run.id] = []
        return run

    def get_run(self, run_id: UUID) -> Run | None:
        with self._lock:
            return self._runs.get(run_id)

    def append_event(self, run_id: UUID, kind: str, payload: Mapping[str, Any]) -> RunEvent:
        kind = _require_event_kind(kind)
        payload = _require_json_object(payload, "payload")
        with self._lock:
            events = self._events.get(run_id)
            if events is None:
                raise StorageValidationError(f"запуск {run_id} не найден")
            event = RunEvent(
                run_id=run_id,
                seq=len(events) + 1,
                kind=kind,
                payload=payload,
                created_at=utc_now(),
            )
            events.append(event)
            return event

    def events_after(self, run_id: UUID, after_seq: int = 0) -> list[RunEvent]:
        with self._lock:
            events = self._events.get(run_id)
            if events is None:
                return []
            return [event for event in events if event.seq > after_seq]

    def update_run(
        self,
        run_id: UUID,
        *,
        state: str,
        outcome: str | None = None,
        result: Mapping[str, Any] | None = None,
        snapshot: Mapping[str, Any] | None = None,
        error_code: str | None = None,
        metrics: Mapping[str, Any] | None = None,
        finished_at: datetime | None = None,
        model: str | None = None,
        template_version: str | None = None,
        clarification: Mapping[str, Any] | None = None,
        evidence: Mapping[str, list[str]] | None = None,
    ) -> Run:
        state = _require_run_state(state)
        outcome = _require_outcome(outcome)
        updates: dict[str, Any] = {"state": state}
        if outcome is not None:
            updates["outcome"] = outcome
        if result is not None:
            updates["result"] = _require_json_object(result, "result")
        if snapshot is not None:
            updates["snapshot"] = _require_json_object(snapshot, "snapshot")
        if error_code is not None:
            updates["error_code"] = _require_text(error_code, "error_code")
        if metrics is not None:
            updates["metrics"] = _require_json_object(metrics, "metrics")
        if finished_at is not None:
            updates["finished_at"] = _require_instant(finished_at, "finished_at")
        if model is not None:
            updates["model"] = _require_text(model, "model")
        if template_version is not None:
            updates["template_version"] = _require_text(template_version, "template_version")
        if clarification is not None:
            updates["clarification"] = _require_json_object(clarification, "clarification")
        with self._lock:
            current = self._runs.get(run_id)
            if current is None:
                raise StorageValidationError(f"запуск {run_id} не найден")
            if state == "running" and current.started_at is None:
                updates["started_at"] = utc_now()
            updated = replace(current, **updates)
            self._runs[run_id] = updated
            return updated

    def set_feedback(self, run_id: UUID, *, helpful: bool, reason: str | None = None) -> RunFeedback:
        helpful, reason = _require_feedback(helpful, reason)
        feedback = RunFeedback(run_id=run_id, helpful=helpful, reason=reason, updated_at=utc_now())
        with self._lock:
            if run_id not in self._runs:
                raise StorageValidationError(f"запуск {run_id} не найден")
            self._feedback[run_id] = feedback
            return feedback

    def get_feedback(self, run_id: UUID) -> RunFeedback | None:
        with self._lock:
            return self._feedback.get(run_id)

    def interrupt_stale_runs(self) -> int:
        now = utc_now()
        count = 0
        with self._lock:
            for run_id, run in self._runs.items():
                if run.state not in ACTIVE_RUN_STATES:
                    continue
                self._runs[run_id] = replace(
                    run,
                    state="interrupted",
                    error_code=ERROR_PROCESS_RESTARTED,
                    finished_at=now,
                )
                count += 1
        return count
