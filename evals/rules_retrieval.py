"""Compare ranking with manually labelled similar synthetic clauses."""

import argparse
import json
from pathlib import Path
from statistics import mean

from packages.rag.rules import Clause, rank


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local', action='store_true')
    args = parser.parse_args()
    data = json.loads(Path(__file__).with_name('rules_retrieval_cases.json').read_text(encoding='utf-8'))
    clauses = [Clause(str(i), topic, text) for i, (topic, text) in enumerate(data['documents'])]
    scores = {'text': [], 'hybrid': []}
    reciprocal_ranks = {'text': [], 'hybrid': []}
    for case in data['questions']:
        for name, hybrid in [('text', False), ('hybrid', True)]:
            if hybrid and not args.local:
                continue
            hits = rank(clauses, case['question'], [case['topic']], hybrid=hybrid)[:3]
            expected = {str(i) for i in case['expected']}
            scores[name].append(len(expected.intersection(c.id for c in hits)) / len(expected))
            reciprocal_ranks[name].append(next((1 / i for i, c in enumerate(hits, 1) if c.id in expected), 0))
    print(json.dumps({name: {'recall_at_3': round(mean(values), 3), 'mrr_at_3': round(mean(reciprocal_ranks[name]), 3)} if values else None for name, values in scores.items()}))


if __name__ == '__main__':
    main()
