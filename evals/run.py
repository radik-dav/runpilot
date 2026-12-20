"""Команда `python -m evals.run`: прогон 20 примеров против оркестратора и HTTP API (RP-22).

Прогоняет `RunOrchestrator` для всех 20 примеров и API-цели против живого сервера uvicorn,
печатает сводку по каждому примеру и итог `evals.score.release_report`. Возвращает 0, если
выполнены все цели `release_targets.json` и API-цели без нарушений, иначе ненулевой код.
"""

import json
import socket
import sys
import threading
import time
from contextlib import AbstractContextManager

import uvicorn

from . import adapter, score, validate


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _wait_for_port(port: int, failures: list, deadline: float) -> None:
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            if failures or time.monotonic() > deadline:
                raise AssertionError(f"Сервер оценок не запустился: {failures}") from None
            time.sleep(0.05)


class ApiServer(AbstractContextManager):
    """Живой uvicorn для API-целей: демо-фикстуры и хранилище PostgreSQL в одном процессе.

    Сервер слушает 127.0.0.1 на свободном порту в отдельном потоке. Источник `garmin`
    без сохранённого снимка возвращает 503 `source_unavailable` только при наличии хранилища,
    поэтому при недоступной PostgreSQL API-цели пропускаются, а оркестратор работает всегда.
    """

    def __init__(self) -> None:
        self.base_url: str | None = None
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._database = None

    def __enter__(self) -> "ApiServer":
        from apps.api.main import create_app
        from packages.agents.orchestrator import RunOrchestrator, default_weeks_provider
        from packages.storage.repository import Repository
        from packages.storage.run_store import InMemoryRunStore
        from packages.storage.tests.support import TestDatabase, database_status

        repo = None
        available, _reason = database_status()
        if available:
            try:
                self._database = TestDatabase()
                repo = Repository(self._database.url)
            except Exception:
                if self._database is not None:
                    self._database.close()
                    self._database = None
                repo = None

        store = InMemoryRunStore()
        orchestrator = RunOrchestrator(store, weeks_provider=default_weeks_provider(repo))
        app = create_app(repository=repo, run_store=store, orchestrator=orchestrator)

        port = _free_port()
        self.base_url = f"http://127.0.0.1:{port}"
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
        self._server = uvicorn.Server(config)
        failures: list[BaseException] = []

        def serve() -> None:
            try:
                self._server.run()
            except BaseException as error:  # noqa: BLE001 — сбой потока падает с прогоном
                failures.append(error)

        self._thread = threading.Thread(target=serve, daemon=True)
        self._thread.start()
        _wait_for_port(port, failures, time.monotonic() + 15)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=10)
        if self._database is not None:
            self._database.close()
            self._database = None


def _api_targets(cases: list[dict]) -> tuple[list[dict], list[str]]:
    """Примеры с целью api и причины пропуска остальных.

    Импорт (07) проверяется только на уровне оркестратора: результаты импортов не отдаёт API.
    Демо-источник отдаёт только профиль `demo-user`, поэтому смена часового пояса (06) с
    профилем `demo-traveler` на живом сервере не воспроизводится и проверяется оркестратором.
    """
    targets: list[dict] = []
    skipped: list[str] = []
    for case in cases:
        if "api" not in case["targets"]:
            continue
        if case["input"]["data"]["kind"] == "import":
            skipped.append(f"{case['id']} (результаты импортов не отдаёт API)")
            continue
        profile = case["input"]["profile"]
        if case["input"]["request"].get("source") == "demo" and profile["id"] != "demo-user":
            skipped.append(f"{case['id']} (демо-источник отдаёт только demo-user)")
            continue
        targets.append(case)
    return targets, skipped


def _run_orchestrator(cases: list[dict]) -> list[dict]:
    results = []
    for case in cases:
        record, follow_up = adapter.orchestrator_record(case)
        results.append(score.score_case(case, record, follow_up))
    return results


def _run_api(cases: list[dict], base_url: str) -> list[dict]:
    results = []
    for case in cases:
        results.append(score.score_case(case, adapter.api_record(case, base_url)))
    return results


def _print_case(case: dict, result: dict, *, prefix: str = "run") -> bool:
    violations = result["violations"]
    codes = ", ".join(sorted({violation["code"] for violation in violations})) if violations else "-"
    mark = "OK" if not violations else "FAIL"
    print(f"[{mark}] {prefix}:{case['id']} — нарушения: {codes}")
    return not violations


def main() -> int:
    data = validate.read_dataset()
    cases = [case for _, case in data["cases"]]
    targets = data["targets"]

    orchestrator_results = _run_orchestrator(cases)
    ok = True
    for case, result in zip(cases, orchestrator_results, strict=True):
        ok &= _print_case(case, result)

    api_skipped = False
    with ApiServer() as server:
        api_cases, skipped_reasons = _api_targets(cases)
        for reason in skipped_reasons:
            print(f"[SKIP] api:{reason}")
        if server.base_url is None:
            print("[SKIP] API-цели: PostgreSQL недоступна, сервер не запущен", file=sys.stderr)
            api_skipped = True
        else:
            api_results = _run_api(api_cases, server.base_url)
            for case, result in zip(api_cases, api_results, strict=True):
                ok &= _print_case(case, result, prefix="api")

    report = score.release_report(orchestrator_results, targets)
    print("\nИтоги целей выпуска:")
    for gate_id, gate in report["gates"].items():
        print(f"  {gate_id}: {gate['actual']} (цель {gate['target']}) — {'OK' if gate['passed'] else 'FAIL'}")
    metrics = report["metrics"]
    print(
        "  метрики: "
        f"шаблонных ответов {metrics['template_share']['all']} "
        f"(ожидаемых {metrics['template_share']['expected']}, неожиданных {metrics['template_share']['unexpected']}); "
        f"p95 {metrics['p95_latency_s']}с; стоимость {metrics['cost']}"
    )

    if not report["passed"] or not ok or api_skipped:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
