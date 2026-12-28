"""Фоновый оркестратор объяснения недели (RP-20, GitHub issue #23).

`RunOrchestrator` связывает снимок `compare_weeks`, хранилище `RunStore`, детерминированного
Critic и адаптер модели `packages.llm`: при полном покрытии выбирает факты моделью или
шаблоном, при пропусках перечисляет даты без модели, при смешении источников отклоняет
сравнение, а при уточнении параметров завершает запуск `needs_input` без чтений и модели.
"""

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from packages.ai_trace import Trace
from packages.activities.weeks import InvalidInputError, compare_weeks
from packages.llm.narrator import (
    DisabledNarrator,
    InvalidModelResponse,
    ModelPlan,
    ModelTimeout,
    NarratorModel,
    ProviderError,
    build_payload,
    validate_payload,
)
from packages.storage.models import Run
from packages.storage.run_store import RunStore

from .critic import check_plan
from .facts import TEMPLATE_VERSION, Catalogue, build_catalog
from .templates import RenderedAnswer, render_template

logger = logging.getLogger("runpilot.agents")

DEFAULT_BUDGET_S = 20.0
MAX_MODEL_REQUESTS = 2
MAX_DATA_READS = 4
MAX_OUTPUT_TOKENS = 500

ERROR_MIXED_SOURCES = "mixed_sources"
ERROR_SOURCE_UNAVAILABLE = "source_unavailable"
ERROR_INTERNAL = "internal_error"
ERROR_INVALID_WEEK = "invalid_week"
ERROR_INVALID_SPORT = "invalid_sport"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SourceUnavailable(Exception):
    """Источник запрошен, но сохранённого снимка нет; демо-данные не подставляются."""

    def __init__(self, source: str, *, last_success_at: str | None = None) -> None:
        super().__init__(f"Источник {source} недоступен без сохранённого снимка")
        self.source = source
        self.last_success_at = last_success_at


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Вход `compare_weeks` по источнику: профиль, покрытие и занятия окна двух недель."""

    profile: Mapping[str, object]
    source: str
    coverage: list[dict]
    activities: list[dict]
    as_of: str


WeeksProvider = Callable[[str, str, str], Snapshot]


def _parse_week_start(week: object) -> date | None:
    if not isinstance(week, str) or not week.strip():
        return None
    try:
        return date.fromisoformat(week)
    except ValueError:
        return None


def _week_window_utc(week: str, timezone_name: str) -> tuple[datetime, datetime] | None:
    """Полуинтервал двух недель в UTC по зоне профиля; `None`, если неделя не понедельник."""
    try:
        monday = date.fromisoformat(week)
        if monday.isoformat() != week or monday.weekday() != 0:
            raise ValueError
    except ValueError:
        return None
    tz = ZoneInfo(timezone_name)
    midnight = datetime.min.time()
    start = datetime.combine(monday - timedelta(days=7), midnight, tzinfo=tz).astimezone(timezone.utc)
    end = datetime.combine(monday + timedelta(days=7), midnight, tzinfo=tz).astimezone(timezone.utc)
    return start, end


def default_weeks_provider(
    repository: object | None = None, *, now: Callable[[], datetime] | None = None
) -> WeeksProvider:
    """Провайдер снимка по умолчанию: демо-фикстуры или сохранённый снимок PostgreSQL.

    Реальный источник без снимка вызывает `SourceUnavailable` — демо-данные не подменяются.
    """

    def provider(source: str, sport: str, week: str) -> Snapshot:
        as_of = (now or _utc_now)().isoformat()
        if source == "demo":
            from apps.api.sources import DEMO_PROFILE, DEMO_SOURCE, DemoSource

            data = DemoSource.from_contract().week(sport, week)
            return Snapshot(
                profile=dict(DEMO_PROFILE),
                source=DEMO_SOURCE,
                coverage=list(data.coverage),
                activities=list(data.activities),
                as_of=as_of,
            )
        if repository is None:
            raise SourceUnavailable(source)
        from apps.api.sources import format_utc, weeks_snapshot
        from packages.storage.config import profile_timezone
        from packages.storage.models import LOCAL_USER_ID
        from packages.storage.repository import Repository

        repo: Repository = repository
        stored = repo.get_source_by_provider(source)
        if stored is None or not repo.has_activities(stored.id):
            last = None if stored is None or stored.last_success_at is None else format_utc(stored.last_success_at)
            raise SourceUnavailable(source, last_success_at=last)
        window = _week_window_utc(week, profile_timezone())
        coverage, activities = (
            weeks_snapshot(repo, stored, provider=source, starts_at=window[0], ends_at=window[1])
            if window is not None
            else ([], [])
        )
        return Snapshot(
            profile={"user_id": str(LOCAL_USER_ID), "timezone": profile_timezone()},
            source=source,
            coverage=coverage,
            activities=activities,
            as_of=as_of,
        )

    return provider


@dataclass(slots=True)
class _ActiveRun:
    cancel: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None


class RunOrchestrator:
    """Запускает объяснение в фоновом потоке и пишет события в журнал `RunStore`.

    `submit` создаёт запись `queued` и запускает поток; `recover` отмечает зависшие запуски,
    оставшиеся после перезапуска, как `interrupted`.
    """

    def __init__(
        self,
        store: RunStore,
        *,
        narrator: NarratorModel | None = None,
        weeks_provider: WeeksProvider | None = None,
        profile_id: str = "demo-user",
        budget_s: float = DEFAULT_BUDGET_S,
        max_model_requests: int = MAX_MODEL_REQUESTS,
        max_data_reads: int = MAX_DATA_READS,
        max_output_tokens: int = MAX_OUTPUT_TOKENS,
    ) -> None:
        self._store = store
        self._narrator = narrator if narrator is not None else DisabledNarrator()
        self._weeks = weeks_provider if weeks_provider is not None else default_weeks_provider()
        self._profile_id = profile_id
        self._budget_s = budget_s
        self._max_model_requests = max_model_requests
        self._max_data_reads = max_data_reads
        self._max_output_tokens = max_output_tokens
        self._lock = threading.Lock()
        self._active: dict[UUID, _ActiveRun] = {}

    @property
    def model_enabled(self) -> bool:
        return not isinstance(self._narrator, DisabledNarrator)

    def recover(self) -> int:
        """Отмечает зависшие `queued`/`running` как `interrupted`; возвращает их число."""
        return self._store.interrupt_stale_runs()

    def submit(
        self,
        source: str,
        sport: str | None = None,
        week: str | None = None,
        question: str | None = None,
        *,
        source_id: UUID | None = None,
    ) -> Run:
        """Создаёт запуск `queued` и начинает фоновое выполнение; возвращает запись запуска.

        `source_id` — внутренний идентификатор источника PostgreSQL, чтобы `ON DELETE CASCADE`
        стирал запуски реального источника вместе с ним; для демо остаётся `None`.
        """
        run = self._store.create_run(
            source_key=source,
            source_id=source_id,
            sport=sport or None,
            week_start=_parse_week_start(week),
            state="queued",
            question=question,
        )
        active = _ActiveRun()
        thread = threading.Thread(
            target=self._run,
            args=(run.id, source, sport, week),
            name=f"runpilot-run-{run.id}",
            daemon=True,
        )
        active.thread = thread
        with self._lock:
            self._active[run.id] = active
        thread.start()
        return run

    def wait(self, run_id: UUID, timeout: float | None = None) -> bool:
        """Ждёт завершения потока запуска в текущем процессе; `False`, если он ещё работает."""
        with self._lock:
            active = self._active.get(run_id)
        if active is None or active.thread is None:
            return True
        active.thread.join(timeout=timeout)
        return not active.thread.is_alive()

    def shutdown(self, timeout: float = 5.0) -> None:
        """Просит активные запуски остановиться и ждёт их потоки."""
        with self._lock:
            active = list(self._active.values())
        for item in active:
            item.cancel.set()
        for item in active:
            if item.thread is not None:
                item.thread.join(timeout=timeout)

    def _run(self, run_id: UUID, source: str, sport: str | None, week: str | None) -> None:
        try:
            self._execute(run_id, source, sport, week)
        except Exception as exc:  # pragma: no cover - защита потока от неожиданных ошибок
            logger.error("Запуск %s прерван неожиданной ошибкой (%s)", run_id, type(exc).__name__)
            self._fail_safely(run_id, ERROR_INTERNAL)
        finally:
            with self._lock:
                self._active.pop(run_id, None)

    def _execute(self, run_id: UUID, source: str, sport: str | None, week: str | None) -> None:
        start = time.monotonic()
        trace = Trace()
        self._store.update_run(run_id, state="running")
        self._store.append_event(run_id, "started", {"source": source, "sport": sport, "week": week})

        missing = [name for name, value in (("sport", sport), ("week", week)) if not value]
        if missing:
            self._finish(
                run_id,
                start,
                trace=trace,
                state="needs_input",
                outcome="clarification",
                result=self._result(
                    clarification={"missing": missing},
                    facts={},
                    evidence={},
                    reads=[],
                    object_sources={},
                    critic_rejections=0,
                ),
                model_requests=0,
                data_reads=0,
                max_output_tokens=0,
                cost=0.0,
            )
            return

        with trace.stage("snapshot"):
            snapshot = self._read_snapshot(run_id, source, sport, week)
        if snapshot is None:
            trace.stages[-1]["status"] = "failed"
            self._finish(
                run_id,
                start,
                trace=trace,
                state="failed",
                outcome="unavailable",
                error_code=ERROR_SOURCE_UNAVAILABLE,
                result=self._result(
                    error={"code": ERROR_SOURCE_UNAVAILABLE, "details": {"source": source, "retryable": True}},
                    facts={},
                    evidence={},
                    reads=[
                        {"kind": "source", "object": source, "source": source, "owner": self._profile_id, "status": "denied"}
                    ],
                    object_sources={},
                    critic_rejections=0,
                ),
                model_requests=0,
                data_reads=1,
                max_output_tokens=0,
                cost=0.0,
            )
            return

        self._store.update_run(
            run_id,
            state="running",
            snapshot={
                "profile": dict(snapshot.profile),
                "source": source,
                "sport": sport,
                "week": week,
                "as_of": snapshot.as_of,
                "coverage": list(snapshot.coverage),
                "activities": list(snapshot.activities),
            },
        )
        owner = str(snapshot.profile.get("user_id") or self._profile_id)
        reads = [
            {"kind": "source", "object": source, "source": source, "owner": owner, "status": "ok"},
            {"kind": "week", "object": week, "source": source, "owner": owner, "status": "ok"},
        ]
        self._store.append_event(run_id, "step", {"step": "snapshot", "state": "ok"})

        mixed = sorted({activity.get("source") for activity in snapshot.activities if activity.get("source") != source})
        if mixed:
            self._store.append_event(run_id, "warning", {"code": ERROR_MIXED_SOURCES, "sources": mixed})
            self._finish(
                run_id,
                start,
                trace=trace,
                state="failed",
                outcome="rejected",
                error_code=ERROR_MIXED_SOURCES,
                result=self._result(
                    error={"code": ERROR_MIXED_SOURCES, "details": {"sources": mixed}},
                    facts={},
                    evidence={},
                    reads=reads,
                    object_sources={},
                    critic_rejections=0,
                ),
                model_requests=0,
                data_reads=len(reads),
                max_output_tokens=0,
                cost=0.0,
            )
            return

        try:
            with trace.stage("facts"):
                body = compare_weeks(
                    source=source,
                    sport=sport,
                    week=week,
                    profile=snapshot.profile,
                    as_of=snapshot.as_of,
                    coverage=snapshot.coverage,
                    activities=snapshot.activities,
                )
                catalog = build_catalog(body)
        except InvalidInputError as exc:
            code = ERROR_INVALID_WEEK if exc.field == "week" else ERROR_INVALID_SPORT
            self._finish(
                run_id,
                start,
                trace=trace,
                state="failed",
                outcome="rejected",
                error_code=code,
                result=self._result(
                    error={"code": code, "details": {"field": exc.field}},
                    facts={},
                    evidence={},
                    reads=reads,
                    object_sources={},
                    critic_rejections=0,
                ),
                model_requests=0,
                data_reads=len(reads),
                max_output_tokens=0,
                cost=0.0,
            )
            return

        self._store.append_event(run_id, "step", {"step": "facts", "dynamics_available": catalog.dynamics_available})

        if not catalog.dynamics_available:
            trace.validation = "no_evidence"
            self._finish(
                run_id,
                start,
                trace=trace,
                state="partial",
                outcome="gaps",
                result=self._result(
                    facts=dict(catalog.facts),
                    evidence={},
                    reads=reads,
                    object_sources=dict(catalog.activity_sources),
                    critic_rejections=0,
                ),
                model_requests=0,
                data_reads=len(reads),
                max_output_tokens=0,
                cost=0.0,
            )
            return

        self._publish_answer(run_id, start, source, sport, week, catalog, reads, trace)

    def _read_snapshot(self, run_id: UUID, source: str, sport: str, week: str) -> Snapshot | None:
        try:
            return self._weeks(source, sport, week)
        except SourceUnavailable as exc:
            logger.warning("Запуск %s: источник %s недоступен", run_id, exc.source)
            return None
        except Exception as exc:
            logger.error("Запуск %s: сбой чтения снимка (%s)", run_id, type(exc).__name__)
            raise

    def _publish_answer(
        self,
        run_id: UUID,
        start: float,
        source: str,
        sport: str,
        week: str,
        catalog: Catalogue,
        reads: list[dict],
        trace: Trace,
    ) -> None:
        model_requests = 0
        critic_rejections = 0
        max_output_tokens = 0
        cost = 0.0
        answer = None
        answer_source = None
        model_version = None
        payload_forbidden: list[str] = []

        fallback_reason = "model_disabled"
        if self.model_enabled:
            payload = build_payload(catalog.facts)
            payload_forbidden = validate_payload(payload)
            self._store.append_event(run_id, "step", {"step": "model"})
            while model_requests < self._max_model_requests:
                remaining = self._budget_s - (time.monotonic() - start)
                if remaining <= 0:
                    fallback_reason = "budget_timeout"
                    self._store.append_event(run_id, "warning", {"code": "budget_timeout"})
                    break
                call_start = time.perf_counter()
                try:
                    with trace.stage("generate"):
                        plan = self._narrator.complete(payload, max_tokens=self._max_output_tokens, timeout_s=remaining)
                except (ProviderError, ModelTimeout, InvalidModelResponse) as exc:
                    fallback_reason = ("model_timeout" if isinstance(exc, ModelTimeout) else
                                       "generation_failed" if isinstance(exc, ProviderError) else "invalid_response")
                    trace.model("generate", getattr(self._narrator, "model_name", None),
                                call_start, status="failed", input_tokens=getattr(exc, "input_tokens", None),
                                output_tokens=getattr(exc, "reported_output_tokens", None))
                    model_requests += 1
                    if isinstance(exc, InvalidModelResponse) and exc.output_tokens:
                        max_output_tokens = max(max_output_tokens, exc.output_tokens)
                    self._store.append_event(run_id, "warning", {"code": "model_failed", "request": model_requests})
                    continue
                model_requests += 1
                trace.model("generate", plan.model_version, call_start,
                            input_tokens=plan.input_tokens, output_tokens=plan.reported_output_tokens)
                max_output_tokens = max(max_output_tokens, plan.output_tokens)
                cost += plan.cost
                plan_dict = {"template": plan.template, "fact_keys": plan.fact_keys, "evidence": plan.evidence}
                with trace.stage("validate"):
                    codes = check_plan(plan_dict, catalog, expected_source=source)
                if not codes:
                    trace.validation = "accepted"
                    answer = self._answer_from_plan(catalog, plan, sport=sport, week=week)
                    answer_source = "model"
                    model_version = plan.model_version
                    self._store.append_event(run_id, "step", {"step": "critic", "state": "accepted"})
                    break
                trace.validation = "rejected"
                fallback_reason = "validation_failed"
                critic_rejections += 1
                self._store.append_event(run_id, "warning", {"code": "critic_rejected", "codes": codes})

        if answer is None:
            trace.fallback_reason = fallback_reason
            if trace.validation == "not_run":
                trace.validation = "source_template"
            self._store.append_event(run_id, "step", {"step": "template"})
            with trace.stage("template"):
                answer = render_template(catalog, sport=sport, week=week)
            answer_source = "template"

        self._finish(
            run_id,
            start,
            trace=trace,
            state="completed",
            outcome="answer",
            result=self._result(
                answer_source=answer_source,
                template=answer.template,
                template_version=TEMPLATE_VERSION,
                model_version=model_version,
                text=answer.text,
                facts=dict(answer.facts),
                evidence=dict(answer.evidence),
                reads=reads,
                object_sources=dict(catalog.activity_sources),
                critic_rejections=critic_rejections,
                model_payload_forbidden=payload_forbidden,
            ),
            model_requests=model_requests,
            data_reads=len(reads),
            max_output_tokens=max_output_tokens,
            cost=cost,
        )

    @staticmethod
    def _answer_from_plan(catalog: Catalogue, plan: ModelPlan, *, sport: str, week: str) -> RenderedAnswer:
        rendered = render_template(catalog, sport=sport, week=week)
        facts = {key: catalog.facts[key] for key in plan.fact_keys if key in catalog.facts}
        evidence = {key: list(catalog.evidence[key]) for key in plan.fact_keys if key in catalog.evidence}
        # Вклад дня со ссылками относится ко всем ответам модели: сервер добавляет
        # проверенные дневные вклады и подтверждения итогов, как в шаблонной сводке.
        facts.update(rendered.facts)
        evidence.update(rendered.evidence)
        return RenderedAnswer(
            template=plan.template,
            version=TEMPLATE_VERSION,
            text=rendered.text,
            facts=facts,
            evidence=evidence,
            sport=sport,
            week=week,
            language="ru",
        )

    def _result(
        self,
        *,
        facts: Mapping[str, object],
        evidence: Mapping[str, list[str]],
        reads: list[dict],
        object_sources: Mapping[str, str],
        critic_rejections: int,
        answer_source: str | None = None,
        template: str | None = None,
        template_version: str | None = None,
        model_version: str | None = None,
        text: str | None = None,
        error: Mapping[str, object] | None = None,
        clarification: Mapping[str, object] | None = None,
        model_payload_forbidden: list[str] | None = None,
    ) -> dict[str, object]:
        return {
            "answer_source": answer_source,
            "template": template,
            "template_version": template_version,
            "model_version": model_version,
            "text": text,
            "facts": dict(facts),
            "evidence": {key: list(ids) for key, ids in evidence.items()},
            "error": dict(error) if error is not None else None,
            "clarification": dict(clarification) if clarification is not None else None,
            "access": {
                "reads": list(reads),
                "object_sources": dict(object_sources),
                "model_payload_forbidden": list(model_payload_forbidden or []),
            },
            "checks": {"critic_rejections": critic_rejections},
        }

    def _finish(
        self,
        run_id: UUID,
        start: float,
        *,
        state: str,
        trace: Trace,
        outcome: str,
        result: Mapping[str, object],
        model_requests: int,
        data_reads: int,
        max_output_tokens: int,
        cost: float,
        error_code: str | None = None,
    ) -> None:
        metrics = {
            "diagnostics": trace.to_dict(),
            "duration_s": round(time.monotonic() - start, 3),
            "model_requests": model_requests,
            "data_reads": data_reads,
            "max_output_tokens": max_output_tokens,
            "cost": round(cost, 6),
        }
        model_version = result.get("model_version")
        template_version = result.get("template_version")
        clarification = result.get("clarification")
        evidence = result.get("evidence")
        self._store.update_run(
            run_id,
            state=state,
            outcome=outcome,
            result=dict(result),
            error_code=error_code,
            metrics=metrics,
            finished_at=_utc_now(),
            model=model_version if isinstance(model_version, str) else None,
            template_version=template_version if isinstance(template_version, str) else None,
            clarification=clarification if isinstance(clarification, Mapping) else None,
            evidence=evidence if isinstance(evidence, Mapping) else None,
        )
        self._store.append_event(run_id, "result", self._result_event(state, outcome, result))
        self._store.append_event(run_id, "done", {})

    @staticmethod
    def _result_event(state: str, outcome: str, result: Mapping[str, object]) -> dict[str, object]:
        return {
            "state": state,
            "outcome": outcome,
            "answer_source": result.get("answer_source"),
            "template": result.get("template"),
            "text": result.get("text"),
            "facts": result.get("facts"),
            "evidence": result.get("evidence"),
        }

    def _fail_safely(self, run_id: UUID, error_code: str) -> None:
        try:
            self._store.update_run(
                run_id,
                state="failed",
                outcome="rejected",
                error_code=error_code,
                metrics={"duration_s": 0.0, "model_requests": 0, "data_reads": 0, "max_output_tokens": 0, "cost": 0.0},
                finished_at=_utc_now(),
            )
        except Exception:
            logger.warning("Не удалось записать итог запуска %s", run_id)
