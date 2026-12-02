"""A few minutes of memory per signed-in person, for what Graph answers slowly."""

import threading
import time
from collections.abc import Callable

from .auth import Session

CACHE_TTL = 300
# Where a person's locks are kept, one per key: in the session, so they go with it.
_LOCKS = "_cache_locks"
# When each key was last forgotten (``forget``), on the clock of ``time.perf_counter``.
_FORGOTTEN = "_cache_forgotten"
_locks_guard = threading.Lock()


def _lock(session: Session, key: str) -> threading.Lock:
    with _locks_guard:
        return session.data.setdefault(_LOCKS, {}).setdefault(key, threading.Lock())


def forget(session: Session, *keys: str) -> None:
    """Drop the entries of ``keys`` after a change. A read already under way does not put
    back what it found: it may have read Intune before the change."""
    now = time.perf_counter()
    with _locks_guard:
        marks = session.data.setdefault(_FORGOTTEN, {})
        for key in keys:
            marks[key] = now
            session.data.pop(key, None)


def _forgotten_since(session: Session, key: str, moment: float) -> bool:
    """Whether ``key`` was forgotten at or after ``moment``; the caller holds _locks_guard."""
    return session.data.get(_FORGOTTEN, {}).get(key, 0.0) >= moment


def cached(
    session: Session,
    key: str,
    refresh: bool,
    load: Callable[[], object],
    ttl: int = CACHE_TTL,
) -> dict:
    """The entry ``{"at", "items"}`` of ``key``, loaded again when asked or too old."""
    return cached_entry(session, key, refresh, lambda: {"items": load()}, ttl)


def cached_entry(
    session: Session,
    key: str,
    refresh: bool,
    load: Callable[[], dict],
    ttl: int = CACHE_TTL,
) -> dict:
    """The entry of ``key``: ``{"at": when its read started, **load()}``, read again when
    asked or too old.

    One read at a time per person and key: a request that arrives while another reads
    waits for it, and a reload asked before that read ended takes what it read instead of
    reading Graph again (many clicks on Reload, or many tabs, make one read). An entry
    stays with what it read (``load`` returns every field at once): nothing about it is
    written elsewhere in the session. Entries past their lifetime are dropped whenever
    another one is stored, not kept until the session ends.
    """
    asked = time.perf_counter()
    with _lock(session, key):
        entry = session.data.get(key)
        fresh = entry is not None and time.time() - entry["at"] <= ttl
        if fresh and (not refresh or entry.get("done", 0) > asked):
            return entry
        began, started = time.perf_counter(), time.time()
        entry = {**load(), "at": started, "done": time.perf_counter(), "ttl": ttl}
        # The check and the store in one step: a forget() cannot fall between them.
        with _locks_guard:
            if _forgotten_since(session, key, began):
                return entry  # for this request only: the next one reads again
            session.data[key] = entry
    _sweep(session)
    return entry


def _sweep(session: Session) -> None:
    """Drop the entries of this cache that are past their lifetime."""
    now = time.time()
    for key, entry in list(session.data.items()):
        if (
            isinstance(entry, dict)
            and isinstance(entry.get("at"), float)
            and isinstance(entry.get("ttl"), int | float)
            and now - entry["at"] > entry["ttl"]
        ):
            session.data.pop(key, None)
