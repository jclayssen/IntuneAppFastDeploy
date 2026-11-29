import httpx
import pytest

from iafd.download import (
    AddressGuard,
    DownloadError,
    download,
    finalize_name,
    guarded_transport,
    parse_networks,
    safe_file_name,
)

EXE = b"MZ" + b"\x00" * 100


def transport(handler):
    return httpx.MockTransport(handler)


def test_safe_file_name_strips_paths_and_bad_characters():
    assert safe_file_name("..\\..\\evil/set:up?.exe") == "set_up_.exe"


def test_finalize_name_fixes_the_extension():
    assert finalize_name("download", "msi") == "download.msi"
    assert finalize_name("setup.bin", "exe") == "setup.exe"
    assert finalize_name("app-1.2.3", "exe") == "app-1.2.3.exe"
    assert finalize_name("Setup.EXE", "exe") == "Setup.EXE"


def test_download_uses_content_disposition_and_hashes(tmp_path):
    def handler(request):
        return httpx.Response(
            200, content=EXE, headers={"content-disposition": 'attachment; filename="My App.exe"'}
        )

    result = download("https://example.test/latest", tmp_path, 10_000, transport=transport(handler))
    assert result.file_name == "My App.exe"
    assert result.size == len(EXE)
    assert result.path.read_bytes() == EXE
    assert len(result.sha256) == 64


def test_download_follows_redirects_and_names_from_final_url(tmp_path):
    def handler(request):
        if request.url.path == "/latest":
            return httpx.Response(302, headers={"location": "https://cdn.test/files/app-2.0.exe"})
        return httpx.Response(200, content=EXE)

    result = download("https://example.test/latest", tmp_path, 10_000, transport=transport(handler))
    assert result.file_name == "app-2.0.exe"


@pytest.mark.parametrize(
    ("url", "body", "status", "limit", "code"),
    [
        ("ftp://example.test/a.exe", EXE, 200, 10_000, "error.url_scheme"),
        ("https://example.test/a.exe", b"<html>login</html>", 200, 10_000, "error.not_installer"),
        ("https://example.test/a.exe", EXE, 404, 10_000, "error.download_http"),
        ("https://example.test/a.exe", EXE, 200, 50, "error.too_large"),
    ],
)
def test_download_rejects(tmp_path, url, body, status, limit, code):
    def handler(request):
        return httpx.Response(status, content=body)

    with pytest.raises(DownloadError) as error:
        download(url, tmp_path, limit, transport=transport(handler))
    assert error.value.code == code
    assert not list(tmp_path.glob("*"))


# ---------------------------------------------------------------- server-side requests


def fake_resolver(*addresses):
    """Stands in for ``socket.getaddrinfo``: every name resolves to ``addresses``."""

    def resolve(host, port, *args, **kwargs):
        return [(None, None, None, "", (address, port)) for address in addresses]

    return resolve


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.9",
        "192.168.1.10",
        "169.254.169.254",  # cloud metadata
        "100.64.0.1",  # carrier-grade NAT
        "0.0.0.0",  # noqa: S104 - an address refused, not bound
        "224.0.0.1",
        "::1",
        "fd00::1",
        "fe80::1%eth0",
        "::ffff:127.0.0.1",
    ],
)
def test_private_and_local_addresses_are_refused(address):
    guard = AddressGuard(resolve=fake_resolver(address))
    with pytest.raises(DownloadError) as error:
        guard.pick("internal.example.test", 443)
    assert error.value.code == "error.download_blocked"


def test_a_name_with_one_private_address_among_public_ones_is_refused():
    guard = AddressGuard(resolve=fake_resolver("93.184.215.14", "10.0.0.5"))
    with pytest.raises(DownloadError, match="error.download_blocked"):
        guard.pick("mixed.example.test", 443)


def test_public_addresses_and_allowed_networks_pass():
    assert AddressGuard(resolve=fake_resolver("93.184.215.14")).pick("cdn.test", 443) == (
        "93.184.215.14"
    )
    share = AddressGuard(["10.0.5.0/24"], resolve=fake_resolver("10.0.5.20"))
    assert share.pick("files.corp.test", 80) == "10.0.5.20"
    other = AddressGuard(["10.0.5.0/24"], resolve=fake_resolver("10.0.6.20"))
    with pytest.raises(DownloadError, match="error.download_blocked"):
        other.pick("files.corp.test", 80)


def test_allowed_networks_must_be_valid():
    with pytest.raises(ValueError, match="DOWNLOAD_ALLOWED_NETWORKS"):
        parse_networks("10.0.5.0/24, not-a-network")
    assert [str(net) for net in parse_networks(" 10.0.5.0/24 ,, fd12::/16 ")] == [
        "10.0.5.0/24",
        "fd12::/16",
    ]


def test_an_unresolvable_name_is_a_download_failure():
    def resolve(*args, **kwargs):
        raise OSError("no such host")

    with pytest.raises(DownloadError, match="error.download_failed"):
        AddressGuard(resolve=resolve).pick("nowhere.test", 443)


@pytest.mark.parametrize("url", ["http://127.0.0.1:9/setup.exe", "http://[::1]:9/setup.exe"])
def test_a_real_download_never_reaches_a_local_address(tmp_path, url):
    with pytest.raises(DownloadError) as error:
        download(url, tmp_path, 10_000)
    assert error.value.code == "error.download_blocked"
    assert not list(tmp_path.glob("*"))


def test_the_guard_also_checks_every_redirect(tmp_path, monkeypatch):
    """A public link that redirects inside the network is refused at the second hop."""
    seen = []

    def resolve(host, port, *args, **kwargs):
        seen.append(host)
        return [(None, None, None, "", ("10.0.0.5", port))]

    monkeypatch.setattr("iafd.download.socket.getaddrinfo", resolve)
    public = httpx.MockTransport(
        lambda request: httpx.Response(302, headers={"location": "http://internal.test/a.exe"})
    )
    guarded = guarded_transport(())

    class Router(httpx.BaseTransport):
        """The first hop is a mock public server; any other host goes through the guard."""

        def handle_request(self, request):
            if request.url.host == "public.test":
                return public.handle_request(request)
            return guarded.handle_request(request)

    with pytest.raises(DownloadError, match="error.download_blocked"):
        download("https://public.test/latest", tmp_path, 10_000, transport=Router())
    assert seen == ["internal.test"]


def test_user_names_in_links_are_refused(tmp_path):
    with pytest.raises(DownloadError, match="error.url_credentials"):
        download("https://user:secret@example.test/a.exe", tmp_path, 10_000)
