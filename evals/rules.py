"""Compare raw text search and the hybrid pipeline and check grounded responses."""

import argparse
import json
from datetime import date
from pathlib import Path
from statistics import mean, median

from packages.rag import rules


def run(local):
    cases = json.loads(Path(__file__).with_name("rules_cases.json").read_text())
    metrics = {key: [] for key in ("text_recall", "text_rr", "scoped_text_recall", "scoped_text_rr",
                                         "pipeline_recall", "pipeline_rr")}
    grounded = 0
    refused = 0
    model_times = []
    failures = []
    fallback_questions = []
    for race, day, question, expected, gold in cases:
        result = rules.answer(race, date.fromisoformat(day), question, use_model=local)
        revision = result["revision"]
        candidates = rules.clauses(race, revision) if revision else []
        ids = set(gold)
        if expected:
            baseline = rules.rank(candidates, question, [], hybrid=False)
            scoped = rules.rank(candidates, question, rules.topics_for(question)[0], hybrid=False)
            for label, hits in (("text", [c.id for c in baseline[:3]]),
                                ("scoped_text", [c.id for c in scoped[:3]]),
                                ("pipeline", result["retrieved"])):
                metrics[label + "_recall"].append(len(ids.intersection(hits)) / len(ids))
                metrics[label + "_rr"].append(next((1 / i for i, hit in enumerate(hits, 1)
                                                   if hit in ids), 0))
            correct = (result["status"] == "answered" and
                       {c["id"]: c["quote"] for c in result["citations"]} == gold)
            grounded += correct
            if not correct:
                failures.append(question)
        else:
            good = result["status"] == "unanswered" and not result["citations"]
            refused += good
            if not good:
                failures.append(question)
        if local and expected and result["fallback"]:
            fallback_questions.append(question)
        if result["model"]:
            model_times.append(result["elapsed_ms"])
        for citation in result["citations"]:
            original = next(c for c in candidates if c.id == citation["id"])
            assert original.text == citation["quote"]
            assert citation["url"] == f"/api/v1/rules/{race}/{revision}#{original.id}"

    scores = {key: round(mean(values), 4) for key, values in metrics.items()}
    print(json.dumps({
        **scores, "grounded": grounded, "refused": refused,
        "model_answers": len(model_times), "first_model_ms": next(iter(model_times), None),
        "warm_median_ms": median(model_times[1:]) if len(model_times) > 1 else None,
        "failed_questions": failures, "fallback_questions": fallback_questions,
    }, ensure_ascii=False))
    return (grounded >= 27 and refused == 10 and
            (not local or (len(model_times) >= 27 and scores["pipeline_recall"] >= .9)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true")
    raise SystemExit(0 if run(parser.parse_args().local) else 1)
