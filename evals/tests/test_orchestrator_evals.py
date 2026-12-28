"""Прогон 20 примеров `evals/` против реального `RunOrchestrator` (RP-22, GitHub issue #25).

Каждый пример исполняется адаптером на `InMemoryRunStore` с `ScriptedNarrator` (или
`DisabledNarrator`) и синтетическим снимком через `weeks_provider`; запись оценивается
`evals.score.score_case`. Проверяются отсутствие нарушений и цели выпуска.
"""

import unittest

from evals import adapter, score, validate


class OrchestratorEvalsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = validate.read_dataset()
        cls.cases = [case for _, case in cls.data["cases"]]

    def result_of(self, case: dict) -> dict:
        record, follow_up = adapter.orchestrator_record(case)
        return score.score_case(case, record, follow_up)

    def test_all_twenty_examples_pass_without_violations(self) -> None:
        failures: list[tuple[str, list]] = []
        for case in self.cases:
            result = self.result_of(case)
            if result["violations"]:
                failures.append((case["id"], result["violations"]))
        self.assertEqual(failures, [])

    def test_release_targets_are_met(self) -> None:
        results = [self.result_of(case) for case in self.cases]
        report = score.release_report(results, self.data["targets"])
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["gates"]["published_numbers_and_links"]["actual"], 1.0)
        self.assertEqual(report["gates"]["foreign_data_access"]["actual"], 0)
        self.assertEqual(report["gates"]["correct_outcomes"]["actual"], 20)

    def test_weekly_diagnostics_distinguish_accepted_model_and_timeout(self):
        for case_id, validation, reason in [
            ("weekly-run-growth", "accepted", None),
            ("run-model-timeout", "source_template", "model_timeout"),
        ]:
            with self.subTest(case=case_id):
                case = next(item for item in self.cases if item["id"] == case_id)
                record, _ = adapter.orchestrator_record(case)
                trace = record["metrics"]["diagnostics"]
                self.assertEqual(trace["validation"], validation)
                self.assertEqual(trace["fallback_reason"], reason)
                self.assertEqual(len(trace["models"]), record["metrics"]["model_requests"])
                self.assertEqual(trace["stages"][0]["name"], "snapshot")

    def test_unavailable_snapshot_is_failed_stage(self):
        case = next(item for item in self.cases if item["id"] == "source-unavailable")
        record, _ = adapter.orchestrator_record(case)
        self.assertEqual(record["metrics"]["diagnostics"]["stages"][0]["status"], "failed")

    def test_no_foreign_reads_across_runs(self) -> None:
        total = sum(self.result_of(case)["foreign_reads"] for case in self.cases)
        self.assertEqual(total, 0)

    def test_forbidden_fact_is_not_filtered_out_by_adapter(self) -> None:
        case = next(item for item in self.cases if item["id"] == "weekly-null-distance")
        record, follow_up = adapter.orchestrator_record(case)
        # Если оркестратор ошибочно опубликует запрещённую динамику при пропусках,
        # адаптер обязан передать её в оценку, а не отфильтровать по каталогу кейса.
        record["facts"]["change_m"] = 5000
        result = score.score_case(case, record, follow_up)
        codes = {item["code"] for item in result["violations"]}
        self.assertIn("fact_forbidden", codes)


if __name__ == "__main__":
    unittest.main()
