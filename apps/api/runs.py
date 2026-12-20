"""Ресурс запуска объяснения и поток событий SSE (RP-21, GitHub issue #24).

`run_resource` проецирует запись `Run` и оценку `RunFeedback` в ответы `/api/v1/runs*`,
а `iter_run_events` отдаёт журнал `run_events` как `text/event-stream` с восстановлением
по `seq`: без скрытых рассуждений модели, токенов и названий занятий.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from starlette.concurrency import run_in_threadpool

from apps.api.sources import format_utc
from packages.storage.models import ACTIVE_RUN_STATES, Run, RunEvent, RunFeedback
from packages.storage.run_store import RunStore


def feedback_resource(feedback: RunFeedback | None) -> dict[str, Any] | None:
    """Оценка ответа в теле запуска; `None`, пока ответ не оценён."""
    if feedback is None:
        return None
    return {
        "run_id": str(feedback.run_id),
        "helpful": feedback.helpful,
        "reason": feedback.reason,
        "updated_at": format_utc(feedback.updated_at),
    }


def run_resource(run: Run, feedback: RunFeedback | None = None) -> dict[str, Any]:
    """Плоский ресурс запуска: итог из `result` проецируется в верхний уровень ответа."""
    result = run.result or {}
    return {
        "id": str(run.id),
        "source": run.source_key,
        "sport": run.sport,
        "week": run.week_start.isoformat() if run.week_start is not None else None,
        "state": run.state,
        "outcome": run.outcome,
        "question": run.question,
        "answer_source": result.get("answer_source"),
        "template": result.get("template"),
        "template_version": result.get("template_version"),
        "model_version": result.get("model_version"),
        "text": result.get("text"),
        "facts": result.get("facts") or {},
        "evidence": result.get("evidence") or {},
        "error": result.get("error"),
        "clarification": result.get("clarification"),
        "access": result.get("access"),
        "checks": result.get("checks"),
        "metrics": run.metrics or {},
        "feedback": feedback_resource(feedback),
        "created_at": format_utc(run.created_at),
        "started_at": None if run.started_at is None else format_utc(run.started_at),
        "finished_at": None if run.finished_at is None else format_utc(run.finished_at),
    }


def sse_block(event: RunEvent) -> str:
    """Один кадр `text/event-stream`: `id`, `event` и `data` с JSON-полезной нагрузкой."""
    data = json.dumps(event.payload, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event.seq}\nevent: {event.kind}\ndata: {data}\n\n"


async def iter_run_events(
    store: RunStore, run_id: UUID, after_seq: int, poll_interval: float
) -> AsyncIterator[str]:
    """События запуска с восстановлением по `after_seq`, без блокировки цикла uvicorn.

    Журнал читается короткими опросами; поток завершается после `done`, при удалении
    запуска или когда запуск уже завершён и досланных событий нет.
    """
    sent = after_seq
    while True:
        events = await run_in_threadpool(store.events_after, run_id, sent)
        for event in events:
            sent = event.seq
            yield sse_block(event)
        if events and events[-1].kind == "done":
            return
        run = await run_in_threadpool(store.get_run, run_id)
        if run is None:
            return
        if run.state not in ACTIVE_RUN_STATES:
            # Завершённый запуск: досылаем хвост (done мог записаться сразу после состояния).
            await asyncio.sleep(poll_interval)
            for event in await run_in_threadpool(store.events_after, run_id, sent):
                sent = event.seq
                yield sse_block(event)
            return
        await asyncio.sleep(poll_interval)
