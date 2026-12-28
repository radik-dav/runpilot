"""Compare local models on the frozen synthetic document corpus."""

import argparse
import json
import math
from statistics import mean, median
from time import perf_counter

from packages.rag import ollama
from packages.rag.document_search import Fragment, rank_fragments
from packages.rag.documents import generate

from .document_rag import CORPUS

NOMIC = "nomic-embed-text:latest"
QWEN_EMBED = "qwen3-embedding:0.6b"
GEMMA = "gemma4:12b"
QWEN = "qwen3.5:9b-q4_K_M"


def embed(model, kind, texts):
    if model == NOMIC:
        inputs = [f"{kind}: {text}" for text in texts]
    elif kind == "search_query":
        inputs = [
            "Instruct: Given a question about race regulations, retrieve passages that directly answer it\n"
            f"Query: {text}" for text in texts
        ]
    else:
        inputs = texts
    response = ollama.request("embed", {
        "model": model, "input": inputs, "truncate": False,
    }, timeout=90)
    vectors = response["embeddings"]
    if len(vectors) != len(texts):
        raise ValueError(f"{model}: wrong number of vectors")
    normalized = []
    for vector in vectors:
        norm = math.hypot(*vector)
        if not math.isfinite(norm) or not norm:
            raise ValueError(f"{model}: invalid vector")
        normalized.append([v / norm for v in vector])
    return normalized


def milliseconds(fn):
    start = perf_counter()
    result = fn()
    return result, round((perf_counter() - start) * 1000, 3)


def latency(times):
    ordered = sorted(times)
    return {"median_ms": round(median(ordered), 2),
            "p95_ms": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 2)}


def vector_index(model, fragments):
    return embed(model, "search_document", [f"{f.document}\n{f.body}" for f in fragments])


def vector_order(fragments, index, query):
    scores = [sum(a * b for a, b in zip(vector, query, strict=True)) for vector in index]
    return [fragments[i] for i in sorted(range(len(scores)), key=lambda i: -scores[i])]


def retrieval(model, fragments, positives):
    index, build_ms = milliseconds(lambda: vector_index(model, fragments))
    for question, _ in positives[:5]:
        embed(model, "search_query", [question])
    samples = []
    for question, gold in positives:
        (query,), elapsed = milliseconds(lambda: embed(model, "search_query", [question]))
        ordered = vector_order(fragments, index, query)
        ranks = {}
        for strategy in ("vector", "hybrid"):
            ranked = rank_fragments(ordered, question, strategy)
            ranks[strategy] = next((i for i, f in enumerate(ranked, 1) if f.ref == gold), None)
        samples.append({"question": question, "gold": gold, "ranks": ranks, "latency_ms": elapsed})
    scores = {}
    for strategy in ("vector", "hybrid"):
        ranks = [sample["ranks"][strategy] for sample in samples]
        scores[strategy] = {
            "recall_at_3": round(mean(rank is not None and rank <= 3 for rank in ranks), 4),
            "recall_at_8": round(mean(rank is not None and rank <= 8 for rank in ranks), 4),
            "mrr_at_3": round(mean(1 / rank if rank and rank <= 3 else 0 for rank in ranks), 4),
        }
    return {"scores": scores, "query_latency": latency([s["latency_ms"] for s in samples]),
            "index_ms": build_ms, "dimensions": len(index[0]), "samples": samples}


def fixed_cases(fragments, selected, negatives, *, embed_model=NOMIC):
    index = vector_index(embed_model, fragments)
    all_cases = selected + [(question, None) for question in negatives]
    cases = []
    for start in range(0, len(all_cases), 8):
        batch = all_cases[start:start + 8]
        queries = embed(embed_model, "search_query", [q for q, _ in batch])
        for (question, gold), query in zip(batch, queries, strict=True):
            ordered = vector_order(fragments, index, query)
            context = rank_fragments(ordered, question, "hybrid")[:8]
            cases.append((question, gold, context))
    return cases


def generation(model, cases):
    def run(question, context):
        try:
            citations = generate(question, context, model=model)
            return "answered" if citations else "unanswered", sorted(c["source"] for c in citations)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            return f"unavailable:{type(error).__name__}", []

    warm_question, _, warm_context = cases[0]
    run(warm_question, warm_context)
    samples = []
    for question, gold, context in cases:
        (status, sources), elapsed = milliseconds(lambda: run(question, context))
        samples.append({"question": question, "gold": gold, "status": status, "sources": sources,
                        "correct": sources == [gold] if gold else status == "unanswered",
                        "latency_ms": elapsed})
    positives = [sample for sample in samples if sample["gold"]]
    negatives = [sample for sample in samples if not sample["gold"]]
    return {"correct_answers": sum(s["correct"] for s in positives),
            "correct_refusals": sum(s["correct"] for s in negatives),
            "false_answers": sum(s["status"] == "answered" for s in negatives),
            "unavailable": sum(s["status"].startswith("unavailable") for s in samples),
            "latency": latency([s["latency_ms"] for s in samples]),
            "answer_latency": latency([s["latency_ms"] for s in positives]) if positives else None,
            "samples": samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("retrieval", "generation", "embedding-refusals"))
    parser.add_argument("--model", help="Run one of the two models for this stage")
    args = parser.parse_args()
    records = json.loads((CORPUS / "documents.json").read_text())
    negatives = json.loads((CORPUS / "unknown.json").read_text())
    fragments = [Fragment(f"{key}.md", 1, None, body) for key, body, *_ in records]
    positives = [(question, f"{key}.md#1") for key, _, *questions in records for question in questions]
    tags = {entry["name"]: entry["digest"] for entry in ollama.request("tags")["models"] if entry["size"] > 0}
    models = {
        "retrieval": (NOMIC, QWEN_EMBED),
        "generation": (GEMMA, QWEN),
        "embedding-refusals": (QWEN_EMBED,),
    }[args.stage]
    if args.model is not None:
        if args.model not in models:
            parser.error("--model must belong to this stage")
        models = (args.model,)
    if not set(models) <= tags.keys():
        parser.error("Both local models for this stage must be installed")
    report = {"models": {model: tags[model] for model in models}}
    if args.stage == "retrieval":
        report["results"] = {model: retrieval(model, fragments, positives) for model in models}
    elif args.stage == "embedding-refusals":
        if GEMMA not in tags:
            parser.error("Gemma must be installed for this stage")
        report["models"][GEMMA] = tags[GEMMA]
        cases = fixed_cases(fragments, [], negatives, embed_model=QWEN_EMBED)
        report["results"] = {QWEN_EMBED: generation(GEMMA, cases)}
    else:
        # One rotating variant per source and every unsupported question.
        selected = [positives[i * 4 + i % 4] for i in range(len(fragments))]
        cases = fixed_cases(fragments, selected, negatives)
        report["contexts"] = [{"question": q, "gold": gold, "fragments": [f.ref for f in fs]}
                              for q, gold, fs in cases]
        report["results"] = {model: generation(model, cases) for model in models}
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
