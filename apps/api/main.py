"""FastAPI-приложение RunPilot: демо M1, управление источником и снимок реального источника M2."""

import json
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from apps.api.errors import (
    ApiError,
    activity_not_found,
    api_error_handler,
    confirmation_required,
    connector_unavailable,
    invalid_input,
    missing_parameter,
    source_disconnected,
    source_not_found,
    source_unavailable,
    storage_unavailable,
    sync_not_found,
)
from apps.api.sources import (
    DEMO_PROFILE,
    DEMO_SOURCE,
    SUPPORTED_PROVIDERS,
    WeekData,
    demo,
    format_utc,
    metric_number,
    source_problem,
    source_resource,
    sync_resource,
    weeks_snapshot,
)
from packages.activities.demo import summary
from packages.activities.weeks import InvalidInputError, compare_weeks
from packages.storage.config import db_url, profile_timezone
from packages.storage.connection import connect
from packages.storage.errors import SourceNotActive, StorageError
from packages.storage.migrate import apply_migrations
from packages.storage.models import LOCAL_USER_ID, Source
from packages.storage.repository import Repository
from packages.sync.errors import ConnectorNotConfigured
from packages.sync.service import SyncService

logger = logging.getLogger("runpilot.api")

WEB_DIR = Path(__file__).resolve().parents[1] / "web"
BUILD_DIR = WEB_DIR / "build"
WEEKS_PATH = "/api/v1/weeks"


class ClientFiles(StaticFiles):
    """Файлы клиента: браузер каждый раз сверяет ETag и получает 304, если файл не изменился."""

    def file_response(
        self, full_path: Path, stat_result: os.stat_result, scope: dict, status_code: int = 200
    ) -> Response:
        # Без Cache-Control браузер кэширует эвристически и после обновления выполняет старые модули.
        response = super().file_response(full_path, stat_result, scope, status_code)
        response.headers["cache-control"] = "no-cache"
        return response


# Сборка SvelteKit может отсутствовать до первого `npm run build`: тогда
# статические маршруты отвечают 404, а API и демо продолжают работать.
client_files = ClientFiles(directory=BUILD_DIR, check_dir=False)


def client_page(path: Path, request: Request) -> Response:
    """Страница целиком — как файлы крепления: ETag, no-cache и 304 по условному запросу."""
    return client_files.file_response(path, path.stat(), request.scope)


def spa_index(request: Request) -> Response:
    """Собранная страница SvelteKit; 404, пока сборка не выполнена."""
    path = BUILD_DIR / "index.html"
    if not path.is_file():
        raise HTTPException(status_code=404)
    return client_page(path, request)


def build_file(relative: str) -> Path | None:
    """Файл собранной статики по относительному пути, не выходя за пределы build/."""
    candidate = (BUILD_DIR / relative).resolve()
    if not candidate.is_relative_to(BUILD_DIR.resolve()) or not candidate.is_file():
        return None
    return candidate


def utc_now() -> datetime:
    """Момент запроса в UTC; тесты заменяют через `app.dependency_overrides`."""
    return datetime.now(timezone.utc)


def get_repository(request: Request) -> Repository | None:
    return getattr(request.app.state, "repository", None)


def get_sync_service(request: Request) -> SyncService | None:
    return getattr(request.app.state, "sync_service", None)


def create_app(
    *, repository: Repository | None = None, sync_service: SyncService | None = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        repo = repository if repository is not None else Repository.from_env()
        service = sync_service if sync_service is not None else (SyncService(repo) if repo is not None else None)
        app.state.repository = repo
        app.state.sync_service = service
        if repo is not None and db_url():
            try:
                with connect(db_url(), autocommit=True) as conn:
                    applied = apply_migrations(conn)
                if applied:
                    logger.info("Применены миграции при старте: %s", ", ".join(applied))
                if service is not None:
                    service.recover()
            except StorageError as exc:
                logger.warning("Хранилище недоступно при старте (%s); демо продолжает работать", type(exc).__name__)
        yield
        if service is not None:
            service.shutdown()

    app = FastAPI(title="RunPilot", lifespan=lifespan)
    app.add_exception_handler(ApiError, api_error_handler)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # В weeks источник проверяется первым, даже когда неделя или вид спорта отсутствуют.
        if request.url.path == WEEKS_PATH:
            source = request.query_params.get("source")
            if source is not None and (problem := source_problem(source)):
                return await api_error_handler(request, problem)
            if source in SUPPORTED_PROVIDERS:
                try:
                    _require_snapshot(get_repository(request), source)
                except ApiError as problem:
                    return await api_error_handler(request, problem)
        return await missing_parameter(request, exc)

    @app.get("/", include_in_schema=False)
    def client(request: Request):
        return spa_index(request)

    @app.get("/legacy", include_in_schema=False)
    @app.get("/legacy/", include_in_schema=False)
    def legacy(request: Request):
        return client_page(WEB_DIR / "index.html", request)

    @app.get("/api/week")
    def week(sport: Literal["run", "bike"] = "run"):
        return summary(sport)

    @app.get(WEEKS_PATH)
    def weeks(
        source: str,
        sport: str,
        week: str,
        now: datetime = Depends(utc_now),
        repo: Repository | None = Depends(get_repository),
    ):
        # Порядок проблем в ответе — как в контракте: источник, затем неделя, затем вид спорта.
        if problem := source_problem(source):
            raise problem
        if source == DEMO_SOURCE:
            data = demo.week(sport, week)
            profile = DEMO_PROFILE
        else:
            stored = _require_snapshot(repo, source)
            window = _week_window_utc(week, profile_timezone())
            if window is None:
                data = WeekData([], [])
            else:
                try:
                    coverage, activities = weeks_snapshot(
                        repo, stored, provider=source, starts_at=window[0], ends_at=window[1]
                    )
                except StorageError as exc:
                    raise storage_unavailable() from exc
                data = WeekData(coverage, activities)
            profile = {"user_id": str(LOCAL_USER_ID), "timezone": profile_timezone()}
        try:
            return compare_weeks(
                source=source, sport=sport, week=week, profile=profile,
                as_of=now.isoformat(), coverage=data.coverage, activities=data.activities,
            )
        except InvalidInputError as exc:
            # Ошибки остальных полей (зона, метки времени) — сбой данных источника, а не запроса.
            if exc.field not in ("week", "sport"):
                raise
            raise invalid_input(exc) from exc

    @app.get("/api/v1/activities/{activity_id}")
    def activity(
        activity_id: str,
        now: datetime = Depends(utc_now),
        repo: Repository | None = Depends(get_repository),
    ):
        if not activity_id.startswith(f"{DEMO_SOURCE}:"):
            if repo is None:
                raise activity_not_found(activity_id)
            try:
                local_id = UUID(activity_id)
            except ValueError:
                raise activity_not_found(activity_id) from None
            try:
                stored_activity = repo.get_activity(local_id)
                source_row = repo.get_source(stored_activity.source_id) if stored_activity is not None else None
            except StorageError as exc:
                raise storage_unavailable() from exc
            if stored_activity is None or source_row is None or source_row.provider not in SUPPORTED_PROVIDERS:
                raise activity_not_found(activity_id)
            tz = ZoneInfo(profile_timezone())
            return {
                "id": str(stored_activity.id),
                "source": source_row.provider,
                "sport": stored_activity.sport,
                "started_at": stored_activity.started_at.astimezone(tz).isoformat(),
                "started_at_utc": format_utc(stored_activity.started_at),
                "distance_m": metric_number(stored_activity.distance_m),
                "duration_s": metric_number(stored_activity.duration_s),
                "url": f"/api/v1/activities/{stored_activity.id}",
            }
        card = demo.activity(activity_id, as_of=now.isoformat())
        if card is None:
            raise activity_not_found(activity_id)
        return card

    @app.get("/api/v1/sources")
    def list_sources(repo: Repository | None = Depends(get_repository)):
        if repo is None:
            raise storage_unavailable()
        try:
            items = []
            for stored in repo.list_sources():
                if stored.provider not in SUPPORTED_PROVIDERS:
                    continue
                items.append(source_resource(
                    stored,
                    provider=stored.provider,
                    last_sync=repo.latest_sync(stored.id),
                    coverage=repo.confirmed_coverage(stored.id),
                ))
        except StorageError as exc:
            raise storage_unavailable() from exc
        return {"schema_version": "1.0", "sources": items}

    @app.get("/api/v1/sources/{source_id}")
    def get_source(source_id: str, repo: Repository | None = Depends(get_repository)):
        stored = _require_stored_source(source_id, repo)
        try:
            return {"schema_version": "1.0", "source": _full_source(repo, stored)}
        except StorageError as exc:
            raise storage_unavailable() from exc

    @app.post("/api/v1/sources/{source_id}/sync", status_code=202)
    def start_sync(
        source_id: str,
        repo: Repository | None = Depends(get_repository),
        service: SyncService | None = Depends(get_sync_service),
    ):
        if source_id not in SUPPORTED_PROVIDERS:
            raise source_not_found(source_id)
        if repo is None or service is None:
            raise storage_unavailable()
        try:
            existing = repo.get_source_by_provider(source_id)
            if existing is not None and existing.state == "disconnected":
                raise source_disconnected(source_id)
            sync = service.start(source_id)
            return {"schema_version": "1.0", "sync": sync_resource(sync, source_id)}
        except ConnectorNotConfigured as exc:
            last_success = (
                None
                if existing is None or existing.last_success_at is None
                else format_utc(existing.last_success_at)
            )
            raise connector_unavailable(source_id, last_success) from exc
        except SourceNotActive as exc:
            raise source_disconnected(source_id) from exc
        except StorageError as exc:
            raise storage_unavailable() from exc

    @app.get("/api/v1/syncs/{sync_id}")
    def get_sync(sync_id: str, repo: Repository | None = Depends(get_repository)):
        if repo is None:
            raise storage_unavailable()
        try:
            local_id = UUID(sync_id)
        except ValueError:
            raise sync_not_found(sync_id) from None
        try:
            sync = repo.get_sync(local_id)
            source_row = repo.get_source(sync.source_id) if sync is not None else None
        except StorageError as exc:
            raise storage_unavailable() from exc
        if sync is None or source_row is None:
            raise sync_not_found(sync_id)
        return {"schema_version": "1.0", "sync": sync_resource(sync, source_row.provider)}

    @app.post("/api/v1/sources/{source_id}/disconnect")
    def disconnect_source(
        source_id: str,
        repo: Repository | None = Depends(get_repository),
        service: SyncService | None = Depends(get_sync_service),
    ):
        stored = _require_stored_source(source_id, repo)
        try:
            if service is not None:
                service.disconnect(stored.id)
            else:
                repo.disconnect_source(stored.id)
            refreshed = repo.get_source(stored.id)
            assert refreshed is not None
            return {"schema_version": "1.0", "source": _full_source(repo, refreshed)}
        except StorageError as exc:
            raise storage_unavailable() from exc

    @app.delete("/api/v1/sources/{source_id}", status_code=204)
    async def delete_source(
        source_id: str,
        request: Request,
        repo: Repository | None = Depends(get_repository),
        service: SyncService | None = Depends(get_sync_service),
    ):
        stored = _require_stored_source(source_id, repo)
        raw = await request.body()
        payload: Any = None
        if raw.strip():
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = None
        if not isinstance(payload, dict) or "source" not in payload:
            raise confirmation_required(source_id, missing=True)
        if payload["source"] != source_id:
            raise confirmation_required(source_id, payload["source"])
        try:
            if service is not None:
                service.delete(stored.id)
            else:
                repo.delete_source(stored.id)
        except StorageError as exc:
            raise storage_unavailable() from exc
        return Response(status_code=204)

    # SPA fallback регистрируется после всех API-маршрутов и /legacy, поэтому
    # /api/* и /legacy имеют приоритет. Клиентский маршрут без расширения файла
    # отдаёт index.html, файлы собранной статики (_app/…) — как есть.
    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str, request: Request):
        if path == "api" or path.startswith(("api/", "legacy")):
            raise HTTPException(status_code=404)
        if Path(path).suffix:
            candidate = build_file(path)
            if candidate is None:
                raise HTTPException(status_code=404)
            return client_page(candidate, request)
        return spa_index(request)
    return app


def _week_window_utc(week: str, timezone_name: str) -> tuple[datetime, datetime] | None:
    """Полуинтервал двух недель в UTC по зоне профиля; `None`, если неделя не является понедельником."""
    try:
        monday = date.fromisoformat(week)
        if monday.isoformat() != week or monday.weekday() != 0:
            raise ValueError
    except ValueError:
        return None
    tz = ZoneInfo(timezone_name)
    start = datetime.combine(monday - timedelta(days=7), time(0), tzinfo=tz).astimezone(timezone.utc)
    end = datetime.combine(monday + timedelta(days=7), time(0), tzinfo=tz).astimezone(timezone.utc)
    return start, end


def _require_snapshot(repo: Repository | None, source: str) -> Source:
    """Источник с хотя бы одним сохранённым занятием; иначе 503 storage/source_unavailable."""
    if repo is None:
        raise storage_unavailable()
    try:
        stored = repo.get_source_by_provider(source)
        has_snapshot = stored is not None and repo.has_activities(stored.id)
    except StorageError as exc:
        raise storage_unavailable() from exc
    if stored is None or not has_snapshot:
        last_success = None if stored is None or stored.last_success_at is None else format_utc(stored.last_success_at)
        raise source_unavailable(source, last_success)
    return stored


def _require_stored_source(source_id: str, repo: Repository | None) -> Source:
    if source_id not in SUPPORTED_PROVIDERS:
        raise source_not_found(source_id)
    if repo is None:
        raise storage_unavailable()
    try:
        stored = repo.get_source_by_provider(source_id)
    except StorageError as exc:
        raise storage_unavailable() from exc
    if stored is None:
        raise source_not_found(source_id)
    return stored


def _full_source(repo: Repository, stored: Source) -> dict:
    return source_resource(
        stored,
        provider=stored.provider,
        last_sync=repo.latest_sync(stored.id),
        coverage=repo.confirmed_coverage(stored.id),
    )


app = create_app()
