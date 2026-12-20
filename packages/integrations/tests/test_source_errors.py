import json
import sys
import unittest
from collections.abc import Mapping, Sequence
from typing import Any

from packages.integrations.models import Diagnostic, TraversalResult
from packages.integrations.stdio import GarminMcpStdioClient, McpProtocolError, McpTimeoutError, McpToolError
from packages.integrations.synthetic import TOOL_ERROR_TEXTS, SyntheticGarminBackend, check_invariants
from packages.integrations.traverse import traverse_activities


class DictSource:
    def __init__(self, pages: dict[int, Any]) -> None:
        self.pages = pages

    def get_activities(self, start: int, limit: int) -> Sequence[Mapping[str, Any]]:
        value = self.pages[start]
        if isinstance(value, Exception):
            raise value
        return value


class SourceErrorCategoryTests(unittest.TestCase):
    def test_category_follows_client_error_class(self) -> None:
        cases = {
            "auth_error": McpToolError("auth_error", "Локальный коннектор не смог авторизоваться в Garmin"),
            "rate_limited": McpToolError("rate_limited", "Garmin ограничил частоту запросов"),
            "invalid_limit": McpToolError("invalid_limit", "Garmin MCP отклонил размер страницы limit"),
            "tool_error": McpToolError("tool_error", "Garmin MCP вернул ошибку инструмента"),
            "timeout": McpTimeoutError("Таймаут ответа Garmin MCP на tools/call"),
            "protocol_error": McpProtocolError("Garmin MCP завершил stdout до ответа"),
        }
        for category, error in cases.items():
            with self.subTest(category=category):
                (diagnostic,) = traverse_activities(DictSource({0: error})).diagnostics
                self.assertEqual((diagnostic.code, diagnostic.category), ("SOURCE_ERROR", category))

    def test_any_other_exception_maps_to_source_error(self) -> None:
        for error in (RuntimeError("synthetic boom"), PermissionError("synthetic denial"), OSError("synthetic crash")):
            with self.subTest(error=type(error).__name__):
                (diagnostic,) = traverse_activities(DictSource({0: error})).diagnostics
                self.assertEqual(diagnostic.category, "source_error")

    def test_unknown_tool_category_falls_back_to_tool_error(self) -> None:
        (diagnostic,) = traverse_activities(DictSource({0: McpToolError("mystery", "synthetic")})).diagnostics
        self.assertEqual(diagnostic.category, "tool_error")

    def test_failure_after_clean_pages_keeps_pages_and_names_category(self) -> None:
        for scenario, (category, clean_records, failing_page) in {
            "auth_error": ("auth_error", 40, 3),
            "invalid_limit": ("invalid_limit", 20, 2),
            "tool_error": ("tool_error", 20, 2),
            "timeout": ("timeout", 20, 2),
            "protocol_error": ("protocol_error", 20, 2),
        }.items():
            with self.subTest(scenario=scenario):
                result = traverse_activities(SyntheticGarminBackend(scenario))
                (diagnostic,) = result.diagnostics
                self.assertEqual((diagnostic.code, diagnostic.category), ("SOURCE_ERROR", category))
                self.assertEqual(
                    (diagnostic.page, diagnostic.start, diagnostic.severity),
                    (failing_page, clean_records, "error"),
                )
                self.assertEqual([call.start for call in result.calls], list(range(0, clean_records, 20)))
                self.assertEqual(
                    (len(result.activities), result.records_received, result.next_offset),
                    (clean_records, clean_records, clean_records),
                )
                self.assertTrue(result.partial)
                self.assertTrue(result.coverage_confirmed)

    def test_invariants_reject_provider_text_in_result(self) -> None:
        self.assertEqual(
            check_invariants(traverse_activities(SyntheticGarminBackend("auth_error"))),
            [],
        )
        leaked = TraversalResult(
            diagnostics=[Diagnostic("SOURCE_ERROR", TOOL_ERROR_TEXTS["auth_error"], category="auth_error")]
        )
        self.assertEqual(check_invariants(leaked), ["В итог попал исходный текст ответа провайдера"])

    def test_diagnostic_keeps_neither_exception_nor_provider_text(self) -> None:
        secret = "synthetic-provider-token-0123456789"
        errors = (
            RuntimeError(secret),
            McpToolError("auth_error", secret),
            McpProtocolError(secret),
            McpTimeoutError(secret),
        )
        for error in errors:
            with self.subTest(error=type(error).__name__):
                result = traverse_activities(DictSource({0: error}))
                serialized = json.dumps(result.to_dict(), ensure_ascii=False)
                self.assertNotIn(secret, serialized)
                self.assertNotIn("synthetic", serialized)

    def test_category_is_serialized_only_when_set(self) -> None:
        self.assertNotIn("category", Diagnostic("MISSING_UTC_TIME", "synthetic").to_dict())
        self.assertEqual(Diagnostic("SOURCE_ERROR", "synthetic", category="timeout").to_dict()["category"], "timeout")


class McpTimeoutErrorTests(unittest.TestCase):
    def test_timeout_is_a_protocol_error_with_its_own_class(self) -> None:
        self.assertTrue(issubclass(McpTimeoutError, McpProtocolError))

    def test_missing_answer_raises_timeout_error(self) -> None:
        client = GarminMcpStdioClient([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.2)
        with self.assertRaises(McpTimeoutError):
            client.start()
        self.assertIsNone(client._process)

    def test_closed_stdout_raises_protocol_error_but_not_timeout(self) -> None:
        command = [sys.executable, "-c", "import os, time; os.close(1); time.sleep(30)"]
        with self.assertRaises(McpProtocolError) as ctx:
            with GarminMcpStdioClient(command, timeout=2.0):
                pass
        self.assertNotIsInstance(ctx.exception, McpTimeoutError)


if __name__ == "__main__":
    unittest.main()
