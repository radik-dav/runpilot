"""Настройки хранилища — только переменные окружения; адреса баз и пароли в Git не попадают."""

import os

DB_URL_ENV = "RUNPILOT_DB_URL"
TIMEZONE_ENV = "RUNPILOT_TIMEZONE"
DEFAULT_TIMEZONE = "Europe/Moscow"


def db_url() -> str | None:
    """Адрес базы из `RUNPILOT_DB_URL`; не задан или пуст — хранилище не настроено."""
    return os.environ.get(DB_URL_ENV, "").strip() or None


def profile_timezone() -> str:
    """Зона локального профиля из `RUNPILOT_TIMEZONE`, по умолчанию `Europe/Moscow`."""
    return os.environ.get(TIMEZONE_ENV, "").strip() or DEFAULT_TIMEZONE
