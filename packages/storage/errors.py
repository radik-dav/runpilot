"""Ошибки хранилища: сообщения пригодны для журнала — без адреса базы и пароля."""


class StorageError(Exception):
    """Общая ошибка хранилища."""


class StorageNotConfigured(StorageError):
    """Адрес базы не задан — хранилище не настроено."""


class StorageUnavailable(StorageError):
    """Соединение с базой не установлено."""


class StorageValidationError(StorageError, ValueError):
    """Запись не прошла проверку — до обращения к базе."""


class SourceNotActive(StorageError):
    """Импорт не начат: источник отключён или не найден."""


class SyncNotRunning(StorageError):
    """Импорт уже не выполняется: страница не записана, завершение пропущено."""


class MigrationError(StorageError):
    """Раннер миграций не смог выполнить каталог: имя файла или состав записей."""

    def __init__(self, message: str, file: str | None = None) -> None:
        self.file = file
        super().__init__(f"{message} (файл: {file})" if file else message)


_CONNECTION_PROBLEMS = (
    ("authentication failed", "ошибка аутентификации"),
    ("no password supplied", "пароль не задан"),
    ("does not exist", "база или роль не существует"),
    ("could not translate host name", "имя сервера не разрешается"),
    ("refused", "сервер не отвечает: соединение отклонено"),
    ("timeout", "истекло время ожидания соединения"),
    ("timed out", "истекло время ожидания соединения"),
    ("connection info", "некорректный адрес базы"),
    ("invalid uri", "некорректный адрес базы"),
)


def connection_problem(exc: Exception) -> str:
    """Категория сбоя подключения по тексту ошибки libpq; сам текст не возвращается — в нём может быть адрес базы."""
    text = str(exc).lower()
    for fragment, problem in _CONNECTION_PROBLEMS:
        if fragment in text:
            return problem
    return "соединение с базой не установлено"
