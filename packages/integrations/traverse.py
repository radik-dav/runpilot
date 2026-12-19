from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from .models import (
    DEFAULT_LIMIT,
    DEFAULT_START,
    MAX_LIMIT,
    MAX_PAGES,
    MIN_LIMIT,
    Diagnostic,
    PageCall,
    TraversalResult,
)
from .normalize import extract_external_id, normalize_activity


class ActivitiesPageSource(Protocol):
    def get_activities(self, start: int, limit: int) -> Sequence[Mapping[str, Any]]: ...


def traverse_activities(
    source: ActivitiesPageSource,
    *,
    start: int = DEFAULT_START,
    limit: int = DEFAULT_LIMIT,
    max_pages: int = MAX_PAGES,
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
        except Exception:
            result.diagnostics.append(
                Diagnostic(
                    code="SOURCE_ERROR",
                    message="Чтение страницы Garmin MCP завершилось ошибкой; покрытие неполное",
                    severity="error",
                    page=page,
                    start=offset,
                    limit=limit,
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
            break

        prior_seen = seen_ids
        seen_ids = seen_ids | page_ids
        overlapped_ids = page_ids & prior_seen
        if overlapped_ids:
            result.partial = True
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
                continue

            external_id = extract_external_id(item)
            if external_id is not None and external_id in prior_seen:
                result.duplicates_skipped += 1
                continue

            outcome = normalize_activity(item, page=page)
            result.diagnostics.extend(outcome.diagnostics)
            if outcome.partial:
                result.partial = True
            if outcome.activity is not None:
                result.activities.append(outcome.activity)

        offset += received
        result.next_offset = offset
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
