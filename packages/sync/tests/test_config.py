"""Команда коннектора и белый список окружения дочернего процесса."""

import unittest

from packages.sync.config import COMMAND_ENV, connector_command, connector_env


class ConnectorConfigTests(unittest.TestCase):
    def test_missing_or_blank_command_is_not_configured(self) -> None:
        for environ in ({}, {COMMAND_ENV: ""}, {COMMAND_ENV: "   "}, {COMMAND_ENV: "''"}):
            with self.subTest(environ=environ):
                self.assertIsNone(connector_command(environ))

    def test_command_is_split_with_quotes(self) -> None:
        environ = {COMMAND_ENV: '/bin/sh "/opt/garmin tools/run-mcp.sh" --read-only'}
        self.assertEqual(
            connector_command(environ),
            ["/bin/sh", "/opt/garmin tools/run-mcp.sh", "--read-only"],
        )

    def test_unbalanced_quote_is_rejected(self) -> None:
        self.assertIsNone(connector_command({COMMAND_ENV: '/bin/sh "unclosed'}))

    def test_connector_env_excludes_database_url_and_runpilot_settings(self) -> None:
        environ = {
            "PATH": "/usr/bin:/bin",
            "HOME": "/Users/synthetic",
            "GARMIN_MCP_BIN": "/opt/garmy-ai-tool",
            "GARMIN_EMAIL": "synthetic@example.invalid",
            "RUNPILOT_DB_URL": "postgresql://runpilot:secret-password@127.0.0.1:5433/runpilot",
            "RUNPILOT_DB_PASSWORD": "secret-password",
            "RUNPILOT_GARMIN_MCP_COMMAND": "/bin/sh run-mcp.sh",
            "UNRELATED_TOKEN": "do-not-pass",
        }
        passed = connector_env(environ)
        self.assertEqual(
            passed,
            {
                "PATH": "/usr/bin:/bin",
                "HOME": "/Users/synthetic",
                "GARMIN_MCP_BIN": "/opt/garmy-ai-tool",
                "GARMIN_EMAIL": "synthetic@example.invalid",
            },
        )
        self.assertFalse(any(key.startswith("RUNPILOT_") for key in passed))


if __name__ == "__main__":
    unittest.main()
