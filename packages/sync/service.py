"""Фоновая оркестрация чтения истории Garmin MCP в хранилище PostgreSQL."""

import logging
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from packages.integrations.models import PageBatch
from packages.integrations.stdio import GarminMcpStdioClient, McpError
from packages.integrations.traverse import source_error_category, traverse_activities
from packages.storage.errors import StorageError, SyncNotRunning
from packages.storage.models import Sync
from packages.storage.repository import Repository

from .config import COMMAND_ENV, connector_command, connector_env
from .diagnostics import completion_diagnostics, merge_diagnostics, page_diagnostics
from .errors import ConnectorNotConfigured, SyncCancelled

logger = logging.getLogger("runpilot.sync")

PAGE_SIZE = 20
MAX_PAGES = 20


@dataclass(slots=True)
class _ActiveSync:
    source_id: UUID
    cancel: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    pages_diagnostics: list[list[dict]] = field(default_factory=list)


class SyncService:
    """Запускает импорт в потоке процесса приложения и сохраняет каждую страницу через репозиторий.

    Один процесс приложения: реестр активных импортов в памяти даёт идемпотентный повторный запуск
    и совместную отмену, а частичный уникальный индекс `syncs_one_running_idx` страхует на уровне базы.
    """

    def __init__(
        self,
        repo: Repository,
        *,
        command: Sequence[str] | None = None,
        timeout: float = 10.0,
        environ: Mapping[str, str] | None = None,
        client_factory: type[GarminMcpStdioClient] = GarminMcpStdioClient,
    ) -> None:
        self._repo = repo
        self._command = list(command) if command is not None else connector_command(environ)
        self._env = connector_env(environ)
        self._timeout = timeout
        self._client_factory = client_factory
        self._lock = threading.Lock()
        self._active: dict[UUID, _ActiveSync] = {}

    @property
    def configured(self) -> bool:
        return self._command is not None

    def recover(self) -> int:
        """Отмечает импорты, оставшиеся `running` после перезапуска процесса, как `interrupted`."""
        count = self._repo.interrupt_after_restart()
        if count:
            logger.info("Отмечено прерванных после перезапуска импортов: %s", count)
        return count

    def start(self, provider: str = "garmin") -> Sync:
        """Начинает чтение активного источника или возвращает уже идущий импорт.

        Проверка команды коннектора идёт до обращения к базе: без `RUNPILOT_GARMIN_MCP_COMMAND`
        запись источника и импорта не создаётся.
        """
        if self._command is None:
            raise ConnectorNotConfigured(f"не задана переменная {COMMAND_ENV}")
        source = self._repo.get_or_create_source(provider)
        sync, started = self._repo.start_sync(source.id)
        if not started:
            return sync

        active = _ActiveSync(source_id=source.id)
        thread = threading.Thread(
            target=self._run,
            args=(sync.id, active),
            name=f"runpilot-sync-{sync.id}",
            daemon=True,
        )
        active.thread = thread
        with self._lock:
            self._active[sync.id] = active
        thread.start()
        return sync

    def disconnect(self, source_id: UUID) -> bool:
        """Останавливает идущий импорт источника (`source_disconnected`) и отключает источник."""
        self._cancel_source(source_id)
        return self._repo.disconnect_source(source_id)

    def delete(self, source_id: UUID) -> bool:
        """Останавливает идущий импорт и каскадно удаляет источник с импортами и занятиями."""
        self._cancel_source(source_id)
        return self._repo.delete_source(source_id)

    def wait(self, sync_id: UUID, timeout: float | None = None) -> bool:
        """Ждёт завершения потока импорта в текущем процессе; `False`, если он ещё работает."""
        with self._lock:
            active = self._active.get(sync_id)
        if active is None or active.thread is None:
            return True
        active.thread.join(timeout=timeout)
        return not active.thread.is_alive()

    def shutdown(self, timeout: float = 5.0) -> None:
        """Просит активные обходы остановиться между страницами и ждёт их потоки."""
        with self._lock:
            active = list(self._active.values())
        for item in active:
            item.cancel.set()
        for item in active:
            if item.thread is not None:
                item.thread.join(timeout=timeout)

    def _cancel_source(self, source_id: UUID) -> None:
        with self._lock:
            for item in self._active.values():
                if item.source_id == source_id:
                    item.cancel.set()

    def _store_page(self, sync_id: UUID, active: _ActiveSync, batch: PageBatch) -> None:
        if active.cancel.is_set():
            raise SyncCancelled
        self._repo.write_page(
            sync_id,
            activities=batch.activities,
            received=batch.received,
            duplicates_skipped=batch.overlap_skipped,
            in_page_duplicates=batch.duplicates_skipped - batch.overlap_skipped,
            records_skipped=batch.records_skipped,
        )
        active.pages_diagnostics.append(page_diagnostics(batch))

    def _run(self, sync_id: UUID, active: _ActiveSync) -> None:
        try:
            self._traverse_and_finish(sync_id, active)
        except (SyncCancelled, SyncNotRunning):
            return
        except McpError as exc:
            self._finish_safely(
                sync_id,
                state="failed",
                error_code=source_error_category(exc),
                diagnostics=merge_diagnostics(active.pages_diagnostics, []),
            )
        except StorageError as exc:
            # Если хранилище недоступно, обновить запись импорта нельзя: после перезапуска
            # процесса `recover()` переведёт её из `running` в `interrupted`.
            logger.warning("Импорт %s остановлен ошибкой хранилища (%s)", sync_id, type(exc).__name__)
        except Exception as exc:
            logger.error("Импорт %s прерван неожиданной ошибкой (%s)", sync_id, type(exc).__name__)
            self._finish_safely(
                sync_id,
                state="failed",
                error_code="source_error",
                diagnostics=merge_diagnostics(active.pages_diagnostics, []),
            )
        finally:
            with self._lock:
                self._active.pop(sync_id, None)

    def _traverse_and_finish(self, sync_id: UUID, active: _ActiveSync) -> None:
        assert self._command is not None
        with self._client_factory(self._command, timeout=self._timeout, env=self._env) as client:
            result = traverse_activities(
                client,
                start=0,
                limit=PAGE_SIZE,
                max_pages=MAX_PAGES,
                on_page=lambda batch: self._store_page(sync_id, active, batch),
                fallback_timezone=self._repo.ensure_local_user().timezone,
            )

        current = self._repo.get_sync(sync_id)
        if current is None or current.state != "running":
            return
        extra, error_code, unrecorded = completion_diagnostics(result, recorded_received=current.records_received)
        if unrecorded:
            current = self._repo.write_page(
                sync_id, activities=[], received=unrecorded, duplicates_skipped=unrecorded
            )
        diagnostics = merge_diagnostics(active.pages_diagnostics, extra)
        if active.cancel.is_set():
            return
        if error_code is not None:
            state = "failed"
        elif diagnostics:
            state = "partial"
        else:
            state = "complete"
        if self._repo.finish_sync(sync_id, state=state, error_code=error_code, diagnostics=diagnostics):
            logger.info("Импорт %s завершён: %s (записей: %s)", sync_id, state, current.records_saved)

    def _finish_safely(self, sync_id: UUID, *, state: str, error_code: str, diagnostics: list[dict]) -> None:
        try:
            self._repo.finish_sync(sync_id, state=state, error_code=error_code, diagnostics=diagnostics)
        except StorageError as exc:
            logger.warning("Не удалось записать итог импорта %s (%s)", sync_id, type(exc).__name__)
