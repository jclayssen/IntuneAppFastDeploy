"""A few minutes of memory per signed-in person, for what Graph answers slowly."""

import time
from collections.abc import Callable

from .auth import Session

CACHE_TTL = 300


def cached(
    session: Session,
    key: str,
    refresh: bool,
    load: Callable[[], object],
    ttl: int = CACHE_TTL,
) -> dict:
    """The entry ``{"at", "items"}`` of ``key``, loaded again when asked or too old."""
    entry = session.data.get(key)
    if refresh or entry is None or time.time() - entry["at"] > ttl:
        entry = {"at": time.time(), "items": load()}
        session.data[key] = entry
    return entry
