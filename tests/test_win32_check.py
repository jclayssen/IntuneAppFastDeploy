"""The daily check of an automated application, without a token: each guard and state."""

import hashlib

import pytest

from iafd import win32record
from iafd.automationstore import AutomationStore
from iafd.download import DownloadResult
from iafd.signature import Signer
from iafd.sources import Release, SourceError
from iafd.win32check import CheckTools, Win32Check

APP = "11111111-2222-3333-4444-555555555555"
CODE = "{23170F69-40C1-2702-2409-000001000000}"
DAY = 24 * 3600
NOW = 1_800_000_000.0  # 2027-01-15
CONTENT = b"MZ" + b"\x00" * 64
SHA = hashlib.sha256(CONTENT).hexdigest()
SIGNER = Signer("CN=Igor Pavlov", "CN=CA", "b" * 64, "2028-01-01")


def release(version="24.10", sha256=SHA, released_at="2027-01-01", url=None) -> Release:
    return Release(
        source="winget",
        version=version,
        url=url or f"https://github.com/ip7z/7zip/releases/7z{version}-x64.msi",
        sha256=sha256,
        installer_type="msi",
        released_at=released_at,
        hints={"product_code": CODE, "scope": "machine"},
    )


def analysis(version="24.10") -> dict:
    return {
        "kind": "msi",
        "file_name": f"7z{version}-x64.msi",
        "version": version,
        "publisher": "Igor Pavlov",
        "install_command": f'msiexec /i "7z{version}-x64.msi" /qn',
        "uninstall_command": f"msiexec /x {CODE} /qn",
        "architecture": "x64",
        "msi": {"product_code": CODE, "package_type": "perMachine"},
    }


SNAPSHOT = {
    "id": APP,
    "displayName": "7-Zip 24.09",
    "publisher": "Igor Pavlov",
    "displayVersion": "24.09",
    "setupFilePath": "7z24.09-x64.msi",
    "installCommandLine": 'msiexec /i "7z24.09-x64.msi" /qn',
    "uninstallCommandLine": f"msiexec /x {CODE} /qn",
    "installExperience": {"runAsAccount": "system"},
    "rules": [
        {
            "@odata.type": "#microsoft.graph.win32LobAppProductCodeRule",
            "ruleType": "detection",
            "productCode": CODE,
        }
    ],
}


class World:
    def __init__(self, tmp_path):
        self.store = AutomationStore(tmp_path / "config")
        self.id = win32record.new_id("7-Zip")
        self.release = release()
        self.analysis = analysis()
        self.signer = SIGNER
        self.content = CONTENT
        self.alerts = []
        self.fetched = []
        self.store.save_win32(
            self.id,
            {
                "name": "7-Zip",
                "source": {"type": "winget", "package_id": "7zip.7zip"},
                "app_id": APP,
                "lineage": [APP],
                "known": {"version": "24.09", "sha256": "a" * 64, "host": "github.com"},
                "pinned": {
                    "signer": {"subject": SIGNER.subject, "spki_sha256": SIGNER.spki_sha256},
                    "host": "github.com",
                },
                "snapshot": SNAPSHOT,
                # The tool first saw 24.10 three days ago: past the age guard.
                "state": {
                    "status": "waiting_age",
                    "pending": {"version": "24.10", "first_seen": "2027-01-12T00:00:00Z"},
                },
            },
            "admin",
            "now",
        )
        self.tools = CheckTools(
            resolve=self.resolve,
            fetch=self.fetch,
            analyze=lambda result: self.analysis,
            signer=lambda path, kind: self.signer,
            work_dir=tmp_path / "work",
            clock=lambda: NOW,
            notify=self.alerts.append,
        )
        self.check = Win32Check(self.store, self.tools)

    def resolve(self, source, languages):
        if isinstance(self.release, Exception):
            raise self.release
        return self.release

    def fetch(self, url, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "installer.msi"
        path.write_bytes(self.content)
        self.fetched.append(url)
        sha = hashlib.sha256(self.content).hexdigest()
        return DownloadResult(path, path.name, len(self.content), sha, url)

    def state(self):
        return self.store.win32_record(self.id)["state"]

    def change(self, **fields):
        self.store.update_win32(self.id, lambda current: {**current, **fields})


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def events(world):
    return [(alert.event, alert.key) for alert in world.alerts]


def test_a_newer_version_with_nothing_missing_is_ready(world, tmp_path):
    assert world.check.check(world.id) == "ready"
    pending = world.state()["pending"]
    assert pending["version"] == "24.10"
    assert pending["sha256"] == SHA
    assert pending["missing"] == []
    assert events(world) == [("new_version", "24.10")]
    assert not list((tmp_path / "work").glob("*/*")), "the download is deleted"


def test_a_version_prepared_already_is_not_downloaded_again(world):
    world.check.check(world.id)
    world.check.check(world.id)
    assert len(world.fetched) == 1
    assert len(world.alerts) == 1


def test_the_same_version_is_nothing_to_do(world):
    world.release = release(version="24.09")
    assert world.check.check(world.id) == "ok"
    assert world.fetched == [] and world.alerts == []


def test_an_older_version_is_blocked(world):
    world.release = release(version="23.01")
    assert world.check.check(world.id) == "blocked"
    assert world.state()["pending"]["reason"] == "downgrade"
    assert events(world) == [("blocked", "23.01:downgrade")]
    assert world.fetched == []


def test_a_release_younger_than_the_guard_waits(world):
    world.release = release(released_at="2027-01-14")
    assert world.check.check(world.id) == "waiting_age"
    assert world.fetched == [] and world.alerts == []


def test_a_fixed_link_waits_from_the_first_time_its_version_is_seen(world):
    world.change(
        source={"type": "url", "url": "https://github.com/latest.msi"},
        state={"status": "ok"},  # 24.10 never seen before
    )
    world.release = release(
        version="", released_at="", sha256="", url="https://github.com/latest.msi"
    )
    assert world.check.check(world.id) == "waiting_age"
    first = world.state()["pending"]["first_seen"]
    world.tools.clock = lambda: NOW + 3 * DAY
    assert world.check.check(world.id) == "needs_info"  # no hash from a fixed link
    assert world.state()["pending"]["first_seen"] == first
    assert world.state()["pending"]["reason"] == "hash_unknown"


def test_a_file_that_is_not_the_announced_one_is_blocked(world):
    world.release = release(sha256="c" * 64)
    assert world.check.check(world.id) == "blocked"
    assert world.state()["pending"]["reason"] == "hash_mismatch"


def test_another_signer_is_blocked(world):
    world.signer = Signer("CN=Someone Else", "CN=CA", "b" * 64, "2028-01-01")
    assert world.check.check(world.id) == "blocked"
    assert world.state()["pending"]["reason"] == "signer_changed"


def test_an_unsigned_file_is_blocked_when_a_signer_is_pinned(world):
    world.signer = None
    assert world.check.check(world.id) == "blocked"


def test_a_renewed_certificate_needs_a_confirmation(world):
    world.signer = Signer(SIGNER.subject, "CN=CA", "d" * 64, "2029-01-01")
    assert world.check.check(world.id) == "needs_info"
    assert world.state()["pending"]["reason"] == "signer_renewed"
    assert events(world) == [("needs_info", "24.10:signer_renewed")]


def test_another_host_needs_a_confirmation(world):
    world.release = release(url="https://mirror.example/7z.msi")
    assert world.check.check(world.id) == "needs_info"
    assert world.state()["pending"]["reason"] == "host_changed"
    assert world.state()["pending"]["host"] == "mirror.example"


def test_the_first_publication_needs_a_person(world):
    world.analysis = {**analysis(), "kind": "exe", "msi": None, "uninstall_command": ""}
    world.change(snapshot=None, app_id="", lineage=[])
    assert world.check.check(world.id) == "needs_info"
    assert world.state()["pending"]["reason"] == "first_publication"


def test_an_unsupported_installer_type_is_blocked(world):
    world.release = SourceError("error.source_unsupported_type", "msix")
    assert world.check.check(world.id) == "blocked"
    assert world.state()["pending"]["reason"] == "unsupported_type"


def test_a_source_that_cannot_be_reached_is_an_error_without_an_alert(world):
    world.release = SourceError("error.source_failed", "ConnectError")
    assert world.check.check(world.id) == "error"
    assert world.state()["last_error"] == "error.source_failed"
    assert world.alerts == []


def test_an_application_in_its_pilot_phase_is_left_alone(world):
    world.change(state={"status": "pilot", "pilot_since": "2027-01-14T00:00:00Z"})
    assert world.check.check(world.id) is None
    assert world.fetched == []


def test_an_automation_switched_off_is_not_checked(world):
    world.store.set_enabled(world.id, False, "admin", "now")
    world.check.run_all()
    assert world.fetched == []


def test_the_preferred_languages_reach_the_source(world):
    seen = []
    world.tools.resolve = lambda source, languages: seen.append(languages) or world.release
    world.tools.default_languages = lambda: ("fr-FR",)
    world.check.check(world.id)
    world.change(languages=["de-DE"])
    world.check.check(world.id)
    assert seen == [("fr-FR",), ("de-DE",)]


def test_a_backdated_manifest_date_does_not_skip_the_wait(world):
    world.release = release(version="24.11", released_at="2020-01-01")
    assert world.check.check(world.id) == "waiting_age"


def test_a_github_date_counts_on_its_own(world):
    world.release = Release(**{**world.release.__dict__, "version": "24.11", "source": "github"})
    assert world.check.check(world.id) == "ready"


def test_an_installer_that_cannot_be_read_is_an_error_kept_in_the_state(world):
    def broken(result):
        raise ValueError("not an msi")

    world.tools.analyze = broken
    assert world.check.check(world.id) == "error"
    assert world.state()["last_error"] == "error.source_unreadable"


def test_a_missing_field_says_so_in_its_alert(world):
    world.analysis = {**analysis(), "uninstall_command": ""}
    world.change(snapshot=None)
    world.check.check(world.id)
    assert world.state()["pending"]["reason"] == "missing_fields"
    assert events(world) == [("needs_info", "24.10:missing_fields")]
