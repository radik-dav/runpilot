"""Ответ расчёта на входе каждой фикстуры контракта полностью совпадает с expected.body."""

import json
import unittest
from pathlib import Path

from packages.activities.weeks import compare_weeks

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "docs" / "contracts" / "fixtures" / "weeks"


class ContractFixtureTests(unittest.TestCase):
    def test_every_success_fixture_is_reproduced(self):
        paths = sorted(FIXTURES_DIR.glob("*.json"))
        self.assertTrue(paths, f"Фикстуры не найдены в {FIXTURES_DIR}")
        for path in paths:
            with self.subTest(fixture=path.stem):
                fixture = json.loads(path.read_text(encoding="utf-8"))
                body = compare_weeks(**fixture["request"], **fixture["input"])
                expected = fixture["expected"]["body"]
                self.assertEqual(body, expected)
                # Строгая сверка типов: целые метрики не должны становиться дробными.
                self.assertEqual(json.dumps(body, sort_keys=True), json.dumps(expected, sort_keys=True))


