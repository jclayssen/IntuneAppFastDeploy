"""Small reads from the public sources: the winget CDN, GitHub, a vendor's fixed link.

Every connection goes through the download guard (public addresses only, plus the
networks allowed in the settings), no proxy from the environment is used, the answer is
not compressed in transit, and its size is capped while it arrives. ``get`` only reaches
the hosts it is given, over HTTPS, redirects included.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..download import USER_AGENT, Network, guarded_transport
from . import SourceError

TIMEOUT = httpx.Timeout(30, read=60)


def check_url(url: str, hosts: Iterable[str] | None = None) -> str:
    """``url`` when it is https (or http for a fixed link) without credentials, on one of
    ``hosts`` when given; refused otherwise."""
    parts = urlsplit(url)
    schemes = ("https",) if hosts is not None else ("https", "http")
    if (
        parts.scheme not in schemes
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or (hosts is not None and parts.hostname.casefold() not in {h.casefold() for h in hosts})
    ):
        raise SourceError("error.source_bad_url")
    return url


class Fetcher:
    def __init__(
        self,
        transport: httpx.BaseTransport | None = None,
        allowed_networks: Iterable[Network | str] = (),
    ) -> None:
        self._transport = transport
        self._allowed = tuple(allowed_networks)

    def _client(self, hosts: Iterable[str] | None, headers: dict | None) -> httpx.Client:
        def check(request: httpx.Request) -> None:
            check_url(str(request.url), hosts)  # redirects too

        return httpx.Client(
            follow_redirects=True,
            timeout=TIMEOUT,
            headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity", **(headers or {})},
            transport=self._transport or guarded_transport(self._allowed),
            trust_env=False,
            event_hooks={"request": [check]},
        )

    def _stream(self, url: str, hosts, max_bytes: int, headers, sink) -> None:
        check_url(url, hosts)
        try:
            with self._client(hosts, headers) as client, client.stream("GET", url) as response:
                if response.status_code == 404:
                    raise SourceError("error.source_not_found")
                if response.status_code >= 400:
                    raise SourceError("error.source_http", str(response.status_code))
                announced = response.headers.get("content-length", "")
                if announced.isdigit() and int(announced) > max_bytes:
                    raise SourceError("error.too_large")
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise SourceError("error.too_large")
                    sink(chunk)
        except httpx.HTTPError as exc:
            raise SourceError("error.source_failed", type(exc).__name__) from exc

    def get(
        self, url: str, hosts: Iterable[str], max_bytes: int, headers: dict | None = None
    ) -> bytes:
        chunks: list[bytes] = []
        self._stream(url, tuple(hosts), max_bytes, headers, chunks.append)
        return b"".join(chunks)

    def get_to_file(self, url: str, hosts: Iterable[str], max_bytes: int, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("wb") as out:
            self._stream(url, tuple(hosts), max_bytes, None, out.write)

    def head(self, url: str) -> httpx.Headers:
        """The headers of ``url`` (any public host, http or https)."""
        check_url(url)
        try:
            with self._client(None, None) as client:
                response = client.head(url)
        except httpx.HTTPError as exc:
            raise SourceError("error.source_failed", type(exc).__name__) from exc
        if response.status_code >= 400:
            raise SourceError("error.source_http", str(response.status_code))
        return response.headers
