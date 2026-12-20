"""Ошибки оркестрации импорта. Тексты безопасны для журнала и не содержат секретов."""


class SyncError(Exception):
    """Общая ошибка оркестрации импорта."""


class ConnectorNotConfigured(SyncError):
    """Команда коннектора не задана в `RUNPILOT_GARMIN_MCP_COMMAND`."""


class SyncCancelled(SyncError):
    """Обход остановлен по запросу отключения или удаления источника."""
