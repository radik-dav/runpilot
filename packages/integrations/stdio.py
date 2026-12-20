import json
import queue
import subprocess
import threading
from collections.abc import Mapping, Sequence
from typing import Any

from .models import MAX_LIMIT, MIN_LIMIT


class McpError(RuntimeError):
    pass


class McpProtocolError(McpError):
    pass


class McpTimeoutError(McpProtocolError):
    pass


class McpToolError(McpError):
    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


def _classify_tool_error(payload: Mapping[str, Any]) -> McpToolError:
    message = payload.get("error")
    if not isinstance(message, str):
        content = payload.get("content")
        message = ""
        if isinstance(content, list):
            for item in content:
                if isinstance(item, Mapping) and isinstance(item.get("text"), str):
                    message = item["text"]
                    break
    if "Повторите позже" in message or "429" in message:
        return McpToolError("rate_limited", "Garmin ограничил частоту запросов")
    if "войти" in message or "учётные" in message:
        return McpToolError("auth_error", "Локальный коннектор не смог авторизоваться в Garmin")
    if "limit" in message:
        return McpToolError("invalid_limit", "Garmin MCP отклонил размер страницы limit")
    return McpToolError("tool_error", "Garmin MCP вернул ошибку инструмента")


class GarminMcpStdioClient:
    def __init__(
        self,
        command: Sequence[str],
        *,
        timeout: float = 10.0,
        env: Mapping[str, str] | None = None,
    ) -> None:
        if not command:
            raise ValueError("command не должен быть пустым")
        self._command = list(command)
        self._timeout = timeout
        self._env = dict(env) if env is not None else None
        self._process: subprocess.Popen[bytes] | None = None
        self._incoming: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._next_id = 0
        self.server_info: dict[str, Any] = {}
        self.protocol_version: str | None = None

    def __enter__(self) -> "GarminMcpStdioClient":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def start(self) -> None:
        if self._process is not None:
            raise McpProtocolError("Клиент уже запущен")
        try:
            try:
                process = subprocess.Popen(
                    self._command,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=self._env,
                    bufsize=0,
                )
            except OSError as exc:
                raise McpProtocolError("Не удалось запустить процесс Garmin MCP") from exc
            self._process = process
            threading.Thread(target=self._read_stdout, args=(process,), daemon=True).start()
            threading.Thread(target=self._drain_stderr, args=(process,), daemon=True).start()
            self._initialize()
        except BaseException:
            self.close()
            raise

    def _read_stdout(self, process: subprocess.Popen[bytes]) -> None:
        assert process.stdout is not None
        try:
            for line in process.stdout:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    message = json.loads(stripped.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if isinstance(message, dict):
                    self._incoming.put(message)
        except ValueError:
            pass
        finally:
            self._incoming.put(None)

    def _drain_stderr(self, process: subprocess.Popen[bytes]) -> None:
        assert process.stderr is not None
        try:
            while process.stderr.read(4096):
                pass
        except ValueError:
            pass

    def _send(self, payload: Mapping[str, Any]) -> None:
        if self._process is None or self._process.stdin is None:
            raise McpProtocolError("Процесс Garmin MCP не запущен")
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        try:
            self._process.stdin.write(data)
            self._process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise McpProtocolError("Канал записи в Garmin MCP закрыт") from exc

    def _request(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": dict(params)})
        while True:
            try:
                message = self._incoming.get(timeout=self._timeout)
            except queue.Empty as exc:
                raise McpTimeoutError(f"Таймаут ответа Garmin MCP на {method}") from exc
            if message is None:
                raise McpProtocolError("Garmin MCP завершил stdout до ответа")
            if message.get("id") != request_id:
                continue
            if "error" in message:
                raise McpProtocolError(f"Ошибка протокола MCP в {method}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise McpProtocolError(f"Некорректный result в ответе {method}")
            return result

    def _initialize(self) -> None:
        result = self._request(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "runpilot-integrations", "version": "0.1.0"},
            },
        )
        server_info = result.get("serverInfo")
        self.server_info = dict(server_info) if isinstance(server_info, Mapping) else {}
        version = result.get("protocolVersion")
        self.protocol_version = version if isinstance(version, str) else None
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def list_tools(self) -> list[dict[str, Any]]:
        result = self._request("tools/list", {})
        tools = result.get("tools")
        if not isinstance(tools, list):
            raise McpProtocolError("tools/list не вернул список инструментов")
        return [dict(tool) for tool in tools if isinstance(tool, Mapping)]

    def get_activities(self, start: int, limit: int) -> list[Mapping[str, Any]]:
        if isinstance(start, bool) or not isinstance(start, int) or start < 0:
            raise ValueError("start должен быть неотрицательным целым")
        if isinstance(limit, bool) or not isinstance(limit, int) or not (MIN_LIMIT <= limit <= MAX_LIMIT):
            raise ValueError("limit должен быть в диапазоне 1–50")
        result = self._request(
            "tools/call",
            {"name": "get_activities", "arguments": {"start": start, "limit": limit}},
        )
        if result.get("isError") is True:
            structured = result.get("structuredContent")
            payload = structured if isinstance(structured, Mapping) else result
            raise _classify_tool_error(payload)

        structured = result.get("structuredContent")
        activities: Any = None
        if isinstance(structured, Mapping):
            activities = structured.get("activities")
        if activities is None:
            content = result.get("content")
            if isinstance(content, list):
                for item in content:
                    if isinstance(item, Mapping) and item.get("type") == "text" and isinstance(item.get("text"), str):
                        try:
                            fallback = json.loads(item["text"])
                        except json.JSONDecodeError:
                            continue
                        if isinstance(fallback, Mapping):
                            activities = fallback.get("activities")
                            break
        if not isinstance(activities, list):
            raise McpProtocolError("Ответ get_activities не содержит список activities")
        return activities

    def close(self) -> None:
        process = self._process
        if process is None:
            return
        self._process = None
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                process.terminate()
            except OSError:
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except OSError:
                    pass
                process.wait(timeout=2)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
