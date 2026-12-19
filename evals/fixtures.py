"""Доступ к фикстурам контракта #1 (только чтение)."""

import json
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_PREFIX = "docs/contracts/fixtures/"
CONSUMER = "RP-05"


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AssertionError(f"Ошибка парсинга JSON {path}: {exc}") from exc


@lru_cache(maxsize=None)
def load_fixture(rel_path: str) -> dict:
    path = REPO_ROOT / rel_path
    if not rel_path.startswith(FIXTURES_PREFIX) or not path.is_file():
        raise FileNotFoundError(f"Фикстура контракта не найдена: {rel_path}")
    return load_json(path)


def fixture_body(fixture: dict) -> dict | None:
    """Тело успешного ответа 200; None для фикстур ошибок."""
    expected = fixture.get("expected", {})
    return expected.get("body") if expected.get("status") == 200 else None


def resolve_pointer(document, pointer: str):
    """JSON Pointer (RFC 6901) внутри документа."""
    if not pointer.startswith("/"):
        raise AssertionError(f"Ожидался JSON Pointer, получено {pointer!r}")
    node = document
    for part in pointer[1:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list):
            node = node[int(part)]
        elif isinstance(node, dict) and part in node:
            node = node[part]
        else:
            raise AssertionError(f"JSON Pointer {pointer!r} не разрешается в документе")
    return node
