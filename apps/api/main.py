"""FastAPI-приложение RunPilot: прежний `/api/week`, контракт `/api/v1` и статический клиент."""

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from apps.api.errors import ApiError, activity_not_found, api_error_handler, invalid_input, missing_parameter
from apps.api.sources import DEMO_PROFILE, demo, source_problem
from packages.activities.demo import summary
from packages.activities.weeks import InvalidInputError, compare_weeks

WEB_DIR = Path(__file__).resolve().parents[1] / "web"
WEEKS_PATH = "/api/v1/weeks"


class ClientFiles(StaticFiles):
    """Файлы клиента: браузер каждый раз сверяет ETag и получает 304, если файл не изменился."""

    def file_response(self, full_path: Path, stat_result: os.stat_result, scope: dict, status_code: int = 200) -> Response:
        # Без Cache-Control браузер кэширует эвристически и после обновления выполняет старые модули.
        response = super().file_response(full_path, stat_result, scope, status_code)
        response.headers["cache-control"] = "no-cache"
        return response


client_files = ClientFiles(directory=WEB_DIR / "weeks")


def client_page(path: Path, request: Request) -> Response:
    """Страница целиком — как файлы крепления: ETag, no-cache и 304 по условному запросу."""
    return client_files.file_response(path, path.stat(), request.scope)


def utc_now() -> datetime:
    """Момент запроса в UTC; тесты заменяют через `app.dependency_overrides`."""
    return datetime.now(timezone.utc)


def create_app() -> FastAPI:
    app = FastAPI(title="RunPilot")
    app.add_exception_handler(ApiError, api_error_handler)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # В weeks источник проверяется первым, даже когда неделя или вид спорта отсутствуют.
        if request.url.path == WEEKS_PATH:
            source = request.query_params.get("source")
            if source is not None and (problem := source_problem(source)):
                return await api_error_handler(request, problem)
        return await missing_parameter(request, exc)

    @app.get("/", include_in_schema=False)
    def client(request: Request):
        return client_page(WEB_DIR / "weeks" / "index.html", request)

    @app.get("/legacy", include_in_schema=False)
    @app.get("/legacy/", include_in_schema=False)
    def legacy(request: Request):
        return client_page(WEB_DIR / "index.html", request)

    @app.get("/api/week")
    def week(sport: Literal["run", "bike"] = "run"):
        return summary(sport)

    @app.get(WEEKS_PATH)
    def weeks(source: str, sport: str, week: str, now: datetime = Depends(utc_now)):
        # Порядок проблем в ответе — как в контракте: источник, затем неделя, затем вид спорта.
        if problem := source_problem(source):
            raise problem
        data = demo.week(sport, week)
        try:
            return compare_weeks(
                source=source, sport=sport, week=week, profile=DEMO_PROFILE,
                as_of=now.isoformat(), coverage=data.coverage, activities=data.activities,
            )
        except InvalidInputError as exc:
            # Ошибки остальных полей (зона, метки времени) — сбой данных источника, а не запроса.
            if exc.field not in ("week", "sport"):
                raise
            raise invalid_input(exc) from exc

    @app.get("/api/v1/activities/{activity_id}")
    def activity(activity_id: str, now: datetime = Depends(utc_now)):
        card = demo.activity(activity_id, as_of=now.isoformat())
        if card is None:
            raise activity_not_found(activity_id)
        return card

    # Крепление в корне перехватывает любой адрес, поэтому оно всегда последнее.
    app.mount("/", client_files, name="weeks")
    return app


app = create_app()
