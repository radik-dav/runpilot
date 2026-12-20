"""Детерминированная проверка плана Narrator по каталогу фактов снимка (Critic)."""

from collections.abc import Mapping

from .facts import REQUIRED_ANSWER_FACTS, Catalogue, direction


def check_plan(plan: Mapping[str, object], catalog: Catalogue, *, expected_source: str) -> list[str]:
    """Возвращает коды отклонений плана; пустой список — план принят.

    Коды: `unknown_fact_key`, `wrong_direction`, `zero_base_percent`, `foreign_link`,
    `evidence_mismatch`, `missing_required_fact`.
    """
    codes: set[str] = set()
    fact_keys = list(plan.get("fact_keys", []))
    for key in fact_keys:
        if key not in catalog.facts:
            if key == "change_percent":
                codes.add("zero_base_percent")
            else:
                codes.add("unknown_fact_key")

    expected = direction(catalog.facts.get("change_m"))
    template = plan.get("template")
    if expected and template != expected:
        codes.add("wrong_direction")

    own = catalog.own_activity_ids
    sources = catalog.activity_sources
    for key, ids in (plan.get("evidence") or {}).items():
        for activity_id in ids:
            if activity_id not in own or sources.get(activity_id) != expected_source:
                codes.add("foreign_link")
        truth = catalog.evidence.get(key)
        if truth is not None and set(ids) != set(truth):
            codes.add("evidence_mismatch")

    for key in REQUIRED_ANSWER_FACTS:
        if key in catalog.facts and key not in fact_keys:
            codes.add("missing_required_fact")

    return sorted(codes)
