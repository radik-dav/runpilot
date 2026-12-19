import argparse
import copy
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .models import MAX_LIMIT, MIN_LIMIT
from .stdio import GarminMcpStdioClient, McpToolError
from .traverse import traverse_activities

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "activities_page.json"
SCENARIOS = ("main", "empty", "repeat", "overlap", "failure", "limit", "validation")

TOOL_SCHEMA: dict[str, Any] = {
    "name": "get_activities",
    "description": "Synthetic read-only Garmin activities page",
    "inputSchema": {
        "type": "object",
        "properties": {
            "start": {"type": "integer", "minimum": 0, "default": 0},
            "limit": {"type": "integer", "minimum": MIN_LIMIT, "maximum": MAX_LIMIT, "default": 20},
        },
    },
}


def load_fixture_page() -> list[dict[str, Any]]:
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    return payload["activities"]


def _synthetic_records(count: int, *, prefix: int = 910000000000) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for index in range(count):
        records.append({
            "activityId": prefix + index,
            "activityName": f"Synthetic Record {index:03d}",
            "startTimeLocal": f"2026-12-{1 + index // 24:02d}T{index % 24:02d}:00:00.0",
            "startTimeGmt": f"2026-12-{1 + index // 24:02d}T{index % 24:02d}:00:00.0",
            "activityType": {"typeId": 1, "typeKey": "running", "parentTypeId": 1},
            "distance": 5000.0 + index * 10,
            "duration": 1500.0 + index,
            "movingDuration": 1400.0 + index,
            "elapsedDuration": 1550.0 + index,
        })
    return records


class SyntheticGarminBackend:
    def __init__(self, scenario: str) -> None:
        if scenario not in SCENARIOS:
            raise ValueError(f"Неизвестный сценарий: {scenario}")
        self.scenario = scenario
        self.calls: list[dict[str, int | str]] = []
        self.fixture_records = load_fixture_page()
        self.history = _synthetic_records(60)

    def get_activities(self, start: int, limit: int) -> list[Mapping[str, Any]]:
        if start < 0 or not (MIN_LIMIT <= limit <= MAX_LIMIT):
            raise ValueError("limit должен быть от 1 до 50")
        self.calls.append({"tool": "get_activities", "start": start, "limit": limit})

        if self.scenario == "main":
            return copy.deepcopy(self.fixture_records[start:start + limit])
        if self.scenario == "empty":
            return []
        if self.scenario == "repeat":
            if start == 0:
                return copy.deepcopy(self.history[:20])
            if start == 20:
                return copy.deepcopy(self.history[:20])
            return []
        if self.scenario == "overlap":
            if start == 0:
                return copy.deepcopy(self.history[0:20])
            if start == 20:
                return copy.deepcopy(self.history[18:25])
            if start in (27, 47):
                return copy.deepcopy(self.history[start:start + limit])
            return []
        if self.scenario == "failure":
            if start == 0:
                return copy.deepcopy(self.history[:20])
            raise PermissionError("synthetic rate limit")
        if self.scenario == "limit":
            return copy.deepcopy(self.history[start:start + limit])
        if self.scenario == "validation":
            return copy.deepcopy(self.fixture_records[start:start + limit])
        return []

    def tool_error(self, start: int) -> dict[str, Any] | None:
        if self.scenario == "failure" and start > 0:
            return {"error": "Garmin ограничил частоту запросов. Повторите позже."}
        return None


def serve_stdio(scenario: str) -> None:
    backend = SyntheticGarminBackend(scenario)
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer

    def reply(request_id: Any, result: Mapping[str, Any]) -> None:
        message = {"jsonrpc": "2.0", "id": request_id, "result": dict(result)}
        stdout.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
        stdout.flush()

    for raw_line in stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            request = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(request, dict):
            continue
        method = request.get("method")
        request_id = request.get("id")
        if request_id is None:
            continue
        if method == "initialize":
            reply(request_id, {
                "protocolVersion": "2025-11-25",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "garmy-ai-tool-synthetic", "version": "0.2.0-synthetic"},
                "instructions": "Synthetic read-only Garmin MCP; только get_activities",
            })
        elif method == "ping":
            reply(request_id, {})
        elif method == "tools/list":
            reply(request_id, {"tools": [TOOL_SCHEMA]})
        elif method == "tools/call":
            params = request.get("params") or {}
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if name != "get_activities":
                reply(request_id, {
                    "isError": True,
                    "structuredContent": {"error": "write_or_unknown_tool_forbidden"},
                    "content": [{"type": "text", "text": "write_or_unknown_tool_forbidden"}],
                })
                continue
            start = arguments.get("start", 0)
            limit = arguments.get("limit", 20)
            if isinstance(start, bool) or not isinstance(start, int) or start < 0:
                reply(request_id, {
                    "isError": True,
                    "structuredContent": {"error": "start должен быть неотрицательным"},
                    "content": [{"type": "text", "text": "invalid start"}],
                })
                continue
            if isinstance(limit, bool) or not isinstance(limit, int) or not (MIN_LIMIT <= limit <= MAX_LIMIT):
                reply(request_id, {
                    "isError": True,
                    "structuredContent": {"error": "limit должен быть от 1 до 50"},
                    "content": [{"type": "text", "text": "limit должен быть от 1 до 50"}],
                })
                continue
            error = backend.tool_error(start)
            if error is not None:
                reply(request_id, {
                    "isError": True,
                    "structuredContent": error,
                    "content": [{"type": "text", "text": json.dumps(error, ensure_ascii=False)}],
                })
                continue
            activities = backend.get_activities(start, limit)
            structured = {"activities": activities}
            reply(request_id, {
                "isError": False,
                "structuredContent": structured,
                "content": [{"type": "text", "text": json.dumps(structured, ensure_ascii=False)}],
            })
        else:
            reply(request_id, {})


def run_scenario(
    scenario: str,
    *,
    max_pages: int = 20,
    limit: int = 20,
) -> tuple[Any, dict[str, Any]]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GARMIN_")}
    command = [sys.executable, "-m", "packages.integrations.synthetic", "serve", "--scenario", scenario]
    with GarminMcpStdioClient(command, timeout=10.0, env=env) as client:
        tools = client.list_tools()
        result = traverse_activities(client, limit=limit, max_pages=max_pages)
        meta = {
            "server_info": client.server_info,
            "protocol_version": client.protocol_version,
            "tools": [tool.get("name") for tool in tools],
        }
    return result, meta


def check_invariants(result: Any) -> list[str]:
    errors: list[str] = []
    ids = [activity.external_id for activity in result.activities]
    if len(ids) != len(set(ids)):
        errors.append("В результате есть дубликаты external_id")
    for activity in result.activities:
        if not isinstance(activity.external_id, str):
            errors.append("external_id не является строкой")
        if activity.started_at.tzinfo is None or activity.started_at.utcoffset().total_seconds() != 0:
            errors.append(f"{activity.external_id}: started_at не в UTC")
        if activity.sport not in ("run", "bike", "other"):
            errors.append(f"{activity.external_id}: недопустимый sport {activity.sport}")
        for field_name in ("distance_m", "duration_s"):
            value = getattr(activity, field_name)
            if value is not None and value < 0:
                errors.append(f"{activity.external_id}: {field_name} отрицательна")
    for serialized in (activity.to_dict() for activity in result.activities):
        forbidden = {"activityName", "activity_name", "startTimeLocal", "start_time_local", "coordinates", "raw"}
        if forbidden.intersection(serialized):
            errors.append("В нормализованную запись попали приватные или сырые поля")
    return errors


def verify_scenario(scenario: str) -> dict[str, Any]:
    checks: list[str] = []

    if scenario == "validation":
        env = {key: value for key, value in os.environ.items() if not key.startswith("GARMIN_")}
        command = [sys.executable, "-m", "packages.integrations.synthetic", "serve", "--scenario", scenario]
        rejected: list[str] = []
        with GarminMcpStdioClient(command, timeout=10.0, env=env) as client:
            for bad_limit in (0, 51):
                try:
                    client.get_activities(0, bad_limit)
                except ValueError:
                    rejected.append(f"client:{bad_limit}")
            for bad_limit in (0, 51):
                raw = client._request(
                    "tools/call",
                    {"name": "get_activities", "arguments": {"start": 0, "limit": bad_limit}},
                )
                structured = raw.get("structuredContent") or {}
                if raw.get("isError") is True and "limit" in str(structured.get("error", "")):
                    rejected.append(f"server:{bad_limit}")
            write_attempt = client._request("tools/call", {"name": "update_activity", "arguments": {}})
            if write_attempt.get("isError") is True:
                checks.append("Неизвестный/пишущий инструмент отклонён сервером")
        expected = ["client:0", "client:51", "server:0", "server:51"]
        ok = rejected == expected
        return {
            "scenario": scenario,
            "ok": ok,
            "checks": [f"Отклонены limit=0 и limit=51 на клиенте и сервере: {rejected == expected}"],
            "rejected": rejected,
        }

    max_pages = 2 if scenario == "limit" else 20
    result, meta = run_scenario(scenario, max_pages=max_pages)
    errors = check_invariants(result)
    diagnostic_codes = [diagnostic.code for diagnostic in result.diagnostics]
    offsets = [(call.start, call.limit) for call in result.calls]

    if scenario == "main":
        expected_offsets = [(0, 20), (8, 20)]
        ok = (
            offsets == expected_offsets
            and len(result.activities) == 7
            and result.partial
            and "MISSING_UTC_TIME" in diagnostic_codes
            and not errors
        )
        checks.append(f"Вызовы get_activities: {offsets}")
        checks.append("7 записей нормализовано, 1 пропущена (только местное время) -> partial=True")
        checks.append("duration_s взят из duration, а не movingDuration/elapsedDuration")
    elif scenario == "empty":
        ok = offsets == [(0, 20)] and not result.activities and not result.partial and not errors
        checks.append("Пустая первая страница завершила обход одним вызовом (0, 20), partial=False")
    elif scenario == "repeat":
        ok = (
            offsets == [(0, 20), (20, 20)]
            and len(result.activities) == 20
            and result.duplicates_skipped == 20
            and "REPEATED_PAGE" in diagnostic_codes
            and result.partial
            and not errors
        )
        checks.append(f"Повтор страницы обнаружен: {offsets}, уникальных записей=20, дублей пропущено=20, partial=True")
    elif scenario == "overlap":
        returned_ids = {activity.external_id for activity in result.activities}
        skipped_ids = {str(910000000000 + index) for index in (25, 26)}
        ok = (
            offsets == [(0, 20), (20, 20), (27, 20), (47, 20), (60, 20)]
            and len(result.activities) == 58
            and returned_ids.isdisjoint(skipped_ids)
            and result.duplicates_skipped == 2
            and result.partial
            and "OVERLAPPING_PAGE" in diagnostic_codes
            and not errors
        )
        checks.append(
            f"Частичное пересечение: {offsets} пропускает записи 25 и 26; "
            "уникальных записей=58, дублей пропущено=2, OVERLAPPING_PAGE -> partial=True"
        )
    elif scenario == "failure":
        ok = (
            offsets == [(0, 20)]
            and len(result.activities) == 20
            and "SOURCE_ERROR" in diagnostic_codes
            and result.partial
            and not errors
        )
        checks.append("Сбой на второй странице сохранил 20 записей первой страницы и пометил partial=True")
    elif scenario == "limit":
        ok = (
            offsets == [(0, 20), (20, 20)]
            and len(result.activities) == 40
            and "PAGE_LIMIT_REACHED" in diagnostic_codes
            and result.partial
            and not errors
        )
        checks.append("Лимит max_pages=2 остановил обход с диагностикой PAGE_LIMIT_REACHED и partial=True")
    else:
        ok = False

    if meta["tools"] != ["get_activities"]:
        ok = False
        errors.append(f"Неожиданный список инструментов: {meta['tools']}")
    if errors:
        ok = False

    return {
        "scenario": scenario,
        "ok": ok,
        "checks": checks,
        "invariant_errors": errors,
        "meta": meta,
        "result": result.to_dict(),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Synthetic Garmin MCP stdio server and verification")
    subparsers = parser.add_subparsers(dest="command", required=True)
    serve_parser = subparsers.add_parser("serve")
    serve_parser.add_argument("--scenario", choices=SCENARIOS, default="main")
    verify_parser = subparsers.add_parser("verify")
    verify_parser.add_argument("--scenario", choices=(*SCENARIOS, "all"), default="main")
    args = parser.parse_args(argv)

    if args.command == "serve":
        serve_stdio(args.scenario)
        return 0

    scenarios = SCENARIOS if args.scenario == "all" else (args.scenario,)
    reports = [verify_scenario(name) for name in scenarios]
    print(json.dumps(reports if args.scenario == "all" else reports[0], ensure_ascii=False, indent=2))
    return 0 if all(report["ok"] for report in reports) else 1


if __name__ == "__main__":
    raise SystemExit(main())
