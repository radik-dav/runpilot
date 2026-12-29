import unittest

from packages.rag.document_search import Fragment, rank_fragments
from packages.rag.documents import checked_citations


class WorkbenchTests(unittest.TestCase):
    def test_russian_inflections_improve_lexical_match(self):
        distractor = Fragment("a.md", 1, None, "Место выдачи номеров в павильоне.")
        source = Fragment("b.md", 1, None, "Номер выдают эстафетчикам.")
        ranked = rank_fragments([distractor, source], "Что выдали эстафетчикам?", "bm25")
        self.assertEqual(ranked, [source])

    def test_empty_lexical_match_does_not_change_vector_order(self):
        a = Fragment("z.md", 1, None, "Камера хранения")
        b = Fragment("a.md", 1, None, "Список команд")
        self.assertEqual(rank_fragments([a, b], "Где парковка?", "hybrid"), [a, b])

    def test_citation_preserves_qualification_and_source_coordinates(self):
        fragment = Fragment("race.pdf", 4, 2, "Стартовые номера выдают до 20:00 только иногородним.")
        citation, = checked_citations('[{"source":1,"quote":"Стартовые номера выдают до 20:00"}]', {1: fragment})
        self.assertEqual(citation["quote"], fragment.body)
        self.assertEqual((citation["document"], citation["part"], citation["page"]), ("race.pdf", 4, 2))
