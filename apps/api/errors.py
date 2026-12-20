"""Единый конверт ошибок контракта `docs/contracts/weeks.md` (раздел 4)."""

from fastapi import Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from packages.activities.weeks import SPORTS, InvalidInputError

API_PREFIX = "/api/v1"

SOURCE_REQUIRED = "Параметр source обязателен и не должен быть пустым"
WEEK_REQUIRED = "Параметр week обязателен"
SPORT_REQUIRED = "Параметр sport обязателен"
SOURCE_NOT_FOUND = "Источник не найден или недоступен в текущем профиле"
ACTIVITY_NOT_FOUND = "Занятие не найдено или недоступно в текущем профиле"
SOURCE_UNAVAILABLE = "Источник временно недоступен и сохранённого снимка нет"

# Параметр → код и сообщение. Порядок — как в контракте: источник, затем неделя, затем вид спорта.
FIELDS = {
    "source": ("invalid_source", SOURCE_REQUIRED),
    "week": ("invalid_week", WEEK_REQUIRED),
    "sport": ("invalid_sport", SPORT_REQUIRED),
}


class ApiError(Exception):
    """Ответ с кодом контракта; `details` повторяет таблицу ошибок."""

    def __init__(self, status: int, code: str, message: str, details: dict) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details


def invalid_source(value: str) -> ApiError:
    return ApiError(422, "invalid_source", SOURCE_REQUIRED, {"field": "source", "value": value})


def source_not_found(source: str) -> ApiError:
    return ApiError(404, "source_not_found", SOURCE_NOT_FOUND, {"source": source})


def source_unavailable(source: str, last_success_at: str | None = None) -> ApiError:
    return ApiError(
        503,
        "source_unavailable",
        SOURCE_UNAVAILABLE,
        {"source": source, "retryable": True, "last_success_at": last_success_at},
    )


def sync_not_found(sync_id: str) -> ApiError:
    return ApiError(404, "sync_not_found", "Импорт не найден или недоступен в текущем профиле", {"sync_id": sync_id})


def source_disconnected(source: str) -> ApiError:
    return ApiError(
        409,
        "source_disconnected",
        "Источник отключён: чтение не запускается. "
        "Для повторного подключения удалите источник и запустите чтение заново",
        {"source": source},
    )


def confirmation_required(source: str, value: object = None, *, missing: bool = False) -> ApiError:
    details: dict[str, object] = {"field": "source"}
    if missing:
        details["reason"] = "missing"
    else:
        details["value"] = value
        details["reason"] = "mismatch"
    return ApiError(
        422,
        "confirmation_required",
        "Для удаления источника повторите его идентификатор в поле source тела запроса",
        details,
    )


def connector_unavailable(source: str, last_success_at: str | None) -> ApiError:
    return ApiError(
        503,
        "source_unavailable",
        "Команда коннектора не задана: чтение не запущено",
        {
            "source": source,
            "reason": "connector_not_configured",
            "retryable": False,
            "last_success_at": last_success_at,
        },
    )


def storage_unavailable() -> ApiError:
    return ApiError(503, "storage_unavailable", "Хранилище истории недоступно", {"retryable": True})


def activity_not_found(activity_id: str) -> ApiError:
    return ApiError(404, "activity_not_found", ACTIVITY_NOT_FOUND, {"activity_id": activity_id})


def run_not_found(run_id: str) -> ApiError:
    return ApiError(404, "run_not_found", "Запуск не найден или недоступен в текущем профиле", {"run_id": run_id})


def invalid_feedback(field: str) -> ApiError:
    return ApiError(
        422,
        "invalid_feedback",
        "Оценка должна задавать helpful, а при отрицательной оценке — причину",
        {"field": field},
    )


def invalid_input(error: InvalidInputError) -> ApiError:
    """Недопустимые `week` и `sport` расчёт описывает в полях контракта: код, сообщение, `reason`."""
    details = {"field": error.field, "value": error.value}
    if error.field == "week":
        details["reason"] = error.reason
    else:
        details["allowed"] = list(SPORTS)
    code = "invalid_week" if error.field == "week" else "invalid_sport"
    return ApiError(422, code, str(error), details)


def missing(field: str) -> ApiError:
    """Отсутствующий обязательный параметр: код своего поля, `details` без `value`."""
    code, message = FIELDS[field]
    details = {"field": field}
    if field == "week":
        details["reason"] = "invalid_format"
    if field == "sport":
        details["allowed"] = list(SPORTS)
    return ApiError(422, code, message, details)


async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
        status_code=exc.status,
    )


async def missing_parameter(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Отсутствующий параметр `/api/v1` — конверт 422 первого по контракту поля.

    Остальные маршруты (`/api/week`) получают прежний ответ FastAPI `{"detail": [...]}`.
    """
    if not request.url.path.startswith(API_PREFIX):
        return await request_validation_exception_handler(request, exc)
    # Неожиданная ошибка валидации даёт конверт первого по контракту поля, а не сбой сервера.
    field = next((name for name in FIELDS if any(item["loc"][-1] == name for item in exc.errors())), next(iter(FIELDS)))
    return await api_error_handler(request, missing(field))
