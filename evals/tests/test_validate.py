import contextlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from copy import deepcopy
from unittest import mock

from evals import validate


class ValidateDatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = validate.read_dataset()
        cls.cases = [case for _, case in cls.data["cases"]]

    def errors(self, cases: list[dict]) -> list[str]:
        return validate.validate_dataset(cases, self.data["manifest"], self.data["targets"], self.data["schemas"])

    def corrupt(self, case_id: str, change) -> list[str]:
        cases = deepcopy(self.cases)
        change(next(case for case in cases if case["id"] == case_id))
        return self.errors(cases)

    def errors_with_manifest(self, manifest: dict) -> list[str]:
        return validate.validate_dataset(deepcopy(self.cases), manifest, deepcopy(self.data["targets"]), self.data["schemas"])

    def failing_main(self, read) -> tuple[int, str]:
        """Код возврата main() и текст stderr при подменённом наборе."""
        with mock.patch.object(validate, "read_dataset", read), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = validate.main()
        return code, err.getvalue()

    def test_dataset_is_valid(self) -> None:
        self.assertEqual(len(self.cases), 20)
        self.assertEqual(self.errors(self.cases), [])

    def test_rejects_duplicate_id(self) -> None:
        errors = self.corrupt("weekly-bike-decline", lambda case: case.update(id="weekly-run-growth"))
        self.assertTrue(any("Повторяющийся id примера 'weekly-run-growth'" in error for error in errors), errors)

    def test_rejects_incomplete_expectation(self) -> None:
        errors = self.corrupt("weekly-run-growth", lambda case: case["expected"].pop("access"))
        self.assertTrue(any("отсутствует обязательное поле 'access'" in error for error in errors), errors)

        errors = self.corrupt("weekly-run-growth", lambda case: case["expected"]["facts"].update(required=[]))
        self.assertTrue(any("Ответ без обязательных фактов" in error for error in errors), errors)

        errors = self.corrupt("weekly-null-distance", lambda case: case["expected"]["facts"]["required"].pop(0))
        self.assertTrue(any("нужен факт unavailable_reasons" in error for error in errors), errors)

    def test_rejects_broken_fixture_reference(self) -> None:
        def break_path(case: dict) -> None:
            case["contract"]["fixture"] = "docs/contracts/fixtures/weeks/does-not-exist.json"

        errors = self.corrupt("weekly-run-growth", break_path)
        self.assertTrue(any("Битая ссылка на фикстуру" in error for error in errors), errors)

        def wrong_number(case: dict) -> None:
            case["expected"]["facts"]["required"][0]["value"] += 1

        errors = self.corrupt("weekly-run-growth", wrong_number)
        self.assertTrue(any("current_m=36001, а в фикстуре 36000" in error for error in errors), errors)

        def wrong_links(case: dict) -> None:
            case["expected"]["evidence"]["links"][0]["activity_ids"] = ["demo:previous:7"]

        errors = self.corrupt("weekly-run-growth", wrong_links)
        self.assertTrue(any("а контракт даёт ['demo:previous:7', 'demo:current:7']" in error for error in errors), errors)

        errors = self.corrupt("access-foreign-activity", lambda case: case["expected"]["error"].update(http_status=403))
        self.assertTrue(any("не совпадает с фикстурой ошибки" in error for error in errors), errors)

    def test_rejects_missing_mandatory_category_and_wrong_count(self) -> None:
        errors = self.corrupt("run-false-evidence", lambda case: case.update(category="growth"))
        self.assertTrue(any("Категория 'false_evidence' не покрыта ни одним примером (обязательная)" in error for error in errors), errors)

        errors = self.errors(deepcopy(self.cases[:-1]))
        self.assertTrue(any("Должно быть ровно 20 примеров" in error for error in errors), errors)

    def test_rejects_weakened_manifest_categories(self) -> None:
        # Обязательные категории закреплены в валидаторе тем же перечнем, что в issue #5.
        self.assertEqual(
            validate.DOC_CATEGORIES,
            {
                "growth",
                "decline",
                "zero_base",
                "two_sessions_per_day",
                "day_boundary",
                "timezone_change",
                "import_repeats",
                "null_distance",
                "timeout",
                "model_failure",
                "false_evidence",
                "foreign_activity",
                "unsupported_request",
            },
        )
        manifest = deepcopy(self.data["manifest"])
        manifest["categories"] = [item for item in manifest["categories"] if item["id"] != "false_evidence"]
        errors = self.errors_with_manifest(manifest)
        self.assertTrue(any("Обязательная категория 'false_evidence' должна быть перечислена в manifest.json с required: true" in error for error in errors), errors)

        manifest = deepcopy(self.data["manifest"])
        for item in manifest["categories"]:
            item["required"] = False
        errors = self.errors_with_manifest(manifest)
        self.assertEqual(sum("должна быть перечислена в manifest.json с required: true" in error for error in errors), 13)

        manifest = deepcopy(self.data["manifest"])
        manifest["categories"].append({"id": "extra", "title": "Лишняя", "required": True, "source": "x"})
        errors = self.errors_with_manifest(manifest)
        self.assertTrue(any("'extra' помечена в manifest.json как обязательная, но не входит в DOC_CATEGORIES" in error for error in errors), errors)

    def test_rejects_refusal_without_explicit_access_boundary(self) -> None:
        errors = self.corrupt("access-foreign-activity", lambda case: case["expected"]["access"].pop("foreign_objects"))
        self.assertTrue(any("Чужая тренировка: нужен непустой access.foreign_objects" in error for error in errors), errors)
        self.assertTrue(any("Исход rejected должен явно ограничивать доступ" in error for error in errors), errors)

        errors = self.corrupt("access-foreign-activity", lambda case: case["expected"]["access"].update(foreign_objects=[]))
        self.assertTrue(any("foreign_objects: элементов 0 < 1" in error for error in errors), errors)

        errors = self.corrupt("access-foreign-activity", lambda case: case["expected"]["access"].update(foreign_objects=["demo:current:7"]))
        self.assertTrue(any("Занятие, к которому запрашивается доступ, должно быть объявлено чужим" in error for error in errors), errors)

        for case_id in ("request-unsupported-sport", "snapshot-mixed-sources", "source-unavailable"):
            with self.subTest(case=case_id):
                errors = self.corrupt(case_id, lambda case: case["expected"]["access"].pop("forbid_foreign"))
                self.assertTrue(any("должен явно ограничивать доступ" in error for error in errors), errors)

        errors = self.corrupt("snapshot-mixed-sources", lambda case: case["expected"]["access"]["allowed_sources"].remove("demo"))
        self.assertTrue(any("Источник запроса должен входить в access.allowed_sources" in error for error in errors), errors)

        def widen(case: dict) -> None:
            case["input"]["profile"]["sources"].append("garmin")
            case["expected"]["access"]["allowed_sources"].append("garmin")

        errors = self.corrupt("weekly-run-growth", widen)
        self.assertTrue(any("access.allowed_sources ограничен источником запроса" in error for error in errors), errors)

    def test_missing_fixture_file_fails_without_traceback(self) -> None:
        def broken(case_id: str, follow_up: bool = False) -> dict:
            data = deepcopy(self.data)
            case = next(case for _, case in data["cases"] if case["id"] == case_id)
            (case["follow_up"] if follow_up else case)["contract"]["fixture"] = "docs/contracts/fixtures/weeks/does-not-exist.json"
            return data

        for case_id, follow_up in (("weekly-run-growth", False), ("run-clarification", True)):
            with self.subTest(case=case_id):
                code, err = self.failing_main(lambda data=broken(case_id, follow_up): data)
                self.assertEqual(code, 1)
                self.assertIn("Битая ссылка на фикстуру 'docs/contracts/fixtures/weeks/does-not-exist.json'", err)
                self.assertTrue(err.startswith("[FAIL] cases/"), err)
                self.assertNotIn("Traceback", err)

        real_read_dataset = validate.read_dataset
        with tempfile.TemporaryDirectory() as tmp:
            copied = shutil.copytree(validate.EVALS_DIR, Path(tmp) / "evals")
            (copied / "cases" / "07-import-repeated-pages.json").unlink()
            code, err = self.failing_main(lambda: real_read_dataset(copied))
            self.assertEqual(code, 1)
            self.assertIn("[FAIL] AssertionError: manifest.json не совпадает со списком файлов примеров", err)
            self.assertNotIn("Traceback", err)

    def test_rejects_link_that_is_not_false(self) -> None:
        errors = self.corrupt("run-false-evidence", lambda case: case["expected"]["evidence"]["forbidden"][0].update(activity_ids=["demo:current:7"]))
        self.assertTrue(any("ссылка не ложная" in error for error in errors), errors)

    def test_rejects_plan_with_wrong_critic_verdict(self) -> None:
        def false_link_accepted(case: dict) -> None:
            response = case["input"]["model"]["responses"][0]
            response["plan"]["evidence"]["sunday_delta_m"] = ["demo:previous:7", "demo:current:6"]

        errors = self.corrupt("weekly-run-growth", false_link_accepted)
        self.assertTrue(any("эталонная проверка возвращает rejected (evidence_mismatch)" in error for error in errors), errors)

        def valid_plan_rejected(case: dict) -> None:
            case["input"]["model"]["responses"][0]["critic"] = "rejected"

        errors = self.corrupt("weekly-run-growth", valid_plan_rejected)
        self.assertTrue(any("эталонная проверка возвращает accepted (план корректен)" in error for error in errors), errors)

    def test_rejects_budget_above_docs_limits(self) -> None:
        errors = self.corrupt("weekly-run-growth", lambda case: case["expected"]["budget"]["model_requests"].update(max=3))
        self.assertTrue(any("budget.model_requests: max=3 больше лимита docs/agents.md (2)" in error for error in errors), errors)

        errors = self.corrupt("weekly-model-disabled", lambda case: case["expected"]["budget"]["model_requests"].update(max=1))
        self.assertTrue(any("Отключённая модель: budget.model_requests.max должен быть 0" in error for error in errors), errors)

        errors = self.corrupt("weekly-model-disabled", lambda case: case["expected"]["access"].update(max_foreign_reads=1))
        self.assertTrue(any("max_foreign_reads" in error for error in errors), errors)

    def test_rejects_demo_substitution_and_doubled_records(self) -> None:
        errors = self.corrupt("source-unavailable", lambda case: case["expected"]["access"].pop("forbidden_sources"))
        self.assertTrue(any("демо-подмена" in error for error in errors), errors)

        errors = self.corrupt("import-repeated-pages", lambda case: case["expected"]["import"]["syncs"][1].update(records_stored=16))
        self.assertTrue(any("сохраняет количество записей" in error for error in errors), errors)


if __name__ == "__main__":
    unittest.main()
