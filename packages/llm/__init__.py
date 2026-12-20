"""Адаптер модели Narrator (RP-20, GitHub issue #23).

Протокол `NarratorModel.complete(payload, *, max_tokens, timeout_s) -> ModelPlan` и три
реализации: `DisabledNarrator` (выключена по умолчанию), `ScriptedNarrator` (заготовки для
тестов и `evals/`) и `HttpNarrator` (включается только явной настройкой `RUNPILOT_LLM_*`).
Только стандартная библиотека; числа и ссылки подставляет сервер, а не модель.
"""

from .narrator import (
    API_KEY_ENV,
    BASE_URL_ENV,
    FORBIDDEN_FIELDS,
    MODEL_ENV,
    PROVIDER_ENV,
    DisabledNarrator,
    HttpNarrator,
    InvalidModelResponse,
    ModelDisabled,
    ModelPayloadError,
    ModelPlan,
    ModelTimeout,
    NarratorError,
    NarratorModel,
    ProviderError,
    ScriptedNarrator,
    build_payload,
    validate_payload,
)

__all__ = [
    "API_KEY_ENV",
    "BASE_URL_ENV",
    "FORBIDDEN_FIELDS",
    "MODEL_ENV",
    "PROVIDER_ENV",
    "DisabledNarrator",
    "HttpNarrator",
    "InvalidModelResponse",
    "ModelDisabled",
    "ModelPayloadError",
    "ModelPlan",
    "ModelTimeout",
    "NarratorError",
    "NarratorModel",
    "ProviderError",
    "ScriptedNarrator",
    "build_payload",
    "validate_payload",
]
