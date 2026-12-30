"""Compare three retrieval strategies and sample grounded answers against gold labels."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from statistics import mean

from packages.rag import ollama
from packages.rag.document_search import Fragment, rank_fragments
from packages.rag.documents import ask

CORPUS = Path(__file__).with_name("document_corpus")


def vectors(kind, texts):
    return [vector for i in range(0, len(texts), 12) for vector in ollama.embed(kind, texts[i:i + 12])]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="Run Nomic embeddings")
    parser.add_argument("--answers", type=int, default=0, help="Check this many answers of each class using Gemma")
    corpus_options = parser.add_mutually_exclusive_group()
    corpus_options.add_argument("--extended", action="store_true", help="Include additional confusable clauses")
    corpus_options.add_argument("--holdout", action="store_true",
                                help="Use the held-out corpus and with --local check every answer")
    args = parser.parse_args()
    if args.answers < 0 or (args.answers and not args.local):
        parser.error("--answers requires --local")
    if args.holdout and args.answers:
        parser.error("--holdout --local already checks every answer")
    if args.holdout:
        holdout_data = (CORPUS / "holdout.json").read_bytes()
        holdout = json.loads(holdout_data)
        records, unknown = holdout["documents"], holdout["unknown"]
    else:
        records = json.loads((CORPUS / "documents.json").read_text())
        unknown = json.loads((CORPUS / "unknown.json").read_text())
    if args.extended:
        records += json.loads((CORPUS / "extended.json").read_text())
        extra_unknown = json.loads((CORPUS / "extended_unknown.json").read_text())
        # These original negatives overlap with the new water, relay, lost-property and wave clauses.
        overlaps = {
            "Сколько питьевых фонтанов на трассе?",
            "Какой лимит времени на эстафету?",
            "Где находят потерянные вещи после гонки?",
            "Когда стартует первая волна?",
        }
        unknown = [question for question in unknown if question not in overlaps] + extra_unknown
    fragments = [Fragment(f"{key}.md", 1, None, body) for key, body, *_ in records]
    questions = [(question, f"{key}.md#1") for key, _, *variants in records for question in variants]
    query_vectors = document_vectors = None
    if args.local:
        document_vectors = vectors("search_document", [f"{f.document}\n{f.body}" for f in fragments])
        query_vectors = vectors("search_query", [q for q, _ in questions + [(q, None) for q in unknown]])

    def candidates(index):
        if query_vectors is None:
            return fragments
        query = query_vectors[index]
        order = sorted(range(len(fragments)),
                       key=lambda i: -sum(a * b for a, b in zip(query, document_vectors[i], strict=True)))
        return [fragments[i] for i in order]

    scores = {}
    for strategy in (["bm25", "vector", "hybrid"] if args.local else ["bm25"]):
        ranks = []
        for i, (question, gold) in enumerate(questions):
            ranked = rank_fragments(fragments if strategy == "bm25" else candidates(i), question, strategy)
            ranks.append(next((j for j, f in enumerate(ranked, 1) if f.ref == gold), None))
        scores[strategy] = {"recall_at_3": round(mean(r is not None and r <= 3 for r in ranks), 4),
                            "mrr_at_3": round(mean(1 / r if r and r <= 3 else 0 for r in ranks), 4),
                            "recall_at_8": round(mean(r is not None and r <= 8 for r in ranks), 4)}

    class SampleIndex:
        def search(self, collection, question, strategy):
            return rank_fragments(candidates(collection), question, strategy)

    checks = []
    combined = questions + [(q, None) for q in unknown]
    indexes = []
    if args.holdout and args.local:
        indexes = range(len(combined))
    elif args.answers:
        step = max(1, len(unknown) // args.answers)
        stride = max(1, len(records) // args.answers)
        indexes = [record * 4 + sample % 4
                   for sample, record in enumerate(range(0, len(records), stride))][:args.answers]
        indexes += list(range(len(questions), len(combined), step))[:args.answers]
    for i in indexes:
        question, gold = combined[i]
        answer = ask(SampleIndex(), i, question, "hybrid")
        ids = {c["source"] for c in answer["citations"]}
        correct = (answer["status"] == "answered" and ids == {gold}) if gold else answer["status"] == "unanswered"
        checks.append({"question": question, "correct": correct, "status": answer["status"],
                       "expected": gold, "sources": sorted(ids),
                       "gold_rank": next((j for j, ref in enumerate(answer["retrieved"], 1) if ref == gold), None)})
    report = {"questions": len(combined), "ranking_questions": len(questions),
              "negative_questions": len(unknown), "ranking": scores,
              "passed": sum(c["correct"] for c in checks), "checks": checks}
    if args.holdout:
        report["dataset_sha256"] = sha256(holdout_data).hexdigest()
        if args.local:
            report["models"] = {"embedding": ollama.EMBED_MODEL, "answer": ollama.ANSWER_MODEL}
    print(json.dumps(report, ensure_ascii=False, indent=2))

    return int(any(c["status"] == "unavailable" for c in checks))


if __name__ == "__main__":
    raise SystemExit(main())
