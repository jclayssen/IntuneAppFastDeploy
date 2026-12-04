"""The record of an automated Win32 application, and how the automation store keeps it."""

import json

import pytest

from iafd import win32record
from iafd.automationstore import AutomationStore
from iafd.sources import SourceError
from iafd.store import StoreError

APP = "11111111-2222-3333-4444-555555555555"


def record(**changes) -> dict:
    base = {
        "name": "7-Zip",
        "source": {"type": "winget", "package_id": "7zip.7zip"},
        "app_id": APP,
        "lineage": [APP],
        "known": {"version": "24.09", "sha256": "a" * 64, "host": "github.com"},
        "pinned": {"signer": {"subject": "CN=Igor Pavlov", "spki_sha256": "b" * 64}},
    }
    return {**base, **changes}


def test_a_record_gets_its_defaults():
    found = win32record.clean(record())
    assert found["source"] == {
        "type": "winget",
        "package_id": "7zip.7zip",
        "architecture": "x64",
        "scope": "machine",
    }
    assert found["rollout"] == {"promote_after_days": 3, "min_installed": 1, "max_failed": 0}
    assert found["guards"] == {"min_release_age_hours": 48, "max_publish_per_day": 1}
    assert found["state"]["status"] == "ok"
    assert found["languages"] is None
    assert found["pinned"]["host"] == ""


@pytest.mark.parametrize(
    "source",
    [
        {"type": "github", "repo": "owner/tool", "pattern": "*-x64.msi"},
        {"type": "url", "url": "https://vendor.example/latest.msi"},
    ],
)
def test_the_other_sources_are_kept(source):
    assert win32record.clean(record(source=source))["source"] == source


@pytest.mark.parametrize(
    "changes",
    [
        {"source": {"type": "winget", "package_id": "../7zip"}},
        {"source": {"type": "url", "url": "http://vendor.example/latest.msi"}},
        {"source": {"type": "github", "repo": "owner", "pattern": "*.msi"}},
        {"source": {"type": "ftp"}},
        {"app_id": "../x"},
        {"lineage": [APP] * 11},
        {"known": {"version": "x" * 100}},
        {"overrides": {"rogue": 1}},
        {"languages": "fr; rm"},
        # The guards cannot be turned off.
        {"guards": {"min_release_age_hours": 0}},
        {"guards": {"max_publish_per_day": 50}},
        {"rollout": {"promote_after_days": 0}},
        {"rollout": {"min_installed": 0}},
        {"state": {"status": "published"}},
        {"state": {"pending": {"reason": "because"}}},
        {"state": {"last_error": "boom"}},
        {"name": "x" * 300},
    ],
)
def test_a_field_that_is_not_valid_is_refused(changes):
    with pytest.raises(SourceError):
        win32record.clean(record(**changes))


def test_an_id_is_a_slug_and_random_hex_never_the_source():
    first, second = win32record.new_id("Notepad++ (x64)"), win32record.new_id("Notepad++ (x64)")
    assert first != second
    assert first.startswith("notepad-x64-")
    assert win32record.is_id(first)
    assert not win32record.is_id("../../etc")


def test_the_store_keeps_a_record_beside_the_switch(tmp_path):
    store = AutomationStore(tmp_path)
    automation_id = win32record.new_id("7-Zip")
    store.set_enabled(automation_id, False, "admin", "2026-12-04T10:00:00Z")
    store.save_win32(automation_id, record(), "admin", "2026-12-04T10:01:00Z")
    assert store.win32_record(automation_id)["known"]["version"] == "24.09"
    assert store.is_enabled(automation_id) is False


def test_a_record_is_changed_under_the_lock(tmp_path):
    store = AutomationStore(tmp_path)
    automation_id = win32record.new_id("7-Zip")
    store.save_win32(automation_id, record(), "admin", "now")

    def change(current):
        return {**current, "state": {**current["state"], "status": "ready"}}

    assert store.update_win32(automation_id, change)["state"]["status"] == "ready"
    assert store.update_win32("nope-00000000", change) is None


def test_a_change_that_breaks_the_record_is_refused(tmp_path):
    store = AutomationStore(tmp_path)
    automation_id = win32record.new_id("7-Zip")
    store.save_win32(automation_id, record(), "admin", "now")
    with pytest.raises(StoreError):
        store.update_win32(automation_id, lambda current: {**current, "app_id": "a/b"})
    assert store.win32_record(automation_id)["app_id"] == APP


def test_a_record_that_is_not_valid_on_disk_is_left_out_and_backed_up(tmp_path):
    store = AutomationStore(tmp_path)
    good = win32record.new_id("7-Zip")
    store.save_win32(good, record(), "admin", "now")
    data = json.loads((tmp_path / "automations.json").read_text(encoding="utf-8"))
    data["automations"]["bad-00000000"] = {"win32": record(app_id="a/b")}
    (tmp_path / "automations.json").write_text(json.dumps(data), encoding="utf-8")

    assert list(store.win32_records()) == [good]
    assert list(tmp_path.glob("automations.json.*"))


def test_save_refuses_a_bad_id_or_record(tmp_path):
    store = AutomationStore(tmp_path)
    with pytest.raises(StoreError):
        store.save_win32("../x", record(), "admin", "now")
    with pytest.raises(StoreError):
        store.save_win32(win32record.new_id("x"), record(app_id="a/b"), "admin", "now")
