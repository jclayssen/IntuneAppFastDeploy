"""The latest release of a GitHub repository, and the asset to package from it.

``releases/latest`` never returns a draft or a prerelease; a release marked as one is
refused anyway. The repository name and the asset pattern are checked before they are
used, the tag must read as a version (a leading ``v`` is dropped), the asset's link must
be https, and its SHA-256 is taken from the ``digest`` GitHub gives for each asset. A
token (``GITHUB_TOKEN``) only raises the rate limit; it is never logged nor shown.
"""

from __future__ import annotations

import fnmatch
import json
import re

from .. import winget
from . import Release, SourceError, packaged_type
from .fetch import Fetcher

API = "https://api.github.com/repos/{repo}/releases/latest"
HOSTS = ("api.github.com",)
MAX_ANSWER = 2 * 1024 * 1024
_REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}", re.ASCII)
_PATTERN = re.compile(r"[A-Za-z0-9._*?+\-]{1,100}", re.ASCII)
_SHA256 = re.compile(r"sha256:([0-9a-f]{64})", re.ASCII)
_EXTENSIONS = {".msi": "msi", ".exe": "exe"}


def check_repo(repo: str) -> str:
    if not isinstance(repo, str) or not _REPO.fullmatch(repo) or repo.split("/")[1] in (".", ".."):
        raise SourceError("error.source_bad_repo")
    return repo


def check_pattern(pattern: str) -> str:
    if not isinstance(pattern, str) or not _PATTERN.fullmatch(pattern) or ".." in pattern:
        raise SourceError("error.source_bad_pattern")
    return pattern


def latest(repo: str, pattern: str, fetcher: Fetcher, token: str = "") -> Release:
    check_repo(repo)
    check_pattern(pattern)
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    raw = fetcher.get(API.format(repo=repo), HOSTS, MAX_ANSWER, headers)
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise SourceError("error.source_unreadable") from exc
    if not isinstance(data, dict):
        raise SourceError("error.source_unreadable")
    if data.get("draft") or data.get("prerelease"):
        raise SourceError("error.source_prerelease")
    tag = str(data.get("tag_name", ""))
    version = tag[1:] if tag[:1] in ("v", "V") else tag
    if not winget.is_version(version) or not version[:1].isdigit():
        raise SourceError("error.source_bad_version", winget.clean_text(tag, 40))
    assets = [item for item in data.get("assets") or [] if isinstance(item, dict)]
    matching = [
        item
        for item in assets
        if fnmatch.fnmatchcase(str(item.get("name", "")).casefold(), pattern.casefold())
    ]
    if not matching:
        raise SourceError("error.source_no_asset", pattern)
    supported = [item for item in matching if _extension(item) in _EXTENSIONS]
    if not supported:
        raise SourceError("error.source_unsupported_type", _extension(matching[0]))
    asset = supported[0]
    url = str(asset.get("browser_download_url", ""))
    # Only a file of this repository's releases: never a link the release text points to.
    expected = f"https://github.com/{repo}/releases/download/".casefold()
    if not url.casefold().startswith(expected) or "/../" in url:
        raise SourceError("error.source_bad_url")
    digest = _SHA256.fullmatch(str(asset.get("digest") or ""))
    published = str(data.get("published_at", ""))[:10]
    return Release(
        source="github",
        version=version,
        url=url,
        sha256=digest.group(1) if digest else "",
        installer_type=packaged_type(_EXTENSIONS[_extension(asset)]),
        released_at=published if re.fullmatch(r"\d{4}-\d{2}-\d{2}", published) else "",
        hints={
            "repo": repo,
            "asset": winget.clean_text(str(asset.get("name", "")), 200),
            "release_page": str(data.get("html_url", ""))[:500],
        },
    )


def _extension(asset: dict) -> str:
    name = str(asset.get("name", "")).casefold()
    return name[name.rfind(".") :] if "." in name else ""
