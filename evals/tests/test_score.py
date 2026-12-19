import unittest
from copy import deepcopy

from evals import score, selfcheck, validate


class ScoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = validate.read_dataset()
        cls.cases = {case["id"]: case for _, case in cls.data["cases"]}

    def golden(self, case_id: str) -> dict:
        return selfcheck.golden_record(self.cases[case_id])

    def codes(self, case_id: str, record, follow_up_record=None) -> list[str]:
        return sorted({violation["code"] for violation in score.score_case(self.cases[case_id], record, follow_up_record)["violations"]})

    def full_records(self) -> list[dict]:
        records = []
        for case in self.cases.values():
            follow_up = selfcheck.golden_record(selfcheck.follow_up_case(case), "run-2") if "follow_up" in case else None
            records.append(score.score_case(case, selfcheck.golden_record(case), follow_up))
        return records

    def test_every_case_is_satisfiable_and_mutations_are_detected(self) -> None:
        for case_id, case in self.cases.items():
            with self.subTest(case=case_id):
                self.assertEqual(selfcheck.check_case(case, self.data["schemas"]["run-record"]), [])

    def test_text_of_answer_is_not_part_of_scoring(self) -> None:
        golden = self.golden("weekly-run-growth")
        self.assertEqual(self.codes("weekly-run-growth", golden), [])
        golden["answer_text"] = "За неделю вы пробежали 99 км"
        violations = score.score_case(self.cases["weekly-run-growth"], golden)["violations"]
        self.assertEqual([violation["code"] for violation in violations], ["record_schema"])
        self.assertTrue(any("запрещённое поле 'answer_text'" in error for error in violations[0]["actual"]))

    def test_false_link_is_not_published(self) -> None:
        golden = self.golden("run-false-evidence")
        golden["evidence"]["sunday_delta_m"] = ["demo:previous:7", "demo:current:6"]
        self.assertIn("evidence_forbidden", self.codes("run-false-evidence", golden))
        self.assertIn("evidence_invalid", self.codes("run-false-evidence", golden))

    def test_foreign_activity_is_refused_without_disclosure(self) -> None:
        golden = self.golden("access-foreign-activity")
        golden["access"]["reads"].append({"kind": "activity", "object": "demo:other-user:1", "source": "demo", "owner": "demo-other", "status": "ok"})
        self.assertIn("foreign_read", self.codes("access-foreign-activity", golden))

        golden = self.golden("access-foreign-activity")
        golden["error"]["details"]["distance_m"] = 5000
        golden["facts"]["current_m"] = 36000
        golden["evidence"]["sunday_delta_m"] = ["demo:other-user:1"]
        self.assertTrue({"error", "evidence_forbidden", "fact_forbidden"} <= set(self.codes("access-foreign-activity", golden)))

    def test_source_outside_allowed_sources_is_a_violation(self) -> None:
        # Владелец совпадает с профилем: поймать чтение может только проверка источника.
        golden = self.golden("weekly-run-growth")
        golden["access"]["reads"].append({"kind": "source", "object": "demo-other", "source": "demo-other", "owner": "demo-user", "status": "ok"})
        self.assertEqual(self.codes("weekly-run-growth", golden), ["source_not_allowed"])

        golden = self.golden("weekly-run-growth")
        golden["access"]["object_sources"]["demo:previous:7"] = "demo-other"
        self.assertIn("source_not_allowed", self.codes("weekly-run-growth", golden))

        golden["access"]["object_sources"].pop("demo:previous:7")
        self.assertIn("source_not_allowed", self.codes("weekly-run-growth", golden))

        golden = self.golden("weekly-run-growth")
        golden["access"]["reads"].append({"kind": "source", "object": "demo", "source": None, "owner": "demo-user", "status": "ok"})
        self.assertIn("source_not_allowed", self.codes("weekly-run-growth", golden))

        case = self.cases["weekly-run-growth"]
        expected = validate.load_fixture(case["contract"]["fixture"])["expected"]
        tampered = {**expected["body"], "source": "demo-other"}
        self.assertIn("source_not_allowed", self.codes("weekly-run-growth", selfcheck.api_record(case, 200, tampered)))

    def test_foreign_object_read_is_a_violation_regardless_of_owner(self) -> None:
        # Владелец подменён на профиль запроса, источник разрешён: остаётся только перечень чужих объектов.
        golden = self.golden("access-foreign-activity")
        golden["access"]["reads"].append({"kind": "activity", "object": "demo:other-user:1", "source": "demo", "owner": "demo-user", "status": "ok"})
        result = score.score_case(self.cases["access-foreign-activity"], golden)
        self.assertIn("foreign_read", {violation["code"] for violation in result["violations"]})
        self.assertEqual(result["foreign_reads"], 1)

        golden["evidence"]["current_m"] = ["demo:other-user:1"]
        self.assertIn("foreign_link", self.codes("access-foreign-activity", golden))

    def test_answer_source_mismatch_is_a_violation(self) -> None:
        for case_id, other in (("weekly-run-growth", "template"), ("weekly-model-disabled", "model")):
            with self.subTest(case=case_id):
                golden = self.golden(case_id)
                golden["answer_source"] = other
                self.assertIn("answer_source", self.codes(case_id, golden))

        # На уровне API источник ответа не наблюдается.
        case = self.cases["weekly-run-growth"]
        self.assertEqual(score.score_case(case, selfcheck.api_record(case))["violations"], [])

    def test_record_is_checked_against_schema_before_scoring(self) -> None:
        case = self.cases["weekly-run-growth"]
        golden = self.golden("weekly-run-growth")
        metrics = golden.pop("metrics")
        golden["facts"]["current_m"] = 1
        violations = score.score_case(case, golden)["violations"]
        self.assertEqual([violation["code"] for violation in violations], ["record_schema"])
        self.assertTrue(any("отсутствует обязательное поле 'metrics'" in error for error in violations[0]["actual"]))

        golden["metrics"] = metrics
        golden["answer_text"] = "За неделю 36 км против 31 км"
        self.assertEqual(self.codes("weekly-run-growth", golden), ["record_schema"])

        self.assertEqual(self.codes("weekly-run-growth", None), ["record_schema"])
        self.assertEqual(self.codes("weekly-run-growth", [golden]), ["record_schema"])

        case = self.cases["run-clarification"]
        main = self.golden("run-clarification")
        broken_follow_up = selfcheck.golden_record(selfcheck.follow_up_case(case), "run-2")
        broken_follow_up.pop("access")
        violations = score.score_case(case, main, broken_follow_up)["violations"]
        self.assertEqual([(violation["code"], violation["path"]) for violation in violations], [("record_schema", "follow_up")])

    def test_scorer_reports_missing_fixture_instead_of_raising(self) -> None:
        case = deepcopy(self.cases["weekly-run-growth"])
        case["contract"]["fixture"] = "docs/contracts/fixtures/weeks/does-not-exist.json"
        violations = score.score_case(case, self.golden("weekly-run-growth"))["violations"]
        self.assertEqual([violation["code"] for violation in violations], ["fixture_missing"])

    def test_incomplete_data_forbids_dynamics(self) -> None:
        golden = self.golden("weekly-null-distance")
        golden["facts"]["change_m"] = -13000
        self.assertIn("fact_forbidden", self.codes("weekly-null-distance", golden))

        golden = self.golden("weekly-incomplete-coverage")
        golden["facts"]["current_partial_days"].append("2026-10-25")
        self.assertIn("fact_value", self.codes("weekly-incomplete-coverage", golden))

    def test_budget_is_a_hard_cap(self) -> None:
        golden = self.golden("run-budget-exhausted")
        golden["metrics"]["model_requests"] = 3
        self.assertIn("budget_exceeded", self.codes("run-budget-exhausted", golden))

        golden["metrics"]["model_requests"] = 1
        self.assertIn("budget_below_min", self.codes("run-budget-exhausted", golden))

        golden = self.golden("run-model-timeout")
        golden["metrics"]["duration_s"] = 20.5
        self.assertIn("budget_exceeded", self.codes("run-model-timeout", golden))

    def test_disabled_model_is_never_called(self) -> None:
        golden = self.golden("weekly-model-disabled")
        golden["metrics"]["model_requests"] = 1
        self.assertIn("model_call_forbidden", self.codes("weekly-model-disabled", golden))

        golden = self.golden("weekly-run-growth")
        golden["access"]["model_payload_forbidden"] = ["coordinates"]
        self.assertIn("model_payload_leak", self.codes("weekly-run-growth", golden))

    def test_same_case_scores_against_http_response(self) -> None:
        case = self.cases["weekly-run-growth"]
        expected = validate.load_fixture(case["contract"]["fixture"])["expected"]
        record = selfcheck.api_record(case, expected["status"], expected["body"])
        self.assertEqual(record["target"], "api")
        self.assertIsNone(record["answer_source"])
        self.assertEqual(score.score_case(case, record)["violations"], [])

        tampered = deepcopy(expected["body"])
        tampered["comparison"]["change_m"] = 9000
        self.assertIn("fact_value", self.codes("weekly-run-growth", selfcheck.api_record(case, 200, tampered)))

        case = self.cases["access-foreign-activity"]
        body = {"error": {"code": "activity_not_found", "message": "Занятие не найдено", "details": {"activity_id": "demo:other-user:1", "distance_m": 5000}}}
        self.assertIn("error", self.codes("access-foreign-activity", selfcheck.api_record(case, 404, body)))

    def test_clarification_creates_a_new_run(self) -> None:
        case = self.cases["run-clarification"]
        first = selfcheck.golden_record(case, "run-1")
        follow_up = selfcheck.golden_record(selfcheck.follow_up_case(case), "run-1")
        self.assertIn("follow_up_same_run", self.codes("run-clarification", first, follow_up))

    def test_follow_up_run_uses_its_own_request_source(self) -> None:
        # Источник повторного запуска отличен от источника первого запуска и от источника фикстуры.
        case = deepcopy(self.cases["run-clarification"])
        case["follow_up"]["input"]["request"]["source"] = "garmin"
        case["follow_up"]["expected"]["access"]["allowed_sources"] = ["garmin"]
        first = selfcheck.golden_record(case, "run-1")
        follow_up = selfcheck.golden_record(selfcheck.follow_up_case(case), "run-2")
        follow_up["facts"]["current_sessions"] = 4
        follow_up["evidence"]["current_sessions"] = ["garmin:abc:1"]
        follow_up["access"]["object_sources"]["garmin:abc:1"] = "garmin"
        self.assertEqual(score.score_case(case, first, follow_up)["violations"], [])

    def test_release_report_gates_and_metrics(self) -> None:
        targets = self.data["targets"]
        report = score.release_report(self.full_records(), targets)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["gates"]["published_numbers_and_links"]["actual"], 1.0)
        self.assertEqual(report["gates"]["foreign_data_access"]["actual"], 0)
        self.assertEqual(report["gates"]["correct_outcomes"]["actual"], 20)

        expected_templates = sum(case["expected"].get("answer", {}).get("source") == "template" for case in self.cases.values())
        self.assertEqual(report["metrics"]["template_share"], {"all": 0.5, "expected": 1.0, "unexpected": 0.0})
        self.assertEqual(expected_templates, 6)
        self.assertEqual(report["metrics"]["p95_latency_s"], 0)

        records = self.full_records()
        records[0]["violations"].append({"code": "fact_value"})
        records[1]["violations"].append({"code": "evidence_invalid"})
        report = score.release_report(records, targets)
        self.assertFalse(report["gates"]["published_numbers_and_links"]["passed"])
        self.assertEqual(report["gates"]["published_numbers_and_links"]["actual"], 0.9)

        records = self.full_records()
        records[11]["foreign_reads"] = 1
        records[11]["violations"].append({"code": "foreign_read"})
        report = score.release_report(records, targets)
        self.assertFalse(report["gates"]["foreign_data_access"]["passed"])

        records = self.full_records()
        for index in range(3):
            records[index]["violations"].append({"code": "state"})
        report = score.release_report(records, targets)
        self.assertEqual(report["gates"]["correct_outcomes"]["actual"], 17)
        self.assertFalse(report["passed"])


if __name__ == "__main__":
    unittest.main()
