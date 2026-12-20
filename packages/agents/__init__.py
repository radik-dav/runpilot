"""Детерминированное ядро объяснений недели (RP-19, GitHub issue #22).

Каталог фактов и ссылок по снимку `compare_weeks`, шаблонная сводка `weekly-overview@1`
и проверка Critic. Только стандартная библиотека: без сети, базы данных, FastAPI и LLM.
"""

from .critic import check_plan
from .facts import (
    REQUIRED_ANSWER_FACTS,
    TEMPLATES,
    TEMPLATE_VERSION,
    VOCABULARY,
    WEEKDAYS,
    Catalogue,
    build_catalog,
    direction,
)
from .templates import RenderedAnswer, render_template

__all__ = [
    "Catalogue",
    "REQUIRED_ANSWER_FACTS",
    "RenderedAnswer",
    "TEMPLATES",
    "TEMPLATE_VERSION",
    "VOCABULARY",
    "WEEKDAYS",
    "build_catalog",
    "check_plan",
    "direction",
    "render_template",
]
