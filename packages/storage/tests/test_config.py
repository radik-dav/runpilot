import os
import unittest
from unittest.mock import patch

from packages.storage import (
    DEFAULT_TIMEZONE,
    Repository,
    StorageNotConfigured,
    StorageValidationError,
    db_url,
    profile_timezone,
)


class ConfigTests(unittest.TestCase):
    def test_db_url_unset_or_blank_means_storage_not_configured(self) -> None:
        for value in (None, "", "   "):
            with self.subTest(value=value), patch.dict(os.environ, {}, clear=True):
                if value is not None:
                    os.environ["RUNPILOT_DB_URL"] = value
                self.assertIsNone(db_url())

    def test_db_url_is_stripped(self) -> None:
        with patch.dict(os.environ, {"RUNPILOT_DB_URL": "  postgresql://db  "}):
            self.assertEqual(db_url(), "postgresql://db")

    def test_timezone_defaults_to_moscow(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(DEFAULT_TIMEZONE, "Europe/Moscow")
            self.assertEqual(profile_timezone(), "Europe/Moscow")

    def test_timezone_is_read_from_environment(self) -> None:
        with patch.dict(os.environ, {"RUNPILOT_TIMEZONE": " America/New_York "}):
            self.assertEqual(profile_timezone(), "America/New_York")

    def test_repository_from_env_is_none_without_db_url(self) -> None:
        with patch.dict(os.environ, {"RUNPILOT_TIMEZONE": "Europe/Berlin"}, clear=True):
            self.assertIsNone(Repository.from_env())

    def test_repository_from_env_opens_configured_storage(self) -> None:
        with patch.dict(os.environ, {"RUNPILOT_DB_URL": "postgresql://db"}):
            self.assertIsInstance(Repository.from_env(), Repository)

    def test_repository_requires_db_url(self) -> None:
        with self.assertRaises(StorageNotConfigured):
            Repository("")

    def test_repository_rejects_unknown_zone_before_any_connection(self) -> None:
        for timezone in ("Mars/Olympus", "", "/etc/localtime"):
            with self.subTest(timezone=timezone), self.assertRaises(StorageValidationError):
                Repository("postgresql://db", timezone=timezone)


if __name__ == "__main__":
    unittest.main()
