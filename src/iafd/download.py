"""Download an installer from a link, with a size limit and a safe file name.

The link is typed by a person, and the request leaves from the server: it must not
become a way to reach what only the server can reach (the cloud metadata service,
the Docker host, the local network). Every connection, redirects included, goes to
an address checked at the moment of connecting, so a name that changes its answer
between a check and the request (DNS rebinding) gains nothing.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpcore
import httpx

USER_AGENT = "Mozilla/5.0 (compatible; IntuneAppFastDeploy)"
CHUNK = 1024 * 1024
# Without an announced size, disk space is booked again each time this much more arrives.
RESERVE_STEP = 256 * 1024 * 1024
MSI_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")
EXE_MAGIC = b"MZ"
# A server that sends a byte now and then would hold a job and its disk forever. The
# deadline covers the whole exchange, from connecting to the last byte of the body.
DEADLINE_SECONDS = 4 * 3600


class DownloadError(Exception):
    """Raised with a translation key (``code``) the UI can display."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


Network = ipaddress.IPv4Network | ipaddress.IPv6Network
Resolver = Callable[..., list]


def parse_networks(text: str) -> list[Network]:
    """``DOWNLOAD_ALLOWED_NETWORKS``: comma-separated networks, such as ``10.0.5.0/24``."""
    networks = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            networks.append(ipaddress.ip_network(part, strict=False))
        except ValueError as exc:
            raise ValueError(f"DOWNLOAD_ALLOWED_NETWORKS: not a network: {part}") from exc
    return networks


class AddressGuard:
    """Resolve a host name and refuse it unless every address it gives is public.

    ``allowed`` lists networks that may be reached anyway, for a software share.
    """

    def __init__(
        self, allowed: Iterable[Network | str] = (), resolve: Resolver | None = None
    ) -> None:
        self.allowed = tuple(ipaddress.ip_network(item, strict=False) for item in allowed)
        self._resolve = resolve or socket.getaddrinfo

    def refused(self, address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        inner = _inner_ipv4(address)
        # An allowed network may name the address as it is, or the IPv4 inside it.
        if any(item in network for item in (address, inner) for network in self.allowed):
            return False
        return not inner.is_global or inner.is_multicast

    def pick(self, host: str, port: int) -> str:
        """The address to connect to, or :class:`DownloadError` if it is not allowed."""
        try:
            answers = self._resolve(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise DownloadError("error.download_failed", "ConnectError") from exc
        addresses = []
        for answer in answers:
            text = str(answer[4][0]).split("%", 1)[0]  # drop an IPv6 zone such as %eth0
            try:
                addresses.append(ipaddress.ip_address(text))
            except ValueError:
                continue
        if not addresses or any(self.refused(address) for address in addresses):
            raise DownloadError("error.download_blocked", host)
        return str(addresses[0])


# NAT64 (RFC 6052): a gateway on the way turns these into the IPv4 in their last 32 bits.
# Python counts the prefix as global, whatever the IPv4 inside.
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _inner_ipv4(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """The IPv4 an IPv6 address carries to (mapped, NAT64, 6to4), else the address itself."""
    if not isinstance(address, ipaddress.IPv6Address):
        return address
    if int(address) >> 32 == 0:  # IPv4-compatible ::a.b.c.d (deprecated), :: and ::1 too
        return ipaddress.IPv4Address(int(address))
    if address.ipv4_mapped:
        return address.ipv4_mapped
    if address in _NAT64:
        return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    if address.sixtofour:
        return address.sixtofour
    return address


def _within(deadline: float | None, timeout: float | None, error: type[Exception]):
    """``timeout`` shortened to what is left before ``deadline``; ``error`` once it passed."""
    if deadline is None:
        return timeout
    left = deadline - time.monotonic()
    if left <= 0:
        raise error("past the deadline of the download")
    return left if timeout is None else min(timeout, left)


class _DeadlineStream(httpcore.NetworkStream):
    """A connection whose every read and write ends by the deadline of the whole exchange.

    httpx only bounds each read: interim (1xx) answers, redirects or headers sent a few
    bytes at a time would each start a new read timeout, before the body loop that checks
    the deadline is ever reached.
    """

    def __init__(self, inner: httpcore.NetworkStream, deadline: float) -> None:
        self._inner = inner
        self._deadline = deadline

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        timeout = _within(self._deadline, timeout, httpcore.ReadTimeout)
        return self._inner.read(max_bytes, timeout)

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._inner.write(buffer, _within(self._deadline, timeout, httpcore.WriteTimeout))

    def close(self) -> None:
        self._inner.close()

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        timeout = _within(self._deadline, timeout, httpcore.ConnectTimeout)
        stream = self._inner.start_tls(ssl_context, server_hostname, timeout)
        return _DeadlineStream(stream, self._deadline)

    def get_extra_info(self, info: str):
        return self._inner.get_extra_info(info)


class _GuardedBackend(httpcore.SyncBackend):
    """Connects only to an address the guard accepted; TLS still checks the host name.

    With a ``deadline`` (a ``time.monotonic()`` value), connecting, sending and receiving
    all end by it, whatever the server sends meanwhile.
    """

    def __init__(self, guard: AddressGuard, deadline: float | None = None) -> None:
        self._guard = guard
        self._deadline = deadline

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        address = self._guard.pick(host, port)
        timeout = _within(self._deadline, timeout, httpcore.ConnectTimeout)
        stream = super().connect_tcp(address, port, timeout, local_address, socket_options)
        return stream if self._deadline is None else _DeadlineStream(stream, self._deadline)


def guarded_transport(
    allowed: Iterable[Network | str] = (),
    resolve: Resolver | None = None,
    deadline: float | None = None,
) -> httpx.HTTPTransport:
    """An HTTP transport whose every connection goes through :class:`AddressGuard`.

    ``deadline`` (a ``time.monotonic()`` value) bounds the whole exchange: connections,
    headers, interim answers, redirects and body.
    """
    transport = httpx.HTTPTransport()
    # httpx has no public hook for this; tests/test_download.py proves it is in effect.
    # A new httpx without this attribute must stop the downloads, not let them through
    # unguarded: pyproject.toml pins httpx and httpcore below their next major version.
    pool = getattr(transport, "_pool", None)
    if pool is None or not hasattr(pool, "_network_backend"):
        raise RuntimeError("the download guard cannot be set on this version of httpx")
    pool._network_backend = _GuardedBackend(AddressGuard(allowed, resolve), deadline)
    return transport


@dataclass
class DownloadResult:
    path: Path
    file_name: str
    size: int
    sha256: str
    source: str


def safe_file_name(name: str) -> str:
    """Keep only the last path component and characters Windows accepts."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name).strip(" .")
    return name[:150]


def _name_from_headers(response: httpx.Response) -> str:
    disposition = response.headers.get("content-disposition", "")
    match = re.search(r"filename\*\s*=\s*[\w-]*''([^;]+)", disposition, re.I)
    if match:
        return unquote(match.group(1).strip())
    match = re.search(r'filename\s*=\s*"?([^";]+)"?', disposition, re.I)
    if match:
        return match.group(1).strip()
    return unquote(urlsplit(str(response.url)).path.rsplit("/", 1)[-1])


def sniff_kind(head: bytes) -> str | None:
    if head.startswith(MSI_MAGIC):
        return "msi"
    if head.startswith(EXE_MAGIC):
        return "exe"
    return None


def finalize_name(name: str, kind: str) -> str:
    """Make sure the file name carries the extension matching its real content."""
    name = safe_file_name(name) or "setup"
    if not name.lower().endswith(f".{kind}"):
        stem = name.rsplit(".", 1)[0] if re.search(r"\.[A-Za-z]{2,8}$", name) else name
        name = f"{stem}.{kind}"
    return name


def download(
    url: str,
    dest_dir: Path,
    max_bytes: int,
    progress: Callable[[int, int | None], None] | None = None,
    transport: httpx.BaseTransport | None = None,
    allowed_networks: Iterable[Network | str] = (),
    reserve: Callable[[int], None] | None = None,
) -> DownloadResult:
    """Stream ``url`` into ``dest_dir``. Only MSI and EXE files are accepted.

    Only public addresses are reached, plus ``allowed_networks``; ``transport``
    replaces that guard and is meant for tests. ``reserve`` is told how large the
    file will be, from its announced size, then again whenever the file grows past
    what was booked; it raises to stop the download when the disk has no room.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise DownloadError("error.url_scheme")
    if parts.username is not None or parts.password is not None:
        raise DownloadError("error.url_credentials")
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = dest_dir / "download.part"
    digest = hashlib.sha256()
    size = 0
    kind: str | None = None
    deadline = time.monotonic() + DEADLINE_SECONDS
    try:
        with (
            httpx.Client(
                follow_redirects=True,
                timeout=httpx.Timeout(30, read=120),
                # Not compressed: a few KB read could otherwise unpack into a piece of
                # many MB before the size checks below see it. Installers gain nothing.
                headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"},
                transport=transport or guarded_transport(allowed_networks, deadline=deadline),
                # A proxy from the environment would make the request, unchecked.
                trust_env=False,
            ) as client,
            client.stream("GET", url) as response,
        ):
            if response.status_code >= 400:
                raise DownloadError("error.download_http", str(response.status_code))
            try:
                total = int(response.headers.get("content-length") or 0) or None
            except ValueError:
                total = None
            if total and total > max_bytes:
                raise DownloadError("error.too_large")
            booked = 0
            if reserve and total:
                reserve(total)
                booked = total
            name = _name_from_headers(response)
            head = b""
            with tmp.open("wb") as out:
                # As the bytes arrive, so the deadline is checked after every read: a
                # server sending a byte now and then must not keep a job busy for good.
                for chunk in response.iter_bytes():
                    if kind is None:
                        head = (head + chunk)[:8]
                        if len(head) >= 8:
                            kind = sniff_kind(head)
                            if kind is None:
                                raise DownloadError("error.not_installer")
                    size += len(chunk)
                    if size > max_bytes:
                        raise DownloadError("error.too_large")
                    if reserve and size > booked:
                        booked = min(size + RESERVE_STEP, max_bytes)
                        reserve(booked)
                    digest.update(chunk)
                    out.write(chunk)
                    if progress:
                        progress(size, total)
                    if time.monotonic() > deadline:
                        raise DownloadError("error.download_slow")
    except httpx.TimeoutException as exc:
        tmp.unlink(missing_ok=True)
        if time.monotonic() > deadline:
            raise DownloadError("error.download_slow") from exc
        raise DownloadError("error.download_failed", type(exc).__name__) from exc
    except httpx.HTTPError as exc:
        tmp.unlink(missing_ok=True)
        raise DownloadError("error.download_failed", type(exc).__name__) from exc
    except Exception:  # a refused download, or no room left for it on the disk
        tmp.unlink(missing_ok=True)
        raise
    if kind is None:
        tmp.unlink(missing_ok=True)
        raise DownloadError("error.not_installer")
    file_name = finalize_name(name, kind)
    path = dest_dir / file_name
    tmp.replace(path)
    return DownloadResult(path, file_name, size, digest.hexdigest(), url)


def adopt_upload(src: Path, original_name: str, dest_dir: Path) -> DownloadResult:
    """Register a file the user uploaded directly instead of giving a link."""
    digest = hashlib.sha256()
    size = 0
    with src.open("rb") as handle:
        head = handle.read(8)
        kind = sniff_kind(head)
        if kind is None:
            raise DownloadError("error.not_installer")
        handle.seek(0)
        while chunk := handle.read(CHUNK):
            size += len(chunk)
            digest.update(chunk)
    file_name = finalize_name(original_name, kind)
    path = dest_dir / file_name
    src.replace(path)
    return DownloadResult(path, file_name, size, digest.hexdigest(), "upload")
