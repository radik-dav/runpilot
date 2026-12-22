"""Перевод диагностики обхода Garmin MCP в формат контракта `docs/contracts/sources.md`."""

from collections.abc import Iterable, Sequence

from packages.integrations.models import Diagnostic, PageBatch, TraversalResult

DIAGNOSTIC_ORDER = (
    "page_repeated",
    "page_overlap",
    "duplicate_record",
    "invalid_record",
    "local_time_assumed",
    "invalid_metric",
    "page_limit_reached",
)

_PAGE_CODES = {
    "OVERLAPPING_PAGE": "page_overlap",
    "INVALID_RECORD": "invalid_record",
    "INVALID_ACTIVITY_ID": "invalid_record",
    "MISSING_UTC_TIME": "invalid_record",
    "INVALID_UTC_TIME": "invalid_record",
    "LOCAL_TIME_ASSUMED": "local_time_assumed",
    "INVALID_METRIC": "invalid_metric",
}


def page_diagnostics(batch: PageBatch) -> list[dict]:
    """Диагностики одной записанной страницы: `{code, page, count}` без текста провайдера."""
    counts: dict[str, int] = {}
    if batch.overlap_skipped:
        counts["page_overlap"] = batch.overlap_skipped
    in_page = batch.duplicates_skipped - batch.overlap_skipped
    if in_page > 0:
        counts["duplicate_record"] = in_page

    invalid_metric_ids: set[str | None] = set()
    local_time_ids: set[str | None] = set()
    for diagnostic in batch.diagnostics:
        code = _PAGE_CODES.get(diagnostic.code)
        if code is None or code in ("page_overlap", "duplicate_record"):
            continue
        if code == "invalid_metric":
            invalid_metric_ids.add(diagnostic.external_id)
        elif code == "local_time_assumed":
            local_time_ids.add(diagnostic.external_id)
        else:
            counts[code] = counts.get(code, 0) + 1
    if local_time_ids:
        counts["local_time_assumed"] = len(local_time_ids)
    if invalid_metric_ids:
        counts["invalid_metric"] = len(invalid_metric_ids)

    return [
        {"code": code, "page": batch.page, "count": counts[code]}
        for code in DIAGNOSTIC_ORDER
        if code in counts
    ]


def completion_diagnostics(
    result: TraversalResult, *, recorded_received: int
) -> tuple[list[dict], str | None, int]:
    """Диагностики завершения обхода, код сбоя источника и число незаписанных полученных записей.

    Повторённая страница (`REPEATED_PAGE`) не передаётся обработчику страниц, поэтому её записи
    учитываются здесь как `page_repeated` и добавляются к смещению перед завершением импорта.
    """
    repeated_received = max(0, result.records_received - recorded_received)
    extra: list[dict] = []
    error_code: str | None = None

    for diagnostic in result.diagnostics:
        if diagnostic.code == "REPEATED_PAGE":
            if repeated_received:
                extra.append({"code": "page_repeated", "page": _page_of(diagnostic), "count": repeated_received})
        elif diagnostic.code == "PAGE_LIMIT_REACHED":
            extra.append({"code": "page_limit_reached", "page": _page_of(diagnostic)})
        elif diagnostic.code == "SOURCE_ERROR":
            error_code = diagnostic.category or "source_error"

    return extra, error_code, repeated_received


def merge_diagnostics(pages: Iterable[Sequence[dict]], extra: Sequence[dict]) -> list[dict]:
    """Объединяет диагностики страниц и завершения, сохраняя порядок контракта."""
    combined = [dict(item) for page in pages for item in page] + [dict(item) for item in extra]
    combined.sort(key=lambda item: (item["page"], DIAGNOSTIC_ORDER.index(item["code"])))
    return combined


def _page_of(diagnostic: Diagnostic) -> int:
    return diagnostic.page if diagnostic.page is not None else 1
