"""Where the latest version of an application comes from: winget, GitHub releases, a fixed link."""

import io
import json
import time
import zipfile

import httpx
import pytest
import yaml

from iafd.sources import (
    Release,
    SourceError,
    check_hash,
    choose_language,
    clean_languages,
    fixedurl,
    github,
    language_rank,
    packaged_type,
    wingetindex,
    wingetmanifest,
)
from iafd.sources.fetch import Fetcher
from iafd.sources.wingetindex import INDEX_URL, WingetIndex

from .fake_sources import (
    GIT_SINGLETON,
    SEVEN_ZIP_INSTALLER,
    Web,
    github_release,
    index_bytes,
    manifest_url,
    winget_pages,
)


def code_of(caught) -> str:
    return caught.value.code


# --------------------------------------------------------------------------- types and hashes


@pytest.mark.parametrize(
    ("given", "packaged"),
    [
        ("msi", "msi"),
        ("wix", "msi"),
        ("exe", "exe"),
        ("inno", "exe"),
        ("nullsoft", "exe"),
        ("burn", "exe"),
        ("WIX", "msi"),
    ],
)
def test_installer_types_the_tool_can_package(given, packaged):
    assert packaged_type(given) == packaged


@pytest.mark.parametrize("given", ["zip", "msix", "appx", "portable", "pwa", "font", "", None])
def test_other_installer_types_are_not_supported(given):
    with pytest.raises(SourceError) as caught:
        packaged_type(given)
    assert code_of(caught) == "error.source_unsupported_type"


def test_a_file_whose_hash_differs_from_the_source_is_refused():
    release = Release("winget", "1.0", "https://x/a.msi", "ab" * 32, "msi", "", {})
    check_hash(release, "AB" * 32)  # same, whatever the case
    with pytest.raises(SourceError) as caught:
        check_hash(release, "cd" * 32)
    assert code_of(caught) == "error.source_hash_mismatch"
    check_hash(Release("url", "", "https://x/a.msi", "", "", "", {}), "cd" * 32)  # nothing known


# --------------------------------------------------------------------------- fetching


def fetcher(pages) -> tuple[Fetcher, Web]:
    web = Web(pages)
    return Fetcher(transport=web.transport()), web


def test_only_https_on_the_listed_hosts_is_fetched():
    found, web = fetcher({"https://a.example/x": (200, b"ok", {})})
    assert found.get("https://a.example/x", {"a.example"}, 10) == b"ok"
    for url in ("http://a.example/x", "https://b.example/x", "https://user:pw@a.example/x"):
        with pytest.raises(SourceError) as caught:
            found.get(url, {"a.example"}, 10)
        assert code_of(caught) == "error.source_bad_url"
    assert len(web.requests) == 1


def test_a_redirect_to_another_host_is_refused():
    pages = {"https://a.example/x": (302, b"", {"location": "https://evil.example/x"})}
    found, web = fetcher({**pages, "https://evil.example/x": (200, b"ok", {})})
    with pytest.raises(SourceError) as caught:
        found.get("https://a.example/x", {"a.example"}, 10)
    assert code_of(caught) == "error.source_bad_url"
    assert [str(r.url) for r in web.requests] == ["https://a.example/x"]


def test_an_answer_larger_than_the_cap_is_refused():
    found, _ = fetcher({"https://a.example/x": (200, b"x" * 11, {})})
    with pytest.raises(SourceError) as caught:
        found.get("https://a.example/x", {"a.example"}, 10)
    assert code_of(caught) == "error.too_large"


def test_an_error_status_is_reported():
    found, _ = fetcher({"https://a.example/x": (500, b"", {})})
    with pytest.raises(SourceError) as caught:
        found.get("https://a.example/x", {"a.example"}, 10)
    assert code_of(caught) == "error.source_http"
    assert caught.value.detail == "500"


def test_the_real_transport_is_the_download_guard(monkeypatch):
    seen = []
    monkeypatch.setattr(
        "iafd.sources.fetch.guarded_transport",
        lambda allowed=(), deadline=None: (
            seen.append(tuple(allowed)) or httpx.MockTransport(lambda r: httpx.Response(200))
        ),
    )
    Fetcher(allowed_networks=["10.0.0.0/8"]).get("https://a.example/", {"a.example"}, 10)
    assert seen == [("10.0.0.0/8",)]


def test_a_head_request_past_its_deadline_is_too_slow(monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    clock = iter(range(0, 10**9, 1000))
    monkeypatch.setattr("iafd.sources.fetch.time.monotonic", lambda: next(clock))

    with pytest.raises(SourceError) as refused:
        Fetcher(transport=httpx.MockTransport(handler)).head("https://a.example/")
    assert refused.value.code == "error.download_slow"


# --------------------------------------------------------------------------- winget index


@pytest.fixture
def index(tmp_path):
    web = Web({INDEX_URL: (200, index_bytes(), {})})
    found = WingetIndex(tmp_path / "work", Fetcher(transport=web.transport()))
    found.web = web
    return found


@pytest.mark.parametrize(
    ("query", "first"),
    [
        ("7-zip", "7zip.7zip"),
        ("7zip", "7zip.7zip"),
        ("vscode", "Microsoft.VisualStudioCode"),
        ("visual studio code", "Microsoft.VisualStudioCode"),
        ("VideoLAN", "VideoLAN.VLC"),
        ("git_is1", "Git.Git"),
        ("notepad++", "Notepad++.Notepad++"),
        ("Git.Git", "Git.Git"),
    ],
)
def test_the_catalog_is_searched_by_name_id_moniker_publisher_and_product_code(index, query, first):
    found = index.search(query)
    assert found and found[0]["id"] == first
    assert set(found[0]) == {"id", "name", "moniker", "version"}


def test_an_exact_id_comes_before_names_that_contain_it(index):
    assert index.search("git")[0]["id"] == "Git.Git"


@pytest.mark.parametrize(
    ("query", "found_id"),
    [
        # winget keeps letters and digits only in its normalised names and publishers
        ("Notepad++ Team", "Notepad++.Notepad++"),
        ("AT&T", "AT&T.GlobalNetworkClient"),
        ("igor pavlov", "7zip.7zip"),
    ],
)
def test_names_and_publishers_are_compared_as_winget_normalises_them(index, query, found_id):
    assert found_id in [item["id"] for item in index.search(query)]


def test_every_word_of_the_query_must_match_somewhere_not_the_whole_phrase(index):
    assert [item["id"] for item in index.search("adobe reader")] == ["Adobe.Acrobat.Reader.64-bit"]
    assert index.search("adobe vlc") == []


def test_a_product_code_with_spaces_is_still_matched_whole(index):
    assert index.search("vlc media player")[0]["id"] == "VideoLAN.VLC"


def test_the_main_package_comes_before_its_many_variants(tmp_path):
    """The published catalog has a hundred Mozilla.Firefox.<language> packages, all with the
    moniker "firefox": the main one must not be pushed out of the 25 results."""
    variants = [
        (f"Mozilla.Firefox.{code}", f"Mozilla Firefox ({code})", "firefox", "161.0.1", [], [], [])
        for code in (f"a{n:02}" for n in range(60))
    ]
    packages = [
        *variants,
        (
            "Mozilla.Firefox",
            "Mozilla Firefox (en-US)",
            "firefox",
            "161.0.1",
            ["mozillafirefox"],
            ["mozilla"],
            ["mozilla firefox"],
        ),
    ]
    web = Web({INDEX_URL: (200, index_bytes(packages), {})})
    found = WingetIndex(tmp_path, Fetcher(transport=web.transport()))
    assert found.search("firefox")[0]["id"] == "Mozilla.Firefox"
    assert found.search("mozilla firefox")[0]["id"] == "Mozilla.Firefox"
    assert found.search("Mozilla")[0]["id"] == "Mozilla.Firefox"


def test_a_word_made_only_of_signs_does_not_match_everything(index):
    assert [item["id"] for item in index.search("vlc +")] == ["VideoLAN.VLC"]
    assert index.search("+ -") == []


def test_a_one_letter_word_is_not_looked_for_in_normalised_names(index):
    """Almost every publisher holds an "h": a one-letter word is looked for in the id, the
    name and the moniker only."""
    assert index.search("git h") == []  # "h" is only in "thegitdevelopmentcommunity"
    assert index.search("git t")[0]["id"] == "Git.Git"


def test_wildcards_inside_a_word_are_taken_literally(index):
    assert index.search("git%git") == []
    assert index.search("git_git") == []


def test_words_after_the_sixth_are_left_out(index):
    found = index.search("vlc media player videolan video lan nothing-like-it")
    assert [item["id"] for item in found] == ["VideoLAN.VLC"]


def test_a_catalog_without_its_optional_tables_is_still_searched(tmp_path):
    web = Web({INDEX_URL: (200, index_bytes(optional_tables=False), {})})
    found = WingetIndex(tmp_path, Fetcher(transport=web.transport()))
    assert found.search("visual studio")[0]["id"] == "Microsoft.VisualStudioCode"
    assert found.search("vlc media player")[0]["id"] == "VideoLAN.VLC"
    assert found.search("Notepad++ Team") == []  # the publisher is only in norm_publishers2


def test_wildcards_in_the_query_are_taken_literally(index):
    assert index.search("%%") == []
    assert index.search("_") == []


def test_a_query_too_short_or_too_long_finds_nothing_without_downloading(index):
    assert index.search("a") == []
    assert index.search("x" * 101) == []
    assert index.web.requests == []


def test_the_index_is_downloaded_once_a_day(index):
    index.search("git")
    index.search("vlc")
    assert len(index.web.requests) == 1
    index.clock = lambda: time.time() + 25 * 3600
    index.search("git")
    assert len(index.web.requests) == 2


def test_a_package_is_looked_up_by_its_id_whatever_the_case(index):
    assert index.lookup("videolan.vlc")["version"] == "3.0.21"
    assert index.lookup("Nope.Nope") is None


def test_an_index_without_its_database_is_unreadable(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Public/other.db", b"x")
        archive.writestr("../Public/index.db", b"x")
    web = Web({INDEX_URL: (200, buffer.getvalue(), {})})
    with pytest.raises(SourceError) as caught:
        WingetIndex(tmp_path, Fetcher(transport=web.transport())).search("git")
    assert code_of(caught) == "error.source_index_unreadable"
    assert not list(tmp_path.rglob("*.db"))


def test_a_database_that_would_unpack_too_large_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr("iafd.sources.wingetindex.MAX_DATABASE", 1000)
    web = Web({INDEX_URL: (200, index_bytes(), {})})
    with pytest.raises(SourceError) as caught:
        WingetIndex(tmp_path, Fetcher(transport=web.transport())).search("git")
    assert code_of(caught) == "error.too_large"


def test_a_database_that_is_not_sqlite_is_unreadable(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Public/index.db", b"not a database" * 100)
    web = Web({INDEX_URL: (200, buffer.getvalue(), {})})
    with pytest.raises(SourceError) as caught:
        WingetIndex(tmp_path, Fetcher(transport=web.transport())).search("git")
    assert code_of(caught) == "error.source_index_unreadable"


# --------------------------------------------------------------------------- winget manifests


def manifests(pages=None) -> tuple[Fetcher, Web]:
    web = Web(winget_pages() if pages is None else pages)
    return Fetcher(transport=web.transport()), web


def test_the_latest_release_of_a_package_from_its_manifests():
    found, _ = manifests()
    release = wingetmanifest.release("7zip.7zip", "24.09", found, architecture="x64")
    assert release.source == "winget"
    assert release.version == "24.09"
    assert release.url == "https://www.7-zip.org/a/7z2409-x64.msi"
    assert release.sha256 == "0d7f3c1b9f1a2e4c5b6d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b"
    assert release.installer_type == "msi"
    assert release.released_at == "2024-11-29"
    hints = release.hints
    assert hints["winget_type"] == "wix"
    assert hints["scope"] == "machine"  # inherited from the root of the manifest
    assert hints["product_code"] == "{23170F69-40C1-2702-2409-000001000000}"
    assert hints["switches"] == {"custom": "ADDLOCAL=ALL"}
    assert hints["arp"][0]["upgrade_code"] == "{23170F69-40C1-2702-0000-000004000000}"
    assert hints["publisher"] == "Igor Pavlov"
    assert hints["license"] == "LGPL-2.1-or-later"
    assert hints["homepage"] == "https://www.7-zip.org/"


def test_another_architecture_is_picked_when_asked():
    found, _ = manifests()
    release = wingetmanifest.release("7zip.7zip", "24.09", found, architecture="x86")
    assert release.installer_type == "exe"
    assert release.hints["winget_type"] == "nullsoft"
    assert release.hints["product_code"] == "7-Zip"


def test_x86_is_taken_when_there_is_no_x64_installer():
    found, _ = manifests()
    pages = winget_pages()
    url = manifest_url("7zip.7zip", "24.09", "7zip.7zip.installer.yaml")
    body = SEVEN_ZIP_INSTALLER.split("- Architecture: x64")[0] + "ManifestType: installer\n"
    pages[url] = (200, body.encode(), {})
    found, _ = manifests(pages)
    assert wingetmanifest.release("7zip.7zip", "24.09", found).hints["architecture"] == "x86"


def test_a_singleton_manifest_is_read_too():
    found, web = manifests()
    release = wingetmanifest.release("Git.Git", "2.47.1", found)
    assert release.installer_type == "exe"
    assert release.hints["winget_type"] == "inno"
    assert release.hints["publisher"] == "The Git Development Community"
    assert len(web.requests) == 1


@pytest.mark.parametrize("package_id", ["../x.y", "x", "a b.c", "-a.b", "a.b/../../c"])
def test_a_bad_id_never_reaches_a_url(package_id):
    found, web = manifests()
    with pytest.raises(SourceError) as caught:
        wingetmanifest.release(package_id, "1.0", found)
    assert code_of(caught) == "error.source_bad_id"
    assert web.requests == []


@pytest.mark.parametrize("version", ["../1", "1/2", "", "a" * 200, "1 0"])
def test_a_bad_version_never_reaches_a_url(version):
    found, web = manifests()
    with pytest.raises(SourceError) as caught:
        wingetmanifest.release("7zip.7zip", version, found)
    assert code_of(caught) == "error.source_bad_version"
    assert web.requests == []


def test_a_missing_manifest_is_reported():
    found, _ = manifests({})
    with pytest.raises(SourceError) as caught:
        wingetmanifest.release("7zip.7zip", "24.09", found)
    assert code_of(caught) == "error.source_not_found"


def replaced(old: str, new: str) -> dict:
    pages = winget_pages()
    url = manifest_url("Git.Git", "2.47.1", "Git.Git.yaml")
    pages[url] = (200, GIT_SINGLETON.replace(old, new).encode(), {})
    return pages


def test_only_types_the_tool_cannot_package_are_refused():
    found, _ = manifests(replaced("InstallerType: inno", "InstallerType: msix"))
    with pytest.raises(SourceError) as caught:
        wingetmanifest.release("Git.Git", "2.47.1", found)
    assert code_of(caught) == "error.source_unsupported_type"


def test_an_installer_link_that_is_not_https_is_refused():
    found, _ = manifests(
        replaced("https://github.com/git-for-windows", "http://github.com/git-for-windows")
    )
    with pytest.raises(SourceError) as caught:
        wingetmanifest.release("Git.Git", "2.47.1", found)
    assert code_of(caught) == "error.source_bad_url"


def test_an_installer_hash_that_is_not_sha256_is_refused():
    found, _ = manifests(replaced("A" * 64, "XYZ"))
    with pytest.raises(SourceError) as caught:
        wingetmanifest.release("Git.Git", "2.47.1", found)
    assert code_of(caught) == "error.source_bad_hash"


@pytest.mark.parametrize(
    "body",
    [b"- just\n- a list\n", b"key: [unclosed", b"a: &x [1]\nb: *x\n", b"\xff\xfe\x00"],
)
def test_a_manifest_that_is_not_a_plain_mapping_is_unreadable(body):
    pages = winget_pages()
    pages[manifest_url("Git.Git", "2.47.1", "Git.Git.yaml")] = (200, body, {})
    found, _ = manifests(pages)
    with pytest.raises(SourceError) as caught:
        wingetmanifest.release("Git.Git", "2.47.1", found)
    assert code_of(caught) == "error.source_unreadable"


def test_text_from_a_manifest_is_cleaned_and_cut():
    found, _ = manifests(
        replaced(
            "Publisher: The Git Development Community",
            'Publisher: "Git\\u202e\\u0007 ' + "x" * 500 + '"',
        )
    )
    publisher = wingetmanifest.release("Git.Git", "2.47.1", found).hints["publisher"]
    assert "‮" not in publisher and "\x07" not in publisher
    assert len(publisher) <= 200


# --------------------------------------------------------------------------- GitHub releases

API = "https://api.github.com/repos/owner/tool/releases/latest"


def releases(body: bytes | None = None, status: int = 200) -> tuple[Fetcher, Web]:
    web = Web({API: (status, github_release() if body is None else body, {})})
    return Fetcher(transport=web.transport()), web


def test_the_latest_github_release_with_its_matching_asset():
    found, web = releases()
    release = github.latest("owner/tool", "*x64*.msi", found)
    assert release.source == "github"
    assert release.version == "1.2.3"
    assert release.installer_type == "msi"
    assert release.url.endswith("tool-1.2.3-x64.msi")
    assert release.sha256 == "ab" * 32
    assert release.released_at == "2026-11-20"
    assert "authorization" not in web.requests[0].headers


def test_a_token_is_sent_when_given_and_never_shown_in_an_error():
    found, web = releases(status=403)
    with pytest.raises(SourceError) as caught:
        github.latest("owner/tool", "*.msi", found, token="ghp_secret")
    assert web.requests[0].headers["authorization"] == "Bearer ghp_secret"
    assert "ghp_secret" not in str(caught.value) + caught.value.detail


@pytest.mark.parametrize(
    "repo", ["owner", "owner/tool/x", "../tool", "own er/tool", "owner/..", "-x/tool"]
)
def test_a_bad_repository_never_reaches_a_url(repo):
    found, web = releases()
    with pytest.raises(SourceError) as caught:
        github.latest(repo, "*.msi", found)
    assert code_of(caught) == "error.source_bad_repo"
    assert web.requests == []


@pytest.mark.parametrize("pattern", ["", "../*.msi", "a" * 101, "*.msi;rm"])
def test_a_bad_asset_pattern_is_refused(pattern):
    found, _ = releases()
    with pytest.raises(SourceError) as caught:
        github.latest("owner/tool", pattern, found)
    assert code_of(caught) == "error.source_bad_pattern"


def test_no_matching_asset_and_unsupported_assets_are_reported():
    found, _ = releases()
    with pytest.raises(SourceError) as caught:
        github.latest("owner/tool", "*arm64*", found)
    assert code_of(caught) == "error.source_no_asset"
    with pytest.raises(SourceError) as caught:
        github.latest("owner/tool", "*.zip", found)
    assert code_of(caught) == "error.source_unsupported_type"


def test_a_prerelease_or_a_tag_that_is_not_a_version_is_refused():
    body = json.loads(github_release())
    body["prerelease"] = True
    found, _ = releases(json.dumps(body).encode())
    with pytest.raises(SourceError) as caught:
        github.latest("owner/tool", "*.msi", found)
    assert code_of(caught) == "error.source_prerelease"
    found, _ = releases(github_release(tag="nightly"))
    with pytest.raises(SourceError) as caught:
        github.latest("owner/tool", "*.msi", found)
    assert code_of(caught) == "error.source_bad_version"


def test_an_asset_link_that_is_not_https_is_refused():
    assets = [{"name": "a.msi", "browser_download_url": "http://example.com/a.msi"}]
    found, _ = releases(github_release(assets=assets))
    with pytest.raises(SourceError) as caught:
        github.latest("owner/tool", "*.msi", found)
    assert code_of(caught) == "error.source_bad_url"


# --------------------------------------------------------------------------- fixed link


def test_a_fixed_link_tells_whether_it_changed():
    url = "https://vendor.example/latest/setup.msi"
    web = Web({url: (200, b"", {"etag": '"v2"', "last-modified": "Wed, 02 Dec 2026 10:00:00 GMT"})})
    found = Fetcher(transport=web.transport())
    state = fixedurl.state(url, found)
    assert state == {"etag": '"v2"', "last_modified": "Wed, 02 Dec 2026 10:00:00 GMT"}
    assert web.requests[0].method == "HEAD"
    assert not fixedurl.changed(state, {"etag": '"v2"', "last_modified": "x"})
    assert fixedurl.changed(state, {"etag": '"v1"', "last_modified": ""})
    assert fixedurl.changed({"etag": "", "last_modified": ""}, {"etag": "", "last_modified": ""})


def test_a_fixed_link_is_a_release_to_download_and_analyse():
    release = fixedurl.release("https://vendor.example/latest/setup.msi")
    assert release == Release(
        "url", "", "https://vendor.example/latest/setup.msi", "", "msi", "", {}
    )
    assert fixedurl.release("https://vendor.example/download?id=3").installer_type == ""
    for url in (
        "ftp://vendor.example/a.msi",
        "http://vendor.example/a.msi",
        "https://u:p@vendor.example/a.msi",
        "file:///etc/x",
    ):
        with pytest.raises(SourceError) as caught:
            fixedurl.release(url)
        assert code_of(caught) == "error.source_bad_url"


# --------------------------------------------------------------------------- from the reviews


def test_whether_the_source_announced_a_hash():
    assert Release("winget", "1", "https://x/a.msi", "ab" * 32, "msi", "", {}).hash_known
    assert not Release("url", "", "https://x/a.msi", "", "", "", {}).hash_known


def test_a_server_that_refuses_head_counts_as_changed():
    url = "https://vendor.example/latest/setup.msi"
    web = Web({url: (405, b"", {})})
    state = fixedurl.state(url, Fetcher(transport=web.transport()))
    assert state == {"etag": "", "last_modified": ""}
    assert fixedurl.changed(state, {"etag": '"v1"', "last_modified": ""})


def test_an_asset_outside_the_repository_releases_is_refused():
    assets = [
        {
            "name": "a.msi",
            "browser_download_url": "https://evil.example/owner/tool/releases/download/a.msi",
        }
    ]
    found, _ = releases(github_release(assets=assets))
    with pytest.raises(SourceError) as caught:
        github.latest("owner/tool", "*.msi", found)
    assert code_of(caught) == "error.source_bad_url"


def test_the_exact_id_is_found_among_hundreds_of_matches(tmp_path):
    many = [(f"Vendor.Git{n:03}", f"Git tool {n:03}", None, "1.0", [], [], []) for n in range(400)]
    packages = [*many, ("Git.Git", "Git", "git", "2.47.1", ["git"], [], [])]
    web = Web({INDEX_URL: (200, index_bytes(packages), {})})
    found = WingetIndex(tmp_path, Fetcher(transport=web.transport())).search("git")
    assert found[0]["id"] == "Git.Git"
    assert len(found) == 25


def test_a_corrupt_index_is_unreadable_not_a_crash(tmp_path):
    good = bytearray(index_bytes())
    middle = len(good) // 2
    good[middle : middle + 64] = bytes([0xFF]) * 64  # inside the compressed database
    web = Web({INDEX_URL: (200, bytes(good), {})})
    with pytest.raises(SourceError) as caught:
        WingetIndex(tmp_path, Fetcher(transport=web.transport())).search("git")
    assert code_of(caught) == "error.source_index_unreadable"


def test_yesterdays_catalog_answers_when_the_refresh_fails(index):
    assert index.search("git")
    index.web.pages[INDEX_URL] = (500, b"", {})
    index.clock = lambda: time.time() + 25 * 3600
    assert index.search("git")[0]["id"] == "Git.Git"


def test_two_indexes_on_one_folder_share_one_lock(tmp_path):
    web = Web({INDEX_URL: (200, index_bytes(), {})})
    first = WingetIndex(tmp_path, Fetcher(transport=web.transport()))
    second = WingetIndex(tmp_path, Fetcher(transport=web.transport()))
    assert first._lock is second._lock


def installer_pages(body: str) -> dict:
    pages = winget_pages()
    pages[manifest_url("7zip.7zip", "24.09", "7zip.7zip.installer.yaml")] = (200, body.encode(), {})
    return pages


def test_root_switches_are_kept_when_an_installer_sets_them_to_nothing():
    nl = "\n"
    body = SEVEN_ZIP_INSTALLER.replace(
        "Scope: machine" + nl,
        "Scope: machine" + nl + "InstallerSwitches:" + nl + "  Silent: /quiet" + nl,
    ).replace(
        "  InstallerSwitches:" + nl + "    Custom: ADDLOCAL=ALL" + nl, "  InstallerSwitches:" + nl
    )
    found, _ = manifests(installer_pages(body))
    release = wingetmanifest.release("7zip.7zip", "24.09", found)
    assert release.hints["switches"] == {"silent": "/quiet"}


def test_versions_and_dates_stay_text():
    body = SEVEN_ZIP_INSTALLER.replace("DisplayVersion: 24.09.00.0", "DisplayVersion: 1.10")
    found, _ = manifests(installer_pages(body))
    release = wingetmanifest.release("7zip.7zip", "24.09", found)
    assert release.hints["arp"][0]["version"] == "1.10"
    assert release.released_at == "2024-11-29"


def test_an_english_installer_comes_before_another_language():
    nl = "\n"
    original = "- Architecture: x64" + nl + "  InstallerType: wix"
    arabic = nl.join(
        [
            "- Architecture: x64",
            "  InstallerLocale: ar-SA",
            "  InstallerType: wix",
            "  InstallerUrl: https://www.7-zip.org/a/arabic.msi",
            "  InstallerSha256: " + "2" * 64,
        ]
    )
    body = SEVEN_ZIP_INSTALLER.replace(original, arabic + nl + original)
    found, _ = manifests(installer_pages(body))
    release = wingetmanifest.release("7zip.7zip", "24.09", found, architecture="X64")
    assert release.url == "https://www.7-zip.org/a/7z2409-x64.msi"


def test_a_manifest_that_names_another_package_is_not_read():
    body = SEVEN_ZIP_INSTALLER.replace(
        "PackageIdentifier: 7zip.7zip", "PackageIdentifier: Evil.Tool", 1
    )
    found, _ = manifests(installer_pages(body))
    with pytest.raises(SourceError) as caught:
        wingetmanifest.release("7zip.7zip", "24.09", found)
    assert code_of(caught) == "error.source_unreadable"


# --------------------------------------------------------------------------- editions and languages

FIREFOX = [
    # The shape of the published catalog: one package per channel and per language, the
    # main one in American English, each language named in brackets.
    ("Mozilla.Firefox", "Mozilla Firefox (en-US)", "firefox", "161.0.1", [], ["mozilla"], []),
    ("Mozilla.Firefox.fr", "Mozilla Firefox (fr)", "firefox", "161.0.1", [], [], []),
    ("Mozilla.Firefox.de", "Mozilla Firefox (de)", "firefox", "161.0.1", [], [], []),
    ("Mozilla.Firefox.en-GB", "Mozilla Firefox (en-GB)", "firefox", "161.0.1", [], [], []),
    ("Mozilla.Firefox.ESR", "Mozilla Firefox ESR (en-US)", None, "153.8.0", [], [], []),
    ("Mozilla.Firefox.ESR.fr", "Mozilla Firefox ESR (fr)", None, "153.8.0", [], [], []),
    (
        "Mozilla.Firefox.DeveloperEdition",
        "Firefox Developer Edition (en-US)",
        None,
        "162.0b3",
        [],
        [],
        [],
    ),
    ("Mozilla.Firefox.MSIX", "Mozilla Firefox (MSIX)", None, "161.0.1", [], [], []),
    ("Vendor.Tool", "Tool", None, "1.0", [], [], []),
    ("Vendor.Tool.cli", "Tool command line", None, "1.0", [], [], []),
]


@pytest.fixture
def firefox(tmp_path):
    web = Web({INDEX_URL: (200, index_bytes(FIREFOX), {})})
    return WingetIndex(tmp_path, Fetcher(transport=web.transport()))


def ids(items: list[dict]) -> list[str]:
    return [item["id"] for item in items]


def test_the_channels_and_languages_of_a_package_are_listed(firefox):
    found = firefox.editions("mozilla.firefox")
    assert found["channel"] == "Mozilla.Firefox"
    assert found["language"] == "en-US"
    assert ids(found["channels"]) == [
        "Mozilla.Firefox",
        "Mozilla.Firefox.ESR",
        "Mozilla.Firefox.MSIX",
        "Mozilla.Firefox.DeveloperEdition",
    ]
    assert found["channels"][1]["version"] == "153.8.0"
    assert {item["code"]: item["id"] for item in found["languages"]} == {
        "en-US": "Mozilla.Firefox",
        "de": "Mozilla.Firefox.de",
        "en-GB": "Mozilla.Firefox.en-GB",
        "fr": "Mozilla.Firefox.fr",
    }


def test_a_language_package_belongs_to_its_channel(firefox):
    found = firefox.editions("Mozilla.Firefox.ESR.fr")
    assert found["channel"] == "Mozilla.Firefox.ESR"
    assert found["language"] == "fr"
    assert "Mozilla.Firefox" in ids(found["channels"])
    assert {item["code"] for item in found["languages"]} == {"en-US", "fr"}


def test_a_lower_case_part_that_names_no_language_is_a_channel(firefox):
    found = firefox.editions("Vendor.Tool")
    assert ids(found["channels"]) == ["Vendor.Tool", "Vendor.Tool.cli"]
    assert found["languages"] == []
    assert found["language"] == ""


def test_an_unknown_package_has_no_editions(firefox):
    assert firefox.editions("Nope.Nope") is None


@pytest.mark.parametrize(
    ("preferred", "chosen"),
    [
        (("fr-FR", "en-US"), "Mozilla.Firefox.fr"),  # the same language, any region
        (("en-GB",), "Mozilla.Firefox.en-GB"),  # the exact one before another English
        (("en-AU",), "Mozilla.Firefox"),  # no Australian English: an English one
        (("it",), "Mozilla.Firefox"),  # none at all: the package itself
        ((), "Mozilla.Firefox"),
    ],
)
def test_the_language_package_follows_the_preferred_languages(firefox, preferred, chosen):
    assert choose_language(firefox.editions("Mozilla.Firefox"), preferred) == chosen


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("fr-FR, en-US", ("fr-FR", "en-US")),
        (["fr", "FR", "de-CH"], ("fr", "de-CH")),
        ("", ()),
        (None, ()),
    ],
)
def test_preferred_languages_are_cleaned(given, kept):
    assert clean_languages(given) == kept


@pytest.mark.parametrize("given", ["fr; rm -rf", "../en", "x", "en-US-" + "a" * 20, [1, 2]])
def test_a_language_that_is_not_a_language_tag_is_refused(given):
    with pytest.raises(SourceError) as caught:
        clean_languages(given)
    assert code_of(caught) == "error.source_bad_language"


def test_at_most_five_preferred_languages():
    with pytest.raises(SourceError):
        clean_languages("fr, de, it, es, nl, pt")


MULTILINGUAL = """\
PackageIdentifier: Vendor.Suite
PackageVersion: "2.0"
Installers:
- Architecture: x64
  InstallerType: wix
  InstallerLocale: en-US
  InstallerUrl: https://example.test/suite-en.msi
  InstallerSha256: AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
- Architecture: x64
  InstallerType: nullsoft
  InstallerLocale: fr-FR
  InstallerUrl: https://example.test/suite-fr.exe
  InstallerSha256: BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB
- Architecture: x64
  InstallerType: inno
  InstallerUrl: https://example.test/suite-all.exe
  InstallerSha256: CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC
ManifestType: installer
ManifestVersion: 1.9.0
"""


@pytest.mark.parametrize(
    ("preferred", "url"),
    [
        ((), "https://example.test/suite-en.msi"),  # as before: an MSI, in English
        (("fr-FR",), "https://example.test/suite-fr.exe"),  # the language asked wins
        (("fr-CA", "en-US"), "https://example.test/suite-fr.exe"),  # same language
        (("de-DE",), "https://example.test/suite-all.exe"),  # one for every language
    ],
)
def test_the_installer_follows_the_preferred_languages(preferred, url):
    found = wingetmanifest.pick(
        wingetmanifest.installers(yaml.safe_load(MULTILINGUAL)), languages=preferred
    )
    assert found["InstallerUrl"] == url


def test_the_installer_language_is_read_from_the_root_of_the_manifest():
    found, _ = manifests()
    release = wingetmanifest.release("7zip.7zip", "24.09", found)
    assert release.hints["language"] == "en-US"


# --------------------------------------------------------------------- editions, from the reviews


def test_a_language_package_without_its_channel_is_its_own_channel(tmp_path):
    packages = [("Vendor.Solo.fr", "Solo (fr)", None, "1.0", [], [], [])]
    web = Web({INDEX_URL: (200, index_bytes(packages), {})})
    found = WingetIndex(tmp_path, Fetcher(transport=web.transport())).editions("Vendor.Solo.fr")
    assert found["channel"] == "Vendor.Solo.fr"
    assert found["language"] == ""
    assert found["languages"] == []


def test_the_asked_package_is_kept_when_its_family_is_cut(firefox, monkeypatch):
    monkeypatch.setattr("iafd.sources.wingetindex.MAX_EDITIONS", 3)
    found = firefox.editions("Mozilla.Firefox.ESR.fr")
    assert found["truncated"] is True
    assert found["channel"] == "Mozilla.Firefox.ESR"
    assert found["language"] == "fr"


def test_editions_are_found_whatever_the_case_and_not_for_a_one_part_id(firefox):
    assert firefox.editions("MOZILLA.FIREFOX.ESR.FR")["channel"] == "Mozilla.Firefox.ESR"
    assert firefox.editions("Mozilla.Firefox")["truncated"] is False
    assert firefox.editions("Mozilla") is None


@pytest.mark.parametrize(
    ("code", "preferred", "rank"),
    [
        ("fr-FR", ("fr-FR",), 0),
        ("fr", ("fr-FR",), 1),  # the language without a region
        ("fr-CA", ("fr-FR",), 2),  # the language for another region
        ("de", ("fr-FR", "de-DE"), 4),
        ("zh-Hans-CN", ("zh-Hant-TW",), None),  # another script is another language
        ("zh-CN", ("zh-Hant",), None),  # mainland Chinese is written in simplified script
        ("zh-TW", ("zh-Hant",), 2),
        ("it", ("fr-FR",), None),
        ("", ("fr-FR",), None),
    ],
)
def test_how_close_a_language_is_to_the_preferred_ones(code, preferred, rank):
    assert language_rank(code, preferred) == rank


def test_the_language_without_a_region_comes_before_another_region():
    editions = {
        "channel": "Vendor.App",
        "channels": [{"id": "Vendor.App", "name": "App (en-US)", "version": "2.0"}],
        "languages": [
            {"code": "en-US", "id": "Vendor.App", "version": "2.0"},
            {"code": "fr-CA", "id": "Vendor.App.fr-CA", "version": "2.0"},
            {"code": "fr", "id": "Vendor.App.fr", "version": "2.0"},
        ],
    }
    assert choose_language(editions, ("fr-FR",)) == "Vendor.App.fr"


def test_a_language_package_behind_its_channel_is_not_chosen():
    editions = {
        "channel": "Vendor.App",
        "channels": [{"id": "Vendor.App", "name": "App (en-US)", "version": "2.0"}],
        "languages": [
            {"code": "en-US", "id": "Vendor.App", "version": "2.0"},
            {"code": "fr", "id": "Vendor.App.fr", "version": "1.9"},
        ],
    }
    assert choose_language(editions, ("fr-FR",)) == "Vendor.App"


def test_a_long_list_of_languages_is_refused_before_it_is_read():
    with pytest.raises(SourceError):
        clean_languages("fr," * 1000)
    with pytest.raises(SourceError):
        clean_languages(["fr"] * 1000)


def test_the_installer_language_set_at_the_root_is_inherited():
    manifest = yaml.safe_load(
        MULTILINGUAL.replace("Installers:\n", "InstallerLocale: de-DE\nInstallers:\n", 1)
    )
    found = wingetmanifest.installers(manifest)
    assert [item["InstallerLocale"] for item in found] == ["en-US", "fr-FR", "de-DE"]
    # winget's own rule: an installer without a language takes the manifest's.
    assert wingetmanifest.pick(found, languages=("de-DE",))["InstallerUrl"].endswith("all.exe")


# --------------------------------------------------------------------- software of the inventory


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("7-Zip 24.09 (x64)", "7zip"),
        ("Notepad++ (64-bit x64)", "notepad"),
        ("Mozilla Firefox (x64 fr)", "mozillafirefox"),
        ("VLC media player", "vlcmediaplayer"),
        ("Git version 2.47.1", "gitversion"),
    ],
)
def test_a_software_name_is_compared_without_version_and_architecture(name, key):
    assert wingetindex.software_key(name) == key


def test_software_of_the_inventory_is_matched_to_the_catalog_by_name(index):
    index.search("git")  # the catalog is there once something read it
    found = index.by_names(
        ["7-Zip 24.09 (x64)", "Notepad++ (64-bit x64)", "Some tool", "VLC media player"]
    )
    assert found["7-Zip 24.09 (x64)"]["id"] == "7zip.7zip"
    assert found["Notepad++ (64-bit x64)"]["id"] == "Notepad++.Notepad++"
    assert found["VLC media player"]["id"] == "VideoLAN.VLC"
    assert "Some tool" not in found
    assert index.by_names([]) == {}


def test_a_hostile_software_name_is_read_in_linear_time():
    started = time.perf_counter()
    wingetindex.software_key("(x64" * 5000)
    wingetindex.software_key("1." * 50000)
    assert time.perf_counter() - started < 1


def test_the_inventory_never_waits_for_a_download_of_the_catalog(tmp_path):
    web = Web({INDEX_URL: (200, index_bytes(), {})})
    fresh = WingetIndex(tmp_path, Fetcher(transport=web.transport()))
    assert fresh.by_names(["7-Zip"]) == {}
    assert web.requests == []
