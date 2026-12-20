"""Шаблонная сводка роста, снижения и нулевой базы корректна и не содержит запрещённых фактов."""

import json
import unittest
from pathlib import Path

from packages.activities.weeks import compare_weeks
from packages.agents.facts import build_catalog
from packages.agents.templates import render_template

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "docs" / "contracts" / "fixtures" / "weeks"


def load_body(name: str) -> dict:
    fixture = json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))
    return fixture["expected"]["body"]


def activity(activity_id: str, started_at_utc: str, distance_m: int, duration_s: int) -> dict:
    return {
        "id": activity_id,
        "source": "demo",
        "sport": "run",
        "started_at_utc": started_at_utc,
        "distance_m": distance_m,
        "duration_s": duration_s,
    }


def unchanged_body() -> dict:
    return compare_weeks(
        source="demo",
        sport="run",
        week="2026-12-07",
        profile={"user_id": "demo-user", "timezone": "Europe/Moscow"},
        as_of="2026-12-18T12:00:00Z",
        coverage=[
            {"from": "2026-11-30T00:00:00+03:00", "until": "2026-12-14T00:00:00+03:00", "status": "complete"}
        ],
        activities=[
            activity("demo:previous:1", "2026-12-01T05:00:00Z", 5000, 1800),
            activity("demo:current:1", "2026-12-08T04:00:00Z", 5000, 1800),
        ],
    )


class TemplateTests(unittest.TestCase):
    def test_growth_summary(self):
        catalog = build_catalog(load_body("run-growth"))
        answer = render_template(catalog, sport="run", week="2026-12-07")
        self.assertEqual(answer.template, "increase")
        self.assertEqual(answer.version, "weekly-overview@1")
        self.assertIn("пробежали 36 км", answer.text)
        self.assertIn("31 км", answer.text)
        self.assertIn("Прибавка составила 5 км", answer.text)
        self.assertNotIn("%", answer.text)
        self.assertEqual(answer.facts["current_m"], 36000)
        self.assertEqual(answer.facts["change_m"], 5000)
        # Итоги и вклады дней подтверждаются занятиями контракта.
        self.assertIn("current_m", answer.evidence)
        self.assertIn("previous_m", answer.evidence)
        self.assertIn("change_m", answer.evidence)
        for key, ids in answer.evidence.items():
            self.assertEqual(ids, catalog.evidence[key])

    def test_decline_summary(self):
        catalog = build_catalog(load_body("bike-decline"))
        answer = render_template(catalog, sport="bike", week="2026-12-07")
        self.assertEqual(answer.template, "decrease")
        self.assertIn("проехали 45 км", answer.text)
        self.assertIn("50 км", answer.text)
        self.assertIn("Снижение составило 5 км", answer.text)
        self.assertNotIn("%", answer.text)
        for key, ids in answer.evidence.items():
            self.assertEqual(ids, catalog.evidence[key])

    def test_zero_base_summary_has_no_percent(self):
        catalog = build_catalog(load_body("zero-base"))
        answer = render_template(catalog, sport="run", week="2026-11-30")
        self.assertEqual(answer.template, "increase")
        self.assertNotIn("change_percent", answer.facts)
        self.assertNotIn("%", answer.text)
        self.assertEqual(answer.facts["previous_m"], 0)
        for key, ids in answer.evidence.items():
            self.assertEqual(ids, catalog.evidence[key])

    def test_neutral_summary_when_unchanged(self):
        catalog = build_catalog(unchanged_body())
        answer = render_template(catalog, sport="run", week="2026-12-07")
        self.assertEqual(answer.template, "neutral")
        self.assertIn("пробежали 5 км", answer.text)
        self.assertIn("как и неделей ранее", answer.text)
        self.assertNotIn("%", answer.text)
        self.assertEqual(answer.facts["change_m"], 0)
        self.assertEqual(set(answer.evidence), {"current_m", "previous_m", "change_m"})
        for key, ids in answer.evidence.items():
            self.assertEqual(ids, catalog.evidence[key])
