"""Команда коннектора из окружения и минимальный набор переменных для её процесса."""

import os
import shlex
from collections.abc import Mapping

COMMAND_ENV = "RUNPILOT_GARMIN_MCP_COMMAND"

# Процесс коннектора получает только переменные для запуска и авторизации Garmin.
# Настройки RunPilot (RUNPILOT_DB_URL, RUNPILOT_DB_PASSWORD и прочие RUNPILOT_*) не передаются.
CONNECTOR_ENV_KEYS = frozenset({
    "PATH",
    "HOME",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "GARMIN_MCP_BIN",
    "GARMIN_EMAIL",
    "GARMIN_PASSWORD",
    "GARMIN_SERVICE_TICKET",
    "GARMIN_TOTP_SECRET",
    "GARMIN_TOKEN_DIR",
})


def connector_command(environ: Mapping[str, str] | None = None) -> list[str] | None:
    """Команда запуска коннектора из `RUNPILOT_GARMIN_MCP_COMMAND` или `None`, если она не задана."""
    env = os.environ if environ is None else environ
    raw = env.get(COMMAND_ENV, "").strip()
    if not raw:
        return None
    try:
        parts = shlex.split(raw)
    except ValueError:
        return None
    return parts if parts and parts[0] else None


def connector_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Белый список переменных окружения для дочернего процесса коннектора."""
    env = os.environ if environ is None else environ
    return {
        key: value
        for key, value in env.items()
        if key in CONNECTOR_ENV_KEYS and not key.startswith("RUNPILOT_")
    }
