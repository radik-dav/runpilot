"""Structured response diagnostics without prompts, content or exception messages."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from time import perf_counter

_active = ContextVar("ai_trace", default=None)


def token_count(value):
    return value if type(value) is int and value >= 0 else None


class Trace:
    def __init__(self):
        self.stages = []
        self.models = []
        self.fragments = []
        self.fallback_reason = None
        self.validation = "not_run"

    @contextmanager
    def stage(self, name):
        start = perf_counter()
        status = "completed"
        try:
            yield
        except Exception:
            status = "failed"
            raise
        finally:
            self.stages.append({"name": name, "status": status, "elapsed_ms": elapsed(start)})

    def model(self, operation, name, start, *, status="completed", input_tokens=None, output_tokens=None):
        self.models.append({
            "operation": operation, "model": name, "elapsed_ms": elapsed(start), "status": status,
            "input_tokens": token_count(input_tokens), "output_tokens": token_count(output_tokens),
        })

    def to_dict(self):
        return {"stages": self.stages, "models": self.models, "fragments": self.fragments,
                "fallback_reason": self.fallback_reason, "validation": self.validation}


def elapsed(start):
    return max(0, round((perf_counter() - start) * 1000, 3))


def current_trace():
    return _active.get()


def observed(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        trace = Trace()
        token = _active.set(trace)
        try:
            return {**fn(*args, **kwargs), "diagnostics": trace.to_dict()}
        finally:
            _active.reset(token)
    return run
