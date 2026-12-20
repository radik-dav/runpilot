"""Обвязка тестов оркестрации импорта: изолированная PostgreSQL и синтетический MCP stdio-сервер."""

import sys
import unittest
from uuid import UUID

from packages.storage.repository import Repository
from packages.storage.tests.support import DatabaseTestCase, TestDatabase
from packages.sync.service import SyncService


def synthetic_command(scenario: str) -> list[str]:
    return [sys.executable, "-m", "packages.integrations.synthetic", "serve", "--scenario", scenario]


class SyncServiceTestCase(DatabaseTestCase):
    services: list[SyncService]
    database: TestDatabase
    repo: Repository

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.database = TestDatabase()
        cls.addClassCleanup(cls.database.close)
        cls.repo = Repository(cls.database.url)
        cls.services = []

    @classmethod
    def make_service(cls, scenario: str = "multipage", **kwargs: object) -> SyncService:
        service = SyncService(cls.repo, command=synthetic_command(scenario), **kwargs)
        cls.services.append(service)
        return service

    def setUp(self) -> None:
        for service in self.services:
            service.shutdown()
        self.services.clear()
        self.database.reset()

    def tearDown(self) -> None:
        for service in self.services:
            service.shutdown()

    def wait_done(self, service: SyncService, sync_id: UUID, timeout: float = 15.0) -> None:
        self.assertTrue(service.wait(sync_id, timeout=timeout), f"импорт {sync_id} не завершился за {timeout} с")
