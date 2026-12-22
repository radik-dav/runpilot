from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from .models import (
    DEFAULT_LIMIT,
    DEFAULT_START,
    MAX_LIMIT,
    MAX_PAGES,
    MIN_LIMIT,
    SOURCE_ERROR_CATEGORIES,
    Diagnostic,
    NormalizedActivity,
    PageBatch,
    PageCall,
    SourceErrorCategory,
    TraversalResult,
)
from .normalize import extract_external_id, normalize_activity
from .stdio import McpProtocolError, McpTimeoutError, McpToolError


class ActivitiesPageSource(Protocol):
    def get_activities(self, start: int, limit: int) -> Sequence[Mapping[str, Any]]: ...


class PageHandler(Protocol):
    def __call__(self, batch: PageBatch) -> None: ...


def source_error_category(error: BaseException) -> SourceErrorCategory:
    if isinstance(error, McpToolError):
        category = error.category
        return category if category in SOURCE_ERROR_CATEGORIES else "tool_error"
    if isinstance(error, McpTimeoutError):
        return "timeout"
    if isinstance(error, McpProtocolError):
        return "protocol_error"
    return "source_error"


def traverse_activities(
    source: ActivitiesPageSource,
    *,
    start: int = DEFAULT_START,
    limit: int = DEFAULT_LIMIT,
    max_pages: int = MAX_PAGES,
    on_page: PageHandler | None = None,
    fallback_timezone: str | None = None,
) -> TraversalResult:
    if isinstance(start, bool) or not isinstance(start, int) or start < 0:
        raise ValueError("start должен быть неотрицательным целым")
    if isinstance(limit, bool) or not isinstance(limit, int) or not (MIN_LIMIT <= limit <= MAX_LIMIT):
        raise ValueError("limit должен быть в диапазоне 1–50")
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
        raise ValueError("max_pages должен быть положительным целым")

    result = TraversalResult(next_offset=start)
    seen_ids: set[str] = set()
    offset = start

    for page in range(1, max_pages + 1):
        try:
            raw_items = list(source.get_activities(start=offset, limit=limit))
        except Exception as exc:
            result.diagnostics.append(
                Diagnostic(
                    code="SOURCE_ERROR",
                    message="Чтение страницы Garmin MCP завершилось ошибкой; покрытие неполное",
                    severity="error",
                    page=page,
                    start=offset,
                    limit=limit,
                    category=source_error_category(exc),
                )
            )
            result.partial = True
            break

        received = len(raw_items)
        result.calls.append(PageCall(page=page, start=offset, limit=limit, received=received))
        result.records_received += received

        if received == 0:
            break

        page_ids = {
            external_id
            for item in raw_items
            if isinstance(item, Mapping)
            for external_id in [extract_external_id(item)]
            if external_id is not None
        }
        if page_ids and page_ids.issubset(seen_ids):
            result.duplicates_skipped += received
            result.diagnostics.append(
                Diagnostic(
                    code="REPEATED_PAGE",
                    message="Страница повторила уже полученные activityId; обход остановлен без дублей",
                    severity="error",
                    page=page,
                    start=offset,
                    limit=limit,
                )
            )
            result.partial = True
            result.coverage_confirmed = False
            break

        first_page_diagnostic = len(result.diagnostics)
        prior_seen = seen_ids
        seen_ids = seen_ids | page_ids
        overlapped_ids = page_ids & prior_seen
        if overlapped_ids:
            result.partial = True
            result.coverage_confirmed = False
            result.diagnostics.append(
                Diagnostic(
                    code="OVERLAPPING_PAGE",
                    message=(
                        f"Страница пересеклась с уже полученными activityId ({len(overlapped_ids)} шт.); "
                        "при смещении окна выдачи пропуск записей не исключён, покрытие неполное"
                    ),
                    page=page,
                    start=offset,
                    limit=limit,
                )
            )

        page_activities: list[NormalizedActivity] = []
        page_duplicates = 0
        page_skipped = 0
        page_ids_seen: set[str] = set()

        for item in raw_items:
            if not isinstance(item, Mapping):
                result.diagnostics.append(
                    Diagnostic(
                        code="INVALID_RECORD",
                        message="Элемент страницы не является объектом активности",
                        severity="error",
                        page=page,
                    )
                )
                result.partial = True
                result.coverage_confirmed = False
                page_skipped += 1
                continue

            external_id = extract_external_id(item)
            if external_id is not None and (external_id in prior_seen or external_id in page_ids_seen):
                result.duplicates_skipped += 1
                page_duplicates += 1
                continue
            if external_id is not None:
                page_ids_seen.add(external_id)

            outcome = normalize_activity(item, page=page, fallback_timezone=fallback_timezone)
            result.diagnostics.extend(outcome.diagnostics)
            if outcome.partial:
                result.partial = True
            if outcome.activity is None:
                result.coverage_confirmed = False
                page_skipped += 1
            else:
                result.activities.append(outcome.activity)
                page_activities.append(outcome.activity)

        offset += received
        result.next_offset = offset

        if on_page is not None:
            on_page(
                PageBatch(
                    page=page,
                    start=offset - received,
                    limit=limit,
                    received=received,
                    activities=tuple(page_activities),
                    duplicates_skipped=page_duplicates,
                    records_skipped=page_skipped,
                    diagnostics=tuple(result.diagnostics[first_page_diagnostic:]),
                    records_received=result.records_received,
                    next_offset=offset,
                    overlap_skipped=len(overlapped_ids),
                )
            )
    else:
        result.diagnostics.append(
            Diagnostic(
                code="PAGE_LIMIT_REACHED",
                message=f"Достигнут лимит в {max_pages} страниц; покрытие истории неполное",
                severity="warning",
                page=max_pages,
                start=offset,
                limit=limit,
            )
        )
        result.partial = True

    return result
