"""Fake public sources for the tests: the winget CDN, winget-pkgs on GitHub, the GitHub API.

``index_bytes`` builds a small winget V2 index (``Public/index.db`` in a zip, as
``source2.msix`` is) with the tables the tool reads. ``Web`` answers like those hosts
from a dict of URL → (status, body, headers) and records every request.
"""

from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import zipfile
from pathlib import Path

import httpx

RAW = "https://raw.githubusercontent.com/microsoft/winget-pkgs/master/manifests"

PACKAGES = [
    # (id, name, moniker, latest_version, norm_names, norm_publishers, product_codes)
    # The normalised values are those the published catalog holds (December 2026): winget
    # keeps letters and digits only, and adds the architecture, as in "7zip(X64)".
    (
        "7zip.7zip",
        "7-Zip",
        "7zip",
        "24.09",
        ["7zip", "7zip(X64)"],
        ["igorpavlov"],
        ["7-zip", "{23170f69-40c1-2701-2409-000001000000}"],
    ),
    (
        "Microsoft.VisualStudioCode",
        "Microsoft Visual Studio Code",
        "vscode",
        "1.95.3",
        ["microsoftvisualstudiocode"],
        ["microsoft"],
        ["{ea457b21-f73e-494c-acab-524313a0938a}_is1"],
    ),
    ("Git.Git", "Git", "git", "2.47.1", ["git"], ["thegitdevelopmentcommunity"], ["git_is1"]),
    (
        "Notepad++.Notepad++",
        "Notepad++",
        "notepad++",
        "8.7.4",
        ["notepad"],
        ["notepadteam"],
        ["notepad++"],
    ),
    (
        "Adobe.Acrobat.Reader.64-bit",
        "Adobe Acrobat Reader (64-bit)",
        "acrobatreader",
        "25.001.20997",
        ["adobeacrobat", "adobeacrobat(X64)", "adobeacrobatreader"],
        ["adobe"],
        [],
    ),
    (
        "AT&T.GlobalNetworkClient",
        "AT&T Global Network Client",
        None,
        "11.2.0",
        ["attglobalnetworkclient"],
        ["att"],
        [],
    ),
    (
        "VideoLAN.VLC",
        "VLC media player",
        "vlc",
        "3.0.21",
        ["vlcmediaplayer"],
        ["videolan"],
        ["vlc media player"],
    ),
]


def index_bytes(
    packages=PACKAGES,
    extra_members: dict[str, bytes] | None = None,
    optional_tables: bool = True,
) -> bytes:
    """A ``source2.msix``: a zip holding ``Public/index.db`` in the V2 shape, or with the
    ``packages`` table alone when ``optional_tables`` is false."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "index.db"
        db = sqlite3.connect(path)
        db.executescript(
            """
            CREATE TABLE packages(rowid INTEGER PRIMARY KEY, id TEXT NOT NULL, name TEXT NOT NULL,
                moniker TEXT, latest_version TEXT NOT NULL, arp_min_version TEXT,
                arp_max_version TEXT, hash BLOB);
            CREATE TABLE norm_names2(norm_name TEXT NOT NULL, package INT64 NOT NULL,
                PRIMARY KEY(norm_name, package)) WITHOUT ROWID;
            CREATE TABLE norm_publishers2(norm_publisher TEXT NOT NULL, package INT64 NOT NULL,
                PRIMARY KEY(norm_publisher, package)) WITHOUT ROWID;
            CREATE TABLE productcodes2(productcode TEXT NOT NULL, package INT64 NOT NULL,
                PRIMARY KEY(productcode, package)) WITHOUT ROWID;
            """
        )
        for number, (pid, name, moniker, version, names, publishers, codes) in enumerate(
            packages, start=1
        ):
            db.execute(
                "INSERT INTO packages(rowid, id, name, moniker, latest_version) VALUES (?,?,?,?,?)",
                (number, pid, name, moniker, version),
            )
            if not optional_tables:
                continue
            db.executemany("INSERT INTO norm_names2 VALUES (?,?)", [(n, number) for n in names])
            db.executemany(
                "INSERT INTO norm_publishers2 VALUES (?,?)", [(p, number) for p in publishers]
            )
            db.executemany("INSERT INTO productcodes2 VALUES (?,?)", [(c, number) for c in codes])
        if not optional_tables:
            db.executescript(
                "DROP TABLE norm_names2; DROP TABLE norm_publishers2; DROP TABLE productcodes2;"
            )
        db.commit()
        db.close()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(path, "Public/index.db")
            archive.writestr("AppxManifest.xml", "<Package/>")
            for name, content in (extra_members or {}).items():
                archive.writestr(name, content)
        return buffer.getvalue()


def manifest_url(package_id: str, version: str, file_name: str) -> str:
    folder = "/".join(package_id.split("."))
    return f"{RAW}/{package_id[0].lower()}/{folder}/{version}/{file_name}"


SEVEN_ZIP_VERSION = """\
PackageIdentifier: 7zip.7zip
PackageVersion: "24.09"
DefaultLocale: en-US
ManifestType: version
ManifestVersion: 1.9.0
"""

SEVEN_ZIP_INSTALLER = """\
PackageIdentifier: 7zip.7zip
PackageVersion: "24.09"
InstallerLocale: en-US
MinimumOSVersion: 10.0.0.0
Scope: machine
InstallModes:
- interactive
- silent
UpgradeBehavior: install
ReleaseDate: 2024-11-29
Installers:
- Architecture: x86
  InstallerType: nullsoft
  InstallerUrl: https://www.7-zip.org/a/7z2409.exe
  InstallerSha256: 7A5F8F1BCA1C9F6AF8DC7B33B9A1C4E7C17E3B7D35B3E5D19C2CDFB1A5F8E801
  ProductCode: 7-Zip
- Architecture: x64
  InstallerType: wix
  InstallerUrl: https://www.7-zip.org/a/7z2409-x64.msi
  InstallerSha256: 0D7F3C1B9F1A2E4C5B6D7E8F9A0B1C2D3E4F5A6B7C8D9E0F1A2B3C4D5E6F7A8B
  ProductCode: '{23170F69-40C1-2702-2409-000001000000}'
  AppsAndFeaturesEntries:
  - DisplayName: 7-Zip 24.09 (x64 edition)
    Publisher: Igor Pavlov
    DisplayVersion: 24.09.00.0
    ProductCode: '{23170F69-40C1-2702-2409-000001000000}'
    UpgradeCode: '{23170F69-40C1-2702-0000-000004000000}'
  InstallerSwitches:
    Custom: ADDLOCAL=ALL
- Architecture: arm64
  InstallerType: exe
  InstallerUrl: https://www.7-zip.org/a/7z2409-arm64.exe
  InstallerSha256: 1111111111111111111111111111111111111111111111111111111111111111
  InstallerSwitches:
    Silent: /S
ManifestType: installer
ManifestVersion: 1.9.0
"""

SEVEN_ZIP_LOCALE = """\
PackageIdentifier: 7zip.7zip
PackageVersion: "24.09"
PackageLocale: en-US
Publisher: Igor Pavlov
PackageName: 7-Zip
License: LGPL-2.1-or-later
PackageUrl: https://www.7-zip.org/
ShortDescription: Free and open source file archiver with a high compression ratio.
ManifestType: defaultLocale
ManifestVersion: 1.9.0
"""

GIT_SINGLETON = """\
PackageIdentifier: Git.Git
PackageVersion: 2.47.1
PackageLocale: en-US
Publisher: The Git Development Community
PackageName: Git
License: GPL-2.0
ShortDescription: Git for Windows
Installers:
- Architecture: x64
  InstallerType: inno
  Scope: machine
  InstallerUrl: https://github.com/git-for-windows/git/releases/download/v2.47.1.windows.1/Git-2.47.1-64-bit.exe
  InstallerSha256: AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
  ProductCode: Git_is1
ManifestType: singleton
ManifestVersion: 1.0.0
"""


def winget_pages() -> dict[str, tuple[int, bytes, dict]]:
    def text(body: str) -> tuple[int, bytes, dict]:
        return (200, body.encode("utf-8"), {"content-type": "text/plain"})

    return {
        manifest_url("7zip.7zip", "24.09", "7zip.7zip.yaml"): text(SEVEN_ZIP_VERSION),
        manifest_url("7zip.7zip", "24.09", "7zip.7zip.installer.yaml"): text(SEVEN_ZIP_INSTALLER),
        manifest_url("7zip.7zip", "24.09", "7zip.7zip.locale.en-US.yaml"): text(SEVEN_ZIP_LOCALE),
        manifest_url("Git.Git", "2.47.1", "Git.Git.yaml"): text(GIT_SINGLETON),
    }


def github_release(tag: str = "v1.2.3", assets: list[dict] | None = None) -> bytes:
    if assets is None:
        assets = [
            {
                "name": "tool-1.2.3-x64.msi",
                "browser_download_url": "https://github.com/owner/tool/releases/download/v1.2.3/tool-1.2.3-x64.msi",
                "digest": "sha256:" + "ab" * 32,
                "size": 1000,
            },
            {
                "name": "tool-1.2.3-x64.zip",
                "browser_download_url": "https://github.com/owner/tool/releases/download/v1.2.3/tool-1.2.3-x64.zip",
                "size": 1000,
            },
        ]
    body = {
        "tag_name": tag,
        "name": f"Tool {tag}",
        "draft": False,
        "prerelease": False,
        "published_at": "2026-11-20T10:00:00Z",
        "html_url": f"https://github.com/owner/tool/releases/tag/{tag}",
        "assets": assets,
    }
    return json.dumps(body).encode("utf-8")


class Web:
    """A transport that answers from ``pages`` and records each request."""

    def __init__(self, pages: dict[str, tuple[int, bytes, dict]] | None = None) -> None:
        self.pages = dict(pages or {})
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        found = self.pages.get(str(request.url))
        if found is None:
            return httpx.Response(404, content=b"not found")
        status, body, headers = found
        return httpx.Response(status, content=body, headers=headers)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)
