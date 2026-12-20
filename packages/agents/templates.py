"""Шаблонная сводка `weekly-overview@1` на русском по каталогу фактов."""

from dataclasses import dataclass

from .facts import TEMPLATE_VERSION, WEEKDAYS, Catalogue

WEEKDAY_RU = {
    "monday": "понедельник",
    "tuesday": "вторник",
    "wednesday": "среда",
    "thursday": "четверг",
    "friday": "пятница",
    "saturday": "суббота",
    "sunday": "воскресенье",
}
_SPORT_VERB = {"run": "пробежали", "bike": "проехали"}
_MAX_CONTRIBUTIONS = 3


@dataclass(frozen=True)
class RenderedAnswer:
    """Готовый шаблонный ответ: текст, версия, использованные факты и ссылки."""

    template: str
    version: str
    text: str
    facts: dict[str, object]
    evidence: dict[str, list[str]]
    sport: str
    week: str
    language: str


def _km(meters: object) -> str:
    value = meters / 1000
    if value == int(value):
        return str(int(value))
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def _signed_km(meters: object) -> str:
    if meters >= 0:
        return f"+{_km(meters)}"
    return f"-{_km(-meters)}"


def _top_contributions(catalog: Catalogue) -> list[tuple[str, object]]:
    """До трёх наибольших по модулю ненулевых дневных вкладов из каталога."""
    deltas = [
        (weekday, catalog.facts[f"{weekday}_delta_m"])
        for weekday in WEEKDAYS
        if f"{weekday}_delta_m" in catalog.facts and catalog.facts[f"{weekday}_delta_m"] != 0
    ]
    deltas.sort(key=lambda item: abs(item[1]), reverse=True)
    return deltas[:_MAX_CONTRIBUTIONS]


def render_template(
    catalog: Catalogue,
    *,
    sport: str,
    week: str,
    language: str = "ru",
) -> RenderedAnswer:
    """Детерминированная русская сводка: `increase`, `decrease` и нейтральная при `change_m == 0`.

    Метры переводятся в километры только при отображении, канонические значения фактов
    в `RenderedAnswer.facts` не меняются. Процент в шаблонной сводке не используется.
    """
    if language != "ru":
        raise ValueError(f"Поддерживается только язык ru, получен {language!r}")
    verb = _SPORT_VERB.get(sport)
    if verb is None:
        raise ValueError(f"Поддерживаются только виды спорта run и bike, получен {sport!r}")
    change_m = catalog.facts.get("change_m")
    if change_m is None or "current_m" not in catalog.facts or "previous_m" not in catalog.facts:
        raise ValueError("Шаблонная сводка требует факты current_m, previous_m и change_m")

    current_km = _km(catalog.facts["current_m"])
    previous_km = _km(catalog.facts["previous_m"])
    facts: dict[str, object] = {
        "current_m": catalog.facts["current_m"],
        "previous_m": catalog.facts["previous_m"],
        "change_m": change_m,
    }
    evidence: dict[str, list[str]] = {}
    # Итоги недели и изменение — это тоже опубликованные числа, подтверждаемые занятиями
    # контракта (current.total_m, previous.total_m, comparison.change_m).
    for key in ("current_m", "previous_m", "change_m"):
        if key in catalog.evidence:
            evidence[key] = list(catalog.evidence[key])

    if change_m == 0:
        template = "neutral"
        text = f"За неделю вы {verb} {current_km} км, как и неделей ранее."
    else:
        template = "increase" if change_m > 0 else "decrease"
        delta_km = _km(abs(change_m))
        text = f"За неделю вы {verb} {current_km} км против {previous_km} км неделей ранее."
        if template == "increase":
            text += f" Прибавка составила {delta_km} км."
        else:
            text += f" Снижение составило {delta_km} км."
        contributions = _top_contributions(catalog)
        if contributions:
            parts = [
                f"{WEEKDAY_RU[weekday]} {_signed_km(delta)} км"
                for weekday, delta in contributions
            ]
            text += " По дням: " + ", ".join(parts) + "."
            for weekday, delta in contributions:
                key = f"{weekday}_delta_m"
                facts[key] = delta
                if key in catalog.evidence:
                    evidence[key] = list(catalog.evidence[key])

    return RenderedAnswer(
        template=template,
        version=TEMPLATE_VERSION,
        text=text,
        facts=facts,
        evidence=evidence,
        sport=sport,
        week=week,
        language=language,
    )
