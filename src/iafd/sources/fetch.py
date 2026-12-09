"""Small reads from the public sources: the winget CDN, GitHub, a vendor's fixed link.

Every connection goes through the download guard (public addresses only, plus the
networks allowed in the settings), no proxy from the environment is used, the answer is
not compressed in transit, and its size is capped while it arrives. ``get`` only reaches
the hosts it is given, over HTTPS, redirects included.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..download import USER_AGENT, Network, guarded_transport
from . import SourceError

TIMEOUT = httpx.Timeout(30, read=60)
DEADLINE = 300.0  # seconds for a whole answer: a server sending a byte now and then is cut


def check_url(url: str, hosts: Iterable[str] | None = None) -> str:
    """``url`` when it is https without credentials, on one of ``hosts`` when given;
    refused otherwise. Plain http is never taken: nothing could tell a file swapped on the
    way."""
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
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

    def _client(
        self, hosts: Iterable[str] | None, headers: dict | None, stop: float | None = None
    ) -> httpx.Client:
        def check(request: httpx.Request) -> None:
            check_url(str(request.url), hosts)  # redirects too

        return httpx.Client(
            follow_redirects=True,
            timeout=TIMEOUT,
            headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity", **(headers or {})},
            transport=self._transport or guarded_transport(self._allowed, deadline=stop),
            trust_env=False,
            event_hooks={"request": [check]},
        )

    def _stream(
        self, url: str, hosts, max_bytes: int, headers, sink, deadline: float = DEADLINE
    ) -> None:
        check_url(url, hosts)
        stop = time.monotonic() + deadline
        try:
            with (
                self._client(hosts, headers, stop) as client,
                client.stream("GET", url) as response,
            ):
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
                    if time.monotonic() > stop:
                        raise SourceError("error.download_slow")
                    sink(chunk)
        except httpx.TimeoutException as exc:
            if time.monotonic() > stop:
                raise SourceError("error.download_slow") from exc
            raise SourceError("error.source_failed", type(exc).__name__) from exc
        except httpx.HTTPError as exc:
            raise SourceError("error.source_failed", type(exc).__name__) from exc

    def get(
        self, url: str, hosts: Iterable[str], max_bytes: int, headers: dict | None = None
    ) -> bytes:
        chunks: list[bytes] = []
        self._stream(url, tuple(hosts), max_bytes, headers, chunks.append)
        return b"".join(chunks)

    def get_to_file(
        self,
        url: str,
        hosts: Iterable[str],
        max_bytes: int,
        dest: Path,
        deadline: float = DEADLINE,
    ) -> None:
        with dest.open("wb") as out:
            self._stream(url, tuple(hosts), max_bytes, None, out.write, deadline)

    def head(self, url: str) -> httpx.Headers:
        """The headers of ``url`` (any public host, over https)."""
        check_url(url)
        stop = time.monotonic() + DEADLINE
        try:
            with self._client(None, None, stop) as client:
                response = client.head(url)
        except httpx.TimeoutException as exc:
            if time.monotonic() > stop:
                raise SourceError("error.download_slow") from exc
            raise SourceError("error.source_failed", type(exc).__name__) from exc
        except httpx.HTTPError as exc:
            raise SourceError("error.source_failed", type(exc).__name__) from exc
        if response.status_code >= 400:
            raise SourceError("error.source_http", str(response.status_code))
        return response.headers
