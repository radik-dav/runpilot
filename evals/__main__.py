"""Запуск `python -m evals` эквивалентен `python -m evals.validate`."""

from .validate import main

if __name__ == "__main__":
    raise SystemExit(main())
