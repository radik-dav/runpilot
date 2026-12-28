"""Evaluate hand-labelled questions without modifying the shipped demo corpus."""

import argparse
import json
from datetime import date
from pathlib import Path

from packages.rag.rules import answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local', action='store_true')
    args = parser.parse_args()
    cases = json.loads(Path(__file__).with_name('rules_holdout.json').read_text(encoding='utf-8'))
    failures = []
    fallback_questions = []
    for case in cases:
        result = answer(case['race'], date.fromisoformat(case['date']), case['question'], use_model=args.local)
        actual = {'status': result['status'], 'ids': sorted(c['id'] for c in result['citations'])}
        expected = {'status': case['status'], 'ids': sorted(case['ids'])}
        if args.local and case['ids'] and result['mode'] != 'extractive_rag':
            fallback_questions.append(case['question'])
        if actual != expected:
            failures.append({'question': case['question'], 'expected': expected, 'actual': actual})
    print(json.dumps({'total': len(cases), 'passed': len(cases) - len(failures), 'failures': failures, 'fallback_questions': fallback_questions}, ensure_ascii=False, indent=2))
    return bool(failures or fallback_questions)


if __name__ == '__main__':
    raise SystemExit(main())
