"""Exercise the actual pgvector queries without downloading models in CI."""

import os
import unittest
from unittest.mock import patch

from packages.rag.document_search import DocumentIndex, Fragment
from packages.storage.tests.support import TestDatabase


def embedding(kind, texts):
    return [([1.0, 0.0] if "номер" in text else [0.0, 1.0]) + [0.0] * 766 for text in texts]


@unittest.skipUnless(os.environ.get("RUNPILOT_TEST_PGVECTOR") == "1", "requires pgvector")
class DocumentIndexTests(unittest.TestCase):
    def test_collection_search_and_atomic_replacement(self):
        database = TestDatabase(migrate=False)
        self.addCleanup(database.close)
        index = DocumentIndex(database.url)
        with patch("packages.rag.document_search.ollama.embed", side_effect=embedding) as embed:
            self.assertIsNone(index.read("river", "race.pdf", 1))
            self.assertEqual(index.search("river", "номер", "hybrid"), [])
            embed.assert_not_called()

            bib = Fragment("race.pdf", 1, 2, "Получить номер можно до 20:00.")
            bag = Fragment("race.pdf", 2, 3, "Камера хранения открыта до 17:00.")
            index.store("river", [bib, bag])
            index.store("forest", [Fragment("race.pdf", 1, 1, "Получить номер можно до 16:00.")])
            self.assertEqual(index.search("river", "номер", "bm25"), [bib])
            for strategy in ("vector", "hybrid"):
                with self.subTest(strategy=strategy):
                    self.assertEqual(index.search("river", "номер", strategy), [bib, bag])
            self.assertEqual(index.read("river", "race.pdf", 1), bib)
            index.store("river", [bib])
            self.assertIsNone(index.read("river", "race.pdf", 2))
            self.assertEqual(index.read("forest", "race.pdf", 1).page, 1)
