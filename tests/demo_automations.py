"""Automated applications in the demo: sources that answer without leaving the process, and
two automations already made (one waiting for a confirmation, one in its pilot)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from iafd.download import DownloadResult
from iafd.signature import Signer
from iafd.sources import Release
from iafd.sources.wingetindex import software_key

CONTENT = b"MZ" + b"\x00" * 4096
SHA = hashlib.sha256(CONTENT).hexdigest()

PACKAGES = [
    ("Notepad++.Notepad++", "Notepad++", "8.7.4", "github.com"),
    ("7zip.7zip", "7-Zip", "24.09", "www.7-zip.org"),
    ("VideoLAN.VLC", "VLC media player", "3.0.21", "get.videolan.org"),
    ("Mozilla.Firefox", "Mozilla Firefox (en-US)", "161.0.1", "download-installer.cdn.mozilla.net"),
    ("Mozilla.Firefox.fr", "Mozilla Firefox (fr)", "161.0.1", "download-installer.cdn.mozilla.net"),
    ("Mozilla.Firefox.de", "Mozilla Firefox (de)", "161.0.1", "download-installer.cdn.mozilla.net"),
    (
        "Mozilla.Firefox.ESR",
        "Mozilla Firefox ESR (en-US)",
        "153.8.0",
        "download-installer.cdn.mozilla.net",
    ),
    (
        "Mozilla.Firefox.ESR.fr",
        "Mozilla Firefox ESR (fr)",
        "153.8.0",
        "download-installer.cdn.mozilla.net",
    ),
]
BY_ID = {item[0].casefold(): item for item in PACKAGES}
SIGNER = Signer("CN=Notepad++, O=Notepad++", "CN=DigiCert", "c" * 64, "2028-01-01")


class DemoIndex:
    def search(self, query: str) -> list[dict]:
        words = query.casefold().split()
        return [
            {"id": pid, "name": name, "moniker": "", "version": version}
            for pid, name, version, _ in PACKAGES
            if words and all(word in f"{pid} {name}".casefold() for word in words)
        ][:25]

    def by_names(self, names: list[str]) -> dict[str, dict]:
        keys = {software_key(name): (pid, name, version) for pid, name, version, _ in PACKAGES}
        found = {}
        for name in names:
            match = keys.get(software_key(name))
            if match:
                found[name] = {"id": match[0], "name": match[1], "moniker": "", "version": match[2]}
        return found

    def lookup(self, package_id: str) -> dict | None:
        found = BY_ID.get(str(package_id).casefold())
        if found is None:
            return None
        return {"id": found[0], "name": found[1], "moniker": "", "version": found[2]}

    def editions(self, package_id: str) -> dict | None:
        found = BY_ID.get(package_id.casefold())
        if found is None:
            return None
        root = ".".join(found[0].split(".")[:2])
        family = [item for item in PACKAGES if item[0].startswith(root)]
        channel = found[0].removesuffix(".fr").removesuffix(".de")
        langs = [item for item in family if item[0].rsplit(".", 1)[0] == channel]
        languages = (
            [{"code": "en-US", "id": channel, "version": BY_ID[channel.casefold()][2]}]
            + [
                {"code": item[0].rsplit(".", 1)[1], "id": item[0], "version": item[2]}
                for item in langs
            ]
            if langs
            else []
        )
        channels = [item for item in family if item not in langs]
        return {
            "channel": channel,
            "language": found[0].rsplit(".", 1)[1]
            if found[0] != channel
            else ("en-US" if langs else ""),
            "truncated": False,
            "channels": [
                {"id": pid, "name": name, "version": version} for pid, name, version, _ in channels
            ],
            "languages": languages,
        }


class DemoSources:
    def __init__(self) -> None:
        self.index = DemoIndex()

    def resolve(self, source: dict, languages: tuple[str, ...]) -> Release:
        pid, name, version, host = BY_ID.get(
            str(source.get("package_id", "")).casefold(),
            ("demo.app", "Demo", "1.0.0", "example.com"),
        )
        file_name = f"{name.split()[0].replace('+', 'p')}-{version}-x64.exe"
        return Release(
            "winget",
            version,
            f"https://{host}/releases/{file_name}",
            SHA,
            "exe",
            "2026-11-20",
            {"switches": {"silent": "/S"}, "scope": "machine", "architecture": "x64"},
        )


def install(app) -> None:
    web = app.state.win32
    web.sources = DemoSources()
    web.signer = lambda path, kind: SIGNER

    def fetch(url, job):
        path = job.work_dir / url.rsplit("/", 1)[-1]
        path.write_bytes(CONTENT)
        return DownloadResult(path, path.name, len(CONTENT), SHA, url)

    web.fetch = fetch
    now = datetime.now(UTC)
    iso = lambda moment: moment.isoformat(timespec="seconds").replace("+00:00", "Z")  # noqa: E731
    store = web.store
    store.update_settings({"languages": ["fr-FR", "en-US"]}, "admin@contoso.com", iso(now))
    store.save_win32(
        "notepad-plus-plus-3f2a9c1d",
        {
            "name": "Notepad++",
            "source": {"type": "winget", "package_id": "Notepad++.Notepad++"},
            "app_id": "app-3",
            "lineage": ["app-3"],
            "known": {"version": "8.6.0", "sha256": "a" * 64, "host": "github.com"},
            "pinned": {
                "signer": {"subject": SIGNER.subject, "spki_sha256": SIGNER.spki_sha256},
                "host": "github.com",
            },
            "overrides": {"uninstall_command": '"%ProgramFiles%\\Notepad++\\uninstall.exe" /S'},
            "state": {
                "status": "needs_info",
                "pending": {
                    "version": "8.7.4",
                    "sha256": SHA,
                    "url": "https://notepad-plus-plus.org/npp.8.7.4.Installer.x64.exe",
                    "host": "notepad-plus-plus.org",
                    "released_at": "2026-11-28",
                    "first_seen": iso(now - timedelta(days=3)),
                    "reason": "host_changed",
                },
            },
        },
        "admin@contoso.com",
        iso(now),
    )
    store.save_win32(
        "7-zip-8b41d07e",
        {
            "name": "7-Zip",
            "source": {"type": "winget", "package_id": "7zip.7zip"},
            "app_id": "app-2",
            "lineage": ["app-1", "app-2"],
            "known": {"version": "23.01", "sha256": "b" * 64, "host": "www.7-zip.org"},
            "pinned": {"signer": None, "host": "www.7-zip.org"},
            "state": {
                "status": "pilot",
                "pilot_since": iso(now - timedelta(days=1)),
                "published": [iso(now - timedelta(days=1))],
            },
        },
        "admin@contoso.com",
        iso(now),
    )
