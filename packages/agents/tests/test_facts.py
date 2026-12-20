"""Каталог фактов совпадает со словарём evals/facts.py и evidence контракта на всех фикстурах."""

import json
import unittest
from pathlib import Path

from evals.facts import VOCABULARY as EVALS_VOCABULARY, fact_value, true_links

from packages.agents.facts import VOCABULARY, build_catalog

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "docs" / "contracts" / "fixtures" / "weeks"


def load_body(name: str) -> dict:
    fixture = json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))
    return fixture["expected"]["body"]


def is_dynamics_key(key: str) -> bool:
    return key in ("change_m", "change_percent") or key.endswith("_delta_m")


class BuildCatalogTests(unittest.TestCase):
    def test_vocabulary_matches_evals(self):
        self.assertEqual(tuple(VOCABULARY), tuple(EVALS_VOCABULARY))

    def test_catalog_matches_evals_on_every_fixture(self):
        for path in sorted(FIXTURES_DIR.glob("*.json")):
            with self.subTest(fixture=path.stem):
                body = json.loads(path.read_text(encoding="utf-8"))["expected"]["body"]
                catalog = build_catalog(body)
                dynamics = body["comparison"]["dynamics_available"]
                for key in VOCABULARY:
                    expected = fact_value(key, body)
                    if is_dynamics_key(key) and not dynamics:
                        self.assertNotIn(key, catalog.facts)
                    elif expected is None:
                        self.assertNotIn(key, catalog.facts)
                    else:
                        self.assertIn(key, catalog.facts)
                        self.assertEqual(catalog.facts[key], expected)
                for key in VOCABULARY:
                    truth = true_links(key, body)
                    if truth:
                        self.assertIn(key, catalog.evidence)
                        self.assertEqual(catalog.evidence[key], truth)
                    else:
                        self.assertNotIn(key, catalog.evidence)
                own = {
                    activity["id"]
                    for period in ("current", "previous")
                    for activity in body["weeks"][period]["activities"]
                }
                self.assertEqual(set(catalog.own_activity_ids), own)
                self.assertEqual(catalog.source, body["source"])
                self.assertEqual(catalog.dynamics_available, dynamics)

    def test_growth_catalog_has_expected_facts(self):
        catalog = build_catalog(load_body("run-growth"))
        self.assertEqual(catalog.facts["current_m"], 36000)
        self.assertEqual(catalog.facts["previous_m"], 31000)
        self.assertEqual(catalog.facts["change_m"], 5000)
        self.assertEqual(catalog.facts["sunday_delta_m"], 2000)
        self.assertEqual(catalog.evidence["sunday_delta_m"], ["demo:previous:7", "demo:current:7"])

    def test_zero_base_hides_percent(self):
        catalog = build_catalog(load_body("zero-base"))
        self.assertNotIn("change_percent", catalog.facts)
        self.assertIn("change_m", catalog.facts)
        self.assertEqual(catalog.facts["previous_m"], 0)
        self.assertNotIn("previous_m", catalog.evidence)  # previous.total_m — пустой список

    def test_incomplete_coverage_hides_dynamics(self):
        catalog = build_catalog(load_body("incomplete-coverage"))
        self.assertNotIn("change_m", catalog.facts)
        self.assertNotIn("change_percent", catalog.facts)
        for key in catalog.facts:
            self.assertFalse(key.endswith("_delta_m"), key)
        self.assertEqual(catalog.facts["unavailable_reasons"], ["incomplete_coverage"])
        self.assertEqual(catalog.facts["current_missing_days"], ["2026-10-21"])
        self.assertEqual(catalog.facts["current_partial_days"], ["2026-10-24"])
        self.assertIn("previous_m", catalog.facts)  # предыдущая неделя полная
