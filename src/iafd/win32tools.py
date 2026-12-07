"""The real outside world of the automated applications: the sources and the download.

``win32check`` and ``win32publish`` take these as functions, so their tests give fakes.
"""

from __future__ import annotations

import os
from pathlib import Path

from . import signature
from .analyze import analyze as analyze_installer
from .config import Settings
from .download import DownloadResult, download
from .sources import Release, SourceError, fixedurl, github, wingetmanifest
from .sources.fetch import Fetcher
from .sources.wingetindex import WingetIndex


class Sources:
    """``resolve(source, languages)``: the latest release a stored source points at."""

    def __init__(self, settings: Settings) -> None:
        self.fetcher = Fetcher(allowed_networks=settings.download_allowed_networks)
        self.index = WingetIndex(settings.work_dir, self.fetcher)

    def resolve(self, source: dict, languages: tuple[str, ...]) -> Release:
        kind = source["type"]
        if kind == "winget":
            package = self.index.lookup(source["package_id"])
            if package is None:
                raise SourceError("error.source_not_found", source["package_id"][:80])
            return wingetmanifest.release(
                package["id"],
                package["version"],
                self.fetcher,
                architecture=source["architecture"],
                scope=source["scope"],
                languages=languages,
            )
        if kind == "github":
            token = os.environ.get("GITHUB_TOKEN", "")
            return github.latest(source["repo"], source["pattern"], self.fetcher, token)
        if kind == "url":
            return fixedurl.release(source["url"])
        raise SourceError("error.source_unsupported_type", str(kind)[:40])


def fetcher(settings: Settings):
    """``fetch(url, folder)``: the installer, through the address guard, size capped."""
    limit = settings.max_download_mb * 1024 * 1024

    def fetch(url: str, folder: Path) -> DownloadResult:
        return download(url, folder, limit, allowed_networks=settings.download_allowed_networks)

    return fetch


def analyze(result: DownloadResult) -> dict:
    return analyze_installer(result).to_dict()


def signer(path: Path, kind: str):
    return signature.signer(path, kind)
