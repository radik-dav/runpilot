import unittest
from unittest.mock import patch

from packages.rag.document_search import Fragment, rank_fragments, split_text
from packages.rag.documents import generate


class DocumentRagTests(unittest.TestCase):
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
