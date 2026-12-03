"""A vendor link that always serves the current version.

Nothing but the file tells its version: the release is downloaded and analysed like a
link typed in the form. ``state`` reads the ``ETag`` and ``Last-Modified`` headers so a
daily check can skip a file that has not changed; without either, it always counts as
changed.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from . import Release, SourceError
from .fetch import Fetcher, check_url

_EXTENSIONS = {".msi": "msi", ".exe": "exe"}


def release(url: str) -> Release:
    check_url(url)
    path = urlsplit(url).path.casefold()
    kind = next((kind for ext, kind in _EXTENSIONS.items() if path.endswith(ext)), "")
    return Release("url", "", url, "", kind, "", {})


def state(url: str, fetcher: Fetcher) -> dict:
    """What the server says of the file now; empty (so "changed") when it does not answer
    HEAD, as many download servers do (403, 405)."""
    try:
        headers = fetcher.head(url)
    except SourceError as exc:
        if exc.code != "error.source_http":
            raise
        return {"etag": "", "last_modified": ""}
    return {
        "etag": headers.get("etag", "")[:200],
        "last_modified": headers.get("last-modified", "")[:100],
    }


def changed(now: dict, known: dict) -> bool:
    """True unless the server names the file the same way as last time."""
    if now.get("etag"):
        return now["etag"] != known.get("etag")
    if now.get("last_modified"):
        return now["last_modified"] != known.get("last_modified")
    return True
