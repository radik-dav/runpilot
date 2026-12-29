import json
import unittest
from unittest.mock import Mock, patch

from packages.rag.document_search import Fragment, rank_fragments, split_text
from packages.rag.documents import ask, generate, mentions_postal_mail


class DocumentRagTests(unittest.TestCase):
    def test_postal_mode_detects_common_paraphrases(self):
        for question in (
            "Можно ли получить потерянную вещь через Почту России?",
            "Вы отправляете забытые вещи по обычной российской почте?",
            "Можно ли получить вещи на мой почтовый адрес?",
        ):
            with self.subTest(question=question):
                self.assertTrue(mentions_postal_mail(question))

    def test_postal_question_requires_the_delivery_method_in_the_selected_quote(self):
        question = "Можно ли забрать потерянное по почте?"
        cases = (
            ("Потерянные вещи выдают у стойки информации.", False),
            ("Запрос на возврат вещей отправьте по электронной почте.", False),
            ("Уведомления о находках высылают электронной почтой.", False),
            ("Уведомления о находках высылают эл. почтой.", False),
            ("Потерянные вещи можно получить почтовым отправлением.", True),
            ("Утерянные вещи не пересылаются почтой.", True),
        )
        for quote, supported in cases:
            with self.subTest(quote=quote):
                fragment = Fragment("rules.md", 1, None, quote)
                response = {
                    "done_reason": "stop",
                    "response": json.dumps([{"source": 1, "quote": quote}]),
                }
                with patch("packages.rag.documents.ollama.request", return_value=response):
                    index = Mock()
                    index.search.return_value = [fragment]
                    result = ask(index, "demo", question, "hybrid")
                index.search.assert_called_once_with("demo", question, "hybrid")
                self.assertEqual(result["status"], "answered" if supported else "unanswered")
                self.assertEqual(result["retrieved"], ["rules.md#1"])
                self.assertEqual(bool(result["citations"]), supported)
                self.assertEqual(result["diagnostics"]["validation"], "accepted" if supported else "no_evidence")

    def test_fragment_preserves_negation_outside_selected_quote(self):
        fragment = Fragment("rules.md", 1, None, "Получать стартовый номер после закрытия нельзя.")
        answer = {"done_reason": "stop", "response": '[{"source":1,"quote":"Получать стартовый номер после закрытия"}]'}
        with patch("packages.rag.documents.ollama.request", return_value=answer):
            self.assertEqual(generate("Можно ли после закрытия?", [fragment])[0]["quote"], fragment.body)

    def test_model_cannot_cite_missing_text(self):
        fragment = Fragment("rules.md", 1, 2, "Получать стартовый номер после закрытия нельзя.")
        answer = {"done_reason": "stop", "response": '[{"source":1,"quote":"Выдача стартовых номеров круглосуточная"}]'}
        with patch("packages.rag.documents.ollama.request", return_value=answer):
            with self.assertRaises(ValueError):
                generate("Когда выдают номер?", [fragment])

    def test_bm25_ties_do_not_depend_on_vector_order(self):
        a = Fragment("a.md", 1, None, "Номер выдают утром.")
        b = Fragment("b.md", 1, None, "Номер выдают вечером.")
        self.assertEqual(rank_fragments([b, a], "номер", "bm25"), [a, b])

    def test_long_paragraph_keeps_all_content(self):
        text = " ".join(["короткое предложение"] * 400)
        chunks = list(split_text(text))
        self.assertTrue(all(len(chunk) <= 900 for chunk in chunks))
        self.assertEqual(" ".join(chunks), text)
