"""Spans and annotations inside your own code, saved on the trace (shown in the console's trace view).

    from ancore_sdk import tracing

    class MyAgent(Agent):
        def act(self, obs, trace):
            with tracing.span("retrieve", query=obs):
                docs = search(obs)
            tracing.annotate("n_docs", len(docs))
            ...

Inside an episode you don't need to pass the trace: run_episode sets the current one. Outside, pass trace=.
"""

from __future__ import annotations

import contextvars
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from .trace import Trace

_current: contextvars.ContextVar[Trace | None] = contextvars.ContextVar("ancore_trace", default=None)
_stack: contextvars.ContextVar[tuple[int, ...]] = contextvars.ContextVar("ancore_span_stack", default=())


def set_current(trace: Trace | None) -> contextvars.Token:
    return _current.set(trace)


def current() -> Trace | None:
    return _current.get()


@contextmanager
def span(name: str, trace: Trace | None = None, **attributes: Any) -> Iterator[dict]:
    """Time a block. Spans nest; each records name, start (s from episode start), seconds, attributes, error."""
    tr = trace or current()
    rec: dict[str, Any] = {"name": name, "attributes": attributes}
    if tr is None:
        yield rec
        return
    spans = tr.metadata.setdefault("spans", [])
    t0 = time.time()
    start0 = tr.metadata.setdefault("_t0", t0)
    rec.update(id=len(spans), parent=(_stack.get() or (None,))[-1], start=round(t0 - start0, 4))
    spans.append(rec)
    tok = _stack.set((*_stack.get(), rec["id"]))
    try:
        yield rec
    except Exception as e:
        rec["error"] = f"{e.__class__.__name__}: {e}"
        raise
    finally:
        rec["seconds"] = round(time.time() - t0, 4)
        _stack.reset(tok)


def annotate(key: str, value: Any, trace: Trace | None = None) -> None:
    """A custom key/value on the trace (metadata["annotations"]), e.g. annotate("retrieved", 3)."""
    tr = trace or current()
    if tr is not None:
        tr.metadata.setdefault("annotations", {})[key] = value
