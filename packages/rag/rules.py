"""Version-scoped retrieval and grounded extractive answers."""

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from time import perf_counter

from packages.ai_trace import current_trace, observed

from . import ollama

# Controlled vocabulary also prevents forwarding raw question text to the model.
TOPICS = {
    "pickup-time": ("Время выдачи номера", r"номер|стартов\w* пакет|выдач"),
    "pickup-docs": ("Документы для получения номера", r"документ|паспорт|расписк|предъяв|взять с собой|удостовер"),
    "start": ("Время начала забега", r"начал|начина|начн|стартуе|стартуют|старт забега|старт трейла|время старт|выстрел|побежим|во сколько старт"),
    "bag": ("Камера хранения вещей", r"камер|хранен|сумк|рюкзак|вещи|багаж"),
    "transfer": ("Передача слота другому участнику", r"слот|переда|переоформ|переписа|друг\w* участник|вместо меня"),
}
BOUNDARY = re.compile(r"[?;.!]+|,?\s+(?:и|а|или)\s+")
UNSUPPORTED = re.compile(
    r"парков|машин|авто|питан|медик|погод|возврат|плат|цен[аыу]|стоим|"
    r"адрес|где |координат|онлайн|курьер|достав|возраст|дет[ий]|вод[аы]|душ|"
    r"собак|туалет|транспорт|дистанц|трасс|мой номер|у меня номер|игнориру|инструкц|отменен|отменён|телефон|справк|доверенн|сколько стоит"
)


@lru_cache(maxsize=1)
def corpus():
    return json.loads(Path(__file__).with_name("corpus.json").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Clause:
    id: str
    topic: str
    text: str


def catalog():
    return [
        {"id": key, "title": race["title"], "revisions": sorted(race["revisions"], reverse=True)}
        for key, race in corpus().items()
    ]


def clauses(race_id, revision):
    rules = corpus()[race_id]["revisions"][revision]
    return [
        Clause(f"{topic}-{index}", topic, text)
        for topic, texts in rules.items()
        for index, text in enumerate([texts] if isinstance(texts, str) else texts, 1)
    ]


def topics_for(question):
    topics = []
    missing = 0
    for part in filter(str.strip, BOUNDARY.split(question.casefold().replace("ё", "е").replace(",", ";"))):
        matches = [key for key, (_, pattern) in TOPICS.items() if re.search(pattern, part)]
        # A specific subject takes precedence over generic words such as "номер".
        if len(matches) > 1 and "pickup-time" in matches:
            matches.remove("pickup-time")
        if not matches or UNSUPPORTED.search(part):
            missing += 1
        else:
            topics.extend(matches)
    return list(dict.fromkeys(topics)), missing


def tokens(value):
    return re.findall(r"\w+", value.casefold().replace("ё", "е"))


def lexical_scores(query, documents, tokenize=tokens):
    """BM25 scores in document order."""
    terms = sorted(set(tokenize(query)))
    counts = [Counter(tokenize(document)) for document in documents]
    if not counts:
        return []
    average = sum(sum(row.values()) for row in counts) / len(counts)
    if not average:
        return [0.0] * len(counts)
    weights = {
        term: math.log1p((len(counts) - df + 0.5) / (df + 0.5))
        for term in terms
        if (df := sum(term in row for row in counts))
    }

    def score(row):
        length_factor = 1.2 * (0.25 + 0.75 * sum(row.values()) / average)
        return sum(weight * row[term] * 2.2 / (row[term] + length_factor)
                   for term, weight in weights.items())

    return [score(row) for row in counts]


def lexical(query, documents):
    scores = lexical_scores(query, documents)
    return sorted(range(len(scores)), key=lambda index: -scores[index])


@lru_cache(maxsize=12)
def document_vectors(documents):
    return ollama.embed("search_document", documents)


def rank(candidates, question, topics, *, hybrid):
    documents = tuple(f"{TOPICS[c.topic][0]}. {c.text}" for c in candidates)
    baseline = lexical(question, documents)
    if not hybrid:
        return [candidates[i] for i in sorted(baseline, key=lambda i: candidates[i].topic not in topics)]
    # Pass a normalized query containing only approved topic labels to inference.
    query, = ollama.embed("search_query", ["; ".join(TOPICS[t][0] for t in topics)])
    vectors = document_vectors(documents)
    semantic = sorted(range(len(documents)),
                      key=lambda i: -sum(a * b for a, b in zip(query, vectors[i], strict=True)))
    fused = [0.0] * len(documents)
    for ordering in (baseline, semantic):
        for position, index in enumerate(ordering, 1):
            fused[index] += 1 / (60 + position)
    # Scope the top results to requested topics before filling extra positions.
    ordering = sorted(range(len(documents)), key=lambda i: (candidates[i].topic not in topics, -fused[i]))
    return [candidates[i] for i in ordering]


MODEL_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError)


@observed
def answer(race_id, as_of, question, *, use_model=False):
    started = perf_counter()
    trace = current_trace()
    with trace.stage("scope"):
        revisions = corpus()[race_id]["revisions"]
        revision = max((key for key in revisions if date.fromisoformat(key) <= as_of), default=None)
        topics, missing = topics_for(question)
    result = {
        "revision": revision, "as_of": as_of.isoformat(), "mode": "excerpts",
        "search": "lexical", "status": "unanswered", "citations": [], "retrieved": [],
        "model": None, "fallback": False,
    }

    def finish():
        return {**result, "elapsed_ms": round((perf_counter() - started) * 1000)}

    if revision is None or not topics:
        trace.validation = "no_evidence"
        return finish()
    candidates = clauses(race_id, revision)
    if not candidates:
        trace.validation = "no_evidence"
        return finish()
    ordered = None
    if use_model:
        try:
            with trace.stage("hybrid_search"):
                ollama.local_models()
                ordered = rank(candidates, question, topics, hybrid=True)
            result["search"] = "hybrid"
        except MODEL_ERRORS:
            trace.fallback_reason = "hybrid_search_failed"
            result["fallback"] = True
    if ordered is None:
        with trace.stage("lexical_search"):
            ordered = rank(candidates, question, topics, hybrid=False)
    if not use_model:
        trace.fallback_reason = "model_disabled"
    result["retrieved"] = [c.id for c in ordered[:3]]
    # Keep every competing clause for requested topics, even beyond the preview.
    matched = [c for c in ordered[:3] if c.topic in topics]
    # Include conflicting clauses even when they fall beyond the retrieval preview.
    conflicting = {topic for topic, count in Counter(c.topic for c in candidates).items() if count > 1}
    matched.extend(c for c in ordered[3:] if c.topic in topics and c.topic in conflicting)
    by_topic = Counter(c.topic for c in matched)
    missing += sum(t not in by_topic for t in topics)
    trace.fragments = [{"ref": c.id, "rank": i, "selected": c in matched}
                       for i, c in enumerate(ordered, 1) if i <= 3 or c in matched]
    if not matched:
        trace.validation = "no_evidence"
        return finish()
    conflict = any(count > 1 for count in by_topic.values())
    chosen = sorted(matched, key=lambda c: topics.index(c.topic))
    if conflict:
        trace.validation = "conflict"
    elif use_model and result["search"] == "hybrid":
        allowed = {c.id: c for c in matched}
        try:
            with trace.stage("generate"):
                ids = ollama.compose(
                    [TOPICS[t][0] for t in topics if t in by_topic],
                    {c.id: {"тема": TOPICS[c.topic][0], "цитата": c.text}
                     for c in dict.fromkeys([*matched, *ordered[:3]])},
                )
        except ollama.InvalidComposition:
            trace.validation = "rejected"
            trace.fallback_reason = "validation_failed"
            result["fallback"] = True
        except MODEL_ERRORS:
            trace.fallback_reason = "generation_failed"
            result["fallback"] = True
        else:
            with trace.stage("validate"):
                valid = (isinstance(ids, list) and all(isinstance(item, str) for item in ids)
                         and set(ids) == set(allowed) and len(ids) == len(allowed))
            if valid:
                chosen = [allowed[cid] for cid in ids]
                result["mode"] = "extractive_rag"
                result["model"] = ollama.ANSWER_MODEL
                trace.validation = "accepted"
            else:
                trace.validation = "rejected"
                trace.fallback_reason = "validation_failed"
                result["fallback"] = True
    if trace.validation == "not_run":
        trace.validation = "source_excerpts"
    result["status"] = "conflict" if conflict else "partial" if missing else "answered"
    result["citations"] = [{
        "id": c.id, "title": TOPICS[c.topic][0], "quote": c.text,
        "url": f"/api/v1/rules/{race_id}/{revision}#{c.id}",
    } for c in chosen]
    return finish()
