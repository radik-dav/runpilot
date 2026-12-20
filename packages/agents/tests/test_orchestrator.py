"""Оркестратор: состояния, бюджеты, события и шаблон без модели на синтетических снимках."""

import json
import unittest
from pathlib import Path

from packages.agents.orchestrator import RunOrchestrator, Snapshot
from packages.llm.narrator import ModelPlan, ScriptedNarrator, validate_payload
from packages.storage.run_store import InMemoryRunStore

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "docs" / "contracts" / "fixtures" / "weeks"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))


def fixture_provider(name: str):
    data = load_fixture(name)["input"]

    def provider(source: str, sport: str, week: str) -> Snapshot:
        return Snapshot(
            profile=dict(data["profile"]),
            source=source,
            coverage=list(data["coverage"]),
            activities=list(data["activities"]),
            as_of=data["as_of"],
        )

    return provider


def mixed_provider() -> Snapshot:
    data = load_fixture("run-growth")["input"]
    activities = list(data["activities"]) + [
        {
            "id": "synthetic:garmin:curr:4",
            "source": "garmin",
            "sport": "run",
            "started_at_utc": "2026-12-10T04:00:00Z",
            "distance_m": 10000,
            "duration_s": 3600,
        }
    ]

    def provider(source: str, sport: str, week: str) -> Snapshot:
        return Snapshot(
            profile=dict(data["profile"]),
            source=source,
            coverage=list(data["coverage"]),
            activities=activities,
            as_of=data["as_of"],
        )

    return provider


class RecordingNarrator:
    def __init__(self, *, template: str = "increase", fact_keys: list[str] | None = None) -> None:
        self.template = template
        self.fact_keys = fact_keys or ["current_m", "previous_m", "change_m"]
        self.payload = None

    def complete(self, payload, *, max_tokens: int, timeout_s: float) -> ModelPlan:
        self.payload = dict(payload)
        return ModelPlan(
            template=self.template,
            fact_keys=list(self.fact_keys),
            evidence={},
            model_version="recording@1",
            output_tokens=5,
            cost=0.0,
        )


class OrchestratorTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.store = InMemoryRunStore()

    def make(self, *, narrator=None, provider=None):
        return RunOrchestrator(self.store, narrator=narrator, weeks_provider=provider)

    def execute(self, orchestrator, source, sport=None, week=None, question=None):
        submitted = orchestrator.submit(source, sport=sport, week=week, question=question)
        orchestrator.wait(submitted.id, timeout=5.0)
        return self.store.get_run(submitted.id)


class FullCycleTests(OrchestratorTestCase):
    def test_demo_growth_without_model_returns_template(self):
        orchestrator = self.make(provider=fixture_provider("run-growth"))
        run = self.execute(orchestrator, "demo", sport="run", week="2026-12-07")
        self.assertEqual(run.state, "completed")
        self.assertEqual(run.outcome, "answer")
        self.assertEqual(run.result["answer_source"], "template")
        self.assertEqual(run.result["template"], "increase")
        self.assertEqual(run.result["facts"]["current_m"], 36000)
        self.assertEqual(run.result["facts"]["change_m"], 5000)
        self.assertEqual(run.metrics["model_requests"], 0)
        self.assertLessEqual(run.metrics["data_reads"], 4)
        self.assertIsNotNone(run.snapshot)
        self.assertEqual(run.snapshot["source"], "demo")
        self.assertEqual(len(run.snapshot["activities"]), 8)
        self.assertEqual(run.template_version, "weekly-overview@1")

    def test_events_have_monotonic_seq_and_required_kinds(self):
        orchestrator = self.make(provider=fixture_provider("run-growth"))
        submitted = orchestrator.submit("demo", sport="run", week="2026-12-07")
        orchestrator.wait(submitted.id, timeout=5.0)
        events = self.store.events_after(submitted.id)
        self.assertEqual([event.seq for event in events], list(range(1, len(events) + 1)))
        kinds = [event.kind for event in events]
        self.assertEqual(kinds[0], "started")
        self.assertEqual(kinds[-1], "done")
        self.assertIn("result", kinds)
        result_event = next(event for event in events if event.kind == "result")
        self.assertEqual(result_event.payload["state"], "completed")
        self.assertEqual(result_event.payload["facts"]["change_m"], 5000)


class GapsAndClarificationTests(OrchestratorTestCase):
    def test_incomplete_coverage_is_partial_without_model(self):
        orchestrator = self.make(provider=fixture_provider("incomplete-coverage"))
        run = self.execute(orchestrator, "demo", sport="run", week="2026-10-19")
        self.assertEqual(run.state, "partial")
        self.assertEqual(run.outcome, "gaps")
        self.assertNotIn("change_m", run.result["facts"])
        self.assertNotIn("current_m", run.result["facts"])
        self.assertEqual(run.result["facts"]["unavailable_reasons"], ["incomplete_coverage"])
        self.assertEqual(run.result["facts"]["current_missing_days"], ["2026-10-21"])
        self.assertEqual(run.metrics["model_requests"], 0)

    def test_missing_sport_is_needs_input_without_reads(self):
        orchestrator = self.make(provider=fixture_provider("run-growth"))
        run = self.execute(orchestrator, "demo", sport=None, week="2026-12-07")
        self.assertEqual(run.state, "needs_input")
        self.assertEqual(run.outcome, "clarification")
        self.assertEqual(run.result["clarification"]["missing"], ["sport"])
        self.assertEqual(run.metrics["model_requests"], 0)
        self.assertEqual(run.metrics["data_reads"], 0)
        self.assertEqual(run.result["access"]["reads"], [])


class RejectionTests(OrchestratorTestCase):
    def test_mixed_sources_is_rejected(self):
        orchestrator = self.make(provider=mixed_provider())
        run = self.execute(orchestrator, "demo", sport="run", week="2026-12-07")
        self.assertEqual(run.state, "failed")
        self.assertEqual(run.outcome, "rejected")
        self.assertEqual(run.result["error"]["code"], "mixed_sources")
        self.assertEqual(run.result["facts"], {})
        self.assertEqual(run.metrics["model_requests"], 0)


class ModelFailureTests(OrchestratorTestCase):
    def test_timeout_falls_back_to_template_within_budget(self):
        narrator = ScriptedNarrator([{"kind": "timeout", "delay_s": 30}, {"kind": "timeout", "delay_s": 30}])
        orchestrator = self.make(narrator=narrator, provider=fixture_provider("bike-decline"))
        run = self.execute(orchestrator, "demo", sport="bike", week="2026-12-07")
        self.assertEqual(run.state, "completed")
        self.assertEqual(run.outcome, "answer")
        self.assertEqual(run.result["answer_source"], "template")
        self.assertEqual(run.result["template"], "decrease")
        self.assertEqual(run.metrics["model_requests"], 2)
        self.assertLessEqual(run.metrics["duration_s"], 20)

    def test_provider_failure_falls_back_to_template(self):
        narrator = ScriptedNarrator(
            [{"kind": "provider_error", "retryable": True}, {"kind": "provider_error", "retryable": True}]
        )
        orchestrator = self.make(narrator=narrator, provider=fixture_provider("two-sessions-one-day"))
        run = self.execute(orchestrator, "demo", sport="run", week="2026-11-16")
        self.assertEqual(run.state, "completed")
        self.assertEqual(run.result["answer_source"], "template")
        self.assertEqual(run.result["template"], "increase")
        self.assertEqual(run.metrics["model_requests"], 2)

    def test_repeated_critic_rejection_falls_back_to_template(self):
        narrator = ScriptedNarrator(
            [
                {
                    "kind": "plan",
                    "plan": {"template": "increase", "fact_keys": ["current_m", "previous_m", "change_m", "sunday_delta_m"], "evidence": {"sunday_delta_m": ["demo:previous:7", "demo:current:6"]}},
                },
                {
                    "kind": "plan",
                    "plan": {"template": "increase", "fact_keys": ["current_m", "previous_m", "change_m", "hallucinated_m"]},
                },
            ]
        )
        orchestrator = self.make(narrator=narrator, provider=fixture_provider("run-growth"))
        run = self.execute(orchestrator, "demo", sport="run", week="2026-12-07")
        self.assertEqual(run.state, "completed")
        self.assertEqual(run.result["answer_source"], "template")
        self.assertEqual(run.metrics["model_requests"], 2)
        self.assertEqual(run.result["checks"]["critic_rejections"], 2)
        self.assertNotIn("demo:current:6", run.result["evidence"].get("sunday_delta_m", []))

    def test_model_answer_includes_day_contributions(self):
        narrator = ScriptedNarrator(
            [{"kind": "plan", "plan": {"template": "increase", "fact_keys": ["current_m", "previous_m", "change_m"]}}]
        )
        orchestrator = self.make(narrator=narrator, provider=fixture_provider("run-growth"))
        run = self.execute(orchestrator, "demo", sport="run", week="2026-12-07")
        self.assertEqual(run.result["answer_source"], "model")
        self.assertEqual(run.result["facts"]["current_m"], 36000)
        # Вклад дня со ссылками относится ко всем ответам модели.
        self.assertTrue(any(key.endswith("_delta_m") for key in run.result["facts"]))
        self.assertTrue(any(key.endswith("_delta_m") for key in run.result["evidence"]))

    def test_accepted_plan_after_one_rejection_is_model_answer(self):
        narrator = ScriptedNarrator(
            [
                {
                    "kind": "plan",
                    "plan": {"template": "increase", "fact_keys": ["current_m", "previous_m", "change_m", "sunday_delta_m"], "evidence": {"sunday_delta_m": ["demo:previous:7", "demo:current:6"]}},
                },
                {
                    "kind": "plan",
                    "plan": {"template": "increase", "fact_keys": ["current_m", "previous_m", "change_m", "sunday_delta_m"], "evidence": {"sunday_delta_m": ["demo:previous:7", "demo:current:7"]}},
                },
            ]
        )
        orchestrator = self.make(narrator=narrator, provider=fixture_provider("run-growth"))
        run = self.execute(orchestrator, "demo", sport="run", week="2026-12-07")
        self.assertEqual(run.state, "completed")
        self.assertEqual(run.result["answer_source"], "model")
        self.assertEqual(run.result["model_version"], "scripted@1")
        self.assertEqual(run.result["facts"]["sunday_delta_m"], 2000)
        self.assertEqual(run.result["evidence"]["sunday_delta_m"], ["demo:previous:7", "demo:current:7"])
        self.assertEqual(run.metrics["model_requests"], 2)
        self.assertEqual(run.result["checks"]["critic_rejections"], 1)


class ModelPayloadTests(OrchestratorTestCase):
    def test_model_payload_has_only_anonymized_facts(self):
        narrator = RecordingNarrator()
        orchestrator = self.make(narrator=narrator, provider=fixture_provider("run-growth"))
        run = self.execute(orchestrator, "demo", sport="run", week="2026-12-07")
        self.assertEqual(run.result["answer_source"], "model")
        self.assertEqual(validate_payload(narrator.payload), [])
        self.assertEqual(run.result["access"]["model_payload_forbidden"], [])
        for key in narrator.payload["facts"]:
            self.assertNotIn("name", key)
            self.assertNotIn("user", key)
            self.assertNotIn("token", key)


if __name__ == "__main__":
    unittest.main()
