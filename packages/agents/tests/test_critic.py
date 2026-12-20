"""Critic принимает эталонные планы и отклоняет испорченные."""

import json
import unittest
from pathlib import Path

from packages.agents.critic import check_plan
from packages.agents.facts import build_catalog

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "docs" / "contracts" / "fixtures" / "weeks"


def load_body(name: str) -> dict:
    fixture = json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))
    return fixture["expected"]["body"]


class CriticTests(unittest.TestCase):
    def test_accepts_reference_growth_plan(self):
        catalog = build_catalog(load_body("run-growth"))
        plan = {
            "template": "increase",
            "fact_keys": ["current_m", "previous_m", "change_m", "sunday_delta_m"],
            "evidence": {"sunday_delta_m": ["demo:previous:7", "demo:current:7"]},
        }
        self.assertEqual(check_plan(plan, catalog, expected_source="demo"), [])

    def test_rejects_saturday_link(self):
        catalog = build_catalog(load_body("run-growth"))
        plan = {
            "template": "increase",
            "fact_keys": ["current_m", "previous_m", "change_m", "sunday_delta_m"],
            "evidence": {"sunday_delta_m": ["demo:previous:7", "demo:current:6"]},
        }
        self.assertIn("evidence_mismatch", check_plan(plan, catalog, expected_source="demo"))

    def test_rejects_wrong_direction(self):
        catalog = build_catalog(load_body("run-growth"))
        plan = {"template": "decrease", "fact_keys": ["current_m", "previous_m", "change_m"]}
        self.assertIn("wrong_direction", check_plan(plan, catalog, expected_source="demo"))

    def test_rejects_unknown_key(self):
        catalog = build_catalog(load_body("run-growth"))
        plan = {
            "template": "increase",
            "fact_keys": ["current_m", "previous_m", "change_m", "hallucinated_m"],
        }
        self.assertIn("unknown_fact_key", check_plan(plan, catalog, expected_source="demo"))

    def test_rejects_percent_at_zero_base(self):
        catalog = build_catalog(load_body("zero-base"))
        plan = {
            "template": "increase",
            "fact_keys": ["current_m", "previous_m", "change_m", "change_percent"],
        }
        self.assertIn("zero_base_percent", check_plan(plan, catalog, expected_source="demo"))

    def test_rejects_foreign_link(self):
        catalog = build_catalog(load_body("run-growth"))
        plan = {
            "template": "increase",
            "fact_keys": ["current_m", "previous_m", "change_m", "sunday_delta_m"],
            "evidence": {"sunday_delta_m": ["demo:previous:7", "demo:current:7", "garmin:1"]},
        }
        self.assertIn("foreign_link", check_plan(plan, catalog, expected_source="demo"))

    def test_rejects_missing_required_fact(self):
        catalog = build_catalog(load_body("run-growth"))
        plan = {"template": "increase", "fact_keys": ["current_m", "previous_m"]}
        self.assertIn("missing_required_fact", check_plan(plan, catalog, expected_source="demo"))
