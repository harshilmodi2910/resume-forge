"""Progress messages. The engine says what it is doing with say(); by default that prints, and
the UI listens instead. Listening affects only the thread that asked for it."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar

_listener: ContextVar[Callable[[str], None] | None] = ContextVar("listener", default=None)


def say(text: str = "") -> None:
    listener = _listener.get()
    if listener is None:
        print(text)
    else:
        listener(text)


@contextmanager
def listen(fn: Callable[[str], None]):
    token = _listener.set(fn)
    try:
        yield
    finally:
        _listener.reset(token)
