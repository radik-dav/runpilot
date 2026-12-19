import os
import subprocess
import sys
import unittest
from unittest import mock

from packages.integrations.stdio import GarminMcpStdioClient, McpProtocolError, McpToolError
from packages.integrations.synthetic import SCENARIOS, verify_scenario


class StdioContractTests(unittest.TestCase):
    def test_all_synthetic_scenarios_pass(self) -> None:
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                report = verify_scenario(scenario)
                self.assertTrue(report["ok"], report)

    def test_stdio_handshake_and_read_only_surface(self) -> None:
        env = {key: value for key, value in os.environ.items() if not key.startswith("GARMIN_")}
        command = [sys.executable, "-m", "packages.integrations.synthetic", "serve", "--scenario", "main"]
        with GarminMcpStdioClient(command, env=env) as client:
            self.assertEqual(client.server_info["name"], "garmy-ai-tool-synthetic")
            self.assertEqual(client.protocol_version, "2025-11-25")
            tools = client.list_tools()
            self.assertEqual([tool["name"] for tool in tools], ["get_activities"])
            schema = tools[0]["inputSchema"]["properties"]["limit"]
            self.assertEqual(schema["minimum"], 1)
            self.assertEqual(schema["maximum"], 50)

            page = client.get_activities(0, 20)
            self.assertEqual(len(page), 8)
            self.assertEqual(page[0]["activityId"], 900000000001)

    def test_server_rejects_out_of_range_limit_and_write_tools(self) -> None:
        env = {key: value for key, value in os.environ.items() if not key.startswith("GARMIN_")}
        command = [sys.executable, "-m", "packages.integrations.synthetic", "serve", "--scenario", "main"]
        with GarminMcpStdioClient(command, env=env) as client:
            for bad_limit in (0, 51):
                with self.subTest(limit=bad_limit):
                    raw = client._request(
                        "tools/call",
                        {"name": "get_activities", "arguments": {"start": 0, "limit": bad_limit}},
                    )
                    self.assertIs(raw["isError"], True)
                    self.assertIn("limit", raw["structuredContent"]["error"])
            write_attempt = client._request("tools/call", {"name": "update_activity", "arguments": {}})
            self.assertIs(write_attempt["isError"], True)

    def test_tool_error_classification(self) -> None:
        env = {key: value for key, value in os.environ.items() if not key.startswith("GARMIN_")}
        command = [sys.executable, "-m", "packages.integrations.synthetic", "serve", "--scenario", "failure"]
        with GarminMcpStdioClient(command, env=env) as client:
            with self.assertRaises(McpToolError) as ctx:
                client.get_activities(20, 20)
            self.assertEqual(ctx.exception.category, "rate_limited")


class StdioCleanupTests(unittest.TestCase):
    def _tracking_popen(self):
        spawned: list[subprocess.Popen[bytes]] = []
        real_popen = subprocess.Popen

        def factory(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            spawned.append(process)
            return process

        return spawned, mock.patch("packages.integrations.stdio.subprocess.Popen", side_effect=factory)

    def test_direct_start_timeout_terminates_and_reaps_process(self) -> None:
        spawned, patcher = self._tracking_popen()
        command = [sys.executable, "-c", "import time; time.sleep(30)"]
        client = GarminMcpStdioClient(command, timeout=0.2)
        with patcher, self.assertRaises(McpProtocolError):
            client.start()
        self.assertEqual(len(spawned), 1)
        self.assertIsNotNone(spawned[0].poll())
        self.assertIsNone(client._process)

    def test_enter_eof_with_live_child_terminates_process(self) -> None:
        spawned, patcher = self._tracking_popen()
        command = [sys.executable, "-c", "import os, time; os.close(1); time.sleep(30)"]
        with patcher, self.assertRaises(McpProtocolError):
            with GarminMcpStdioClient(command, timeout=2.0):
                pass
        self.assertEqual(len(spawned), 1)
        self.assertIsNotNone(spawned[0].poll())

    def test_initialize_protocol_error_terminates_process(self) -> None:
        spawned, patcher = self._tracking_popen()
        script = (
            "import sys, time; "
            "sys.stdin.readline(); "
            "sys.stdout.write('{\"jsonrpc\":\"2.0\",\"id\":1,\"error\":{\"code\":-32600,\"message\":\"bad\"}}\\n'); "
            "sys.stdout.flush(); "
            "time.sleep(30)"
        )
        with patcher, self.assertRaises(McpProtocolError):
            with GarminMcpStdioClient([sys.executable, "-c", script], timeout=2.0):
                pass
        self.assertEqual(len(spawned), 1)
        self.assertIsNotNone(spawned[0].poll())

    def test_missing_binary_raises_protocol_error_without_leaking(self) -> None:
        client = GarminMcpStdioClient(["/nonexistent/runpilot-garmin-mcp-binary"], timeout=0.2)
        with self.assertRaises(McpProtocolError):
            client.start()
        self.assertIsNone(client._process)


if __name__ == "__main__":
    unittest.main()
