import json
import unittest
from datetime import date
from unittest.mock import patch

from packages.ai_trace import current_trace
from packages.rag import rules
from packages.rag.document_search import Fragment
from packages.rag.documents import ask


class SampleIndex:
    def search(self, collection, question, strategy):
        return [Fragment("demo.md", 1, None, "Выдача номеров прекращается в 20:00.")]


class DiagnosticsTests(unittest.TestCase):
    def test_document_trace_lists_ids_without_question_or_content(self):
        mocked = {"done_reason": "stop", "response": '[{"source":1,"quote":"прекращается в 20:00"}]'}
        with patch("packages.rag.documents.ollama.request", return_value=mocked):
            answer = ask(SampleIndex(), "demo", "question-sentinel", "bm25")
        trace = answer["diagnostics"]
        self.assertEqual(trace["validation"], "accepted")
        self.assertEqual([s["name"] for s in trace["stages"]], ["retrieve", "generate", "validate"])
        self.assertEqual(trace["fragments"], [
            {"ref": "demo.md#1", "rank": 1, "selected": True, "sent_to_model": True},
        ])
        self.assertNotIn("question-sentinel", json.dumps(trace))
        self.assertNotIn("20:00", json.dumps(trace))
        self.assertIsNone(current_trace())

    def test_document_rejected_citation_is_distinct_from_refusal(self):
        mocked = {"done_reason": "stop", "response": '[{"source":1,"quote":"выдают круглые сутки"}]'}
        with patch("packages.rag.documents.ollama.request", return_value=mocked):
            result = ask(SampleIndex(), "demo", "Когда выдача?", "bm25")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["diagnostics"]["validation"], "rejected")
        self.assertEqual(result["diagnostics"]["fallback_reason"], "validation_failed")

    def test_empty_edition_and_invalid_model_response(self):
        with patch.object(rules, "clauses", return_value=[]):
            empty = rules.answer("river", date(2026, 12, 28), "Когда выдают номер?")
        self.assertEqual(empty["diagnostics"]["validation"], "no_evidence")
        with patch.object(rules.ollama, "local_models"), \
             patch.object(rules, "rank", side_effect=lambda candidates, *args, **kwargs: candidates), \
             patch.object(rules.ollama, "compose", side_effect=rules.ollama.InvalidComposition("bad")):
            invalid = rules.answer("river", date(2026, 12, 28), "Когда выдают номер?", use_model=True)
        self.assertEqual(invalid["diagnostics"]["validation"], "rejected")
        self.assertEqual(invalid["diagnostics"]["fallback_reason"], "validation_failed")

    def test_reported_zero_and_missing_tokens_are_distinct(self):
        from packages.llm.narrator import HttpNarrator
        narrator = HttpNarrator(provider="test", model="test", api_key="x", base_url="http://localhost")
        data = {"choices": [{"message": {"content": '{"template":"increase","fact_keys":[]}'}}]}
        self.assertIsNone(narrator._parse(data).reported_output_tokens)
        data["usage"] = {"prompt_tokens": 0, "completion_tokens": 0}
        plan = narrator._parse(data)
        self.assertEqual((plan.input_tokens, plan.reported_output_tokens), (0, 0))

    def test_rules_model_unavailable_keeps_verified_excerpts(self):
        with patch("packages.rag.ollama.local_models", side_effect=OSError("private-sentinel")):
            result = rules.answer("river", date(2026, 12, 28), "Когда выдают номер?", use_model=True)
        self.assertTrue(result["fallback"])
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["diagnostics"]["fallback_reason"], "hybrid_search_failed")
        self.assertEqual(result["diagnostics"]["validation"], "source_excerpts")
        self.assertNotIn("private-sentinel", json.dumps(result))
        second = rules.answer("river", date(2026, 12, 28), "Есть парковка?", use_model=True)
        self.assertEqual(second["diagnostics"]["validation"], "no_evidence")
        self.assertIsNone(second["diagnostics"]["fallback_reason"])
        self.assertEqual(second["diagnostics"]["models"], [])
