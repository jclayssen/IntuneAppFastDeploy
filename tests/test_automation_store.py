"""The automations file of the config folder: settings, on/off, last check, history."""

import json

import pytest

from iafd.automationstore import RUNS_LIMIT, AutomationStore
from iafd.store import StoreError


@pytest.fixture
def store(tmp_path):
    return AutomationStore(tmp_path / "config")


def test_a_missing_file_reads_as_the_defaults(store):
    assert store.settings() == {
        "daily_at": "06:40",
        "tz": "Europe/Paris",
        "languages": [],
        "winget_excluded": [],
    }
    assert store.is_enabled("removal_sweep")
    assert store.last_done("removal_sweep") is None
    assert store.runs() == []
    assert store.last_pass_day() == ""
    assert not store.path.exists(), "reading writes nothing"


def test_settings_are_validated_and_kept(store):
    saved = store.update_settings({"daily_at": "07:05", "tz": "UTC"}, "admin@x", "2026-12-03")
    assert saved == {"daily_at": "07:05", "tz": "UTC", "languages": [], "winget_excluded": []}
    assert AutomationStore(store.path.parent).settings() == saved


@pytest.mark.parametrize(
    "changes",
    [
        {"daily_at": "25:00"},
        {"daily_at": "7:05"},
        {"daily_at": 705},
        {"tz": "Mars/Olympus"},
        {"tz": "../../etc/passwd"},
        {"tz": ""},
        {"other": 1},
        "not an object",
    ],
)
def test_a_bad_setting_is_refused_and_nothing_written(store, changes):
    with pytest.raises(StoreError) as caught:
        store.update_settings(changes, "admin@x", "2026-12-03")
    assert str(caught.value) == "error.automation_bad_setting"
    assert not store.path.exists()


def test_an_automation_is_switched_off_and_on_with_who_did_it(store):
    store.set_enabled("update_sweep", False, "admin@x", "2026-12-03T10:00:00Z")
    assert not store.is_enabled("update_sweep")
    assert store.is_enabled("removal_sweep")
    record = store.record("update_sweep")
    assert record["updated_by"] == "admin@x"
    assert record["updated_at"] == "2026-12-03T10:00:00Z"
    store.set_enabled("update_sweep", True, "other@x", "2026-12-04T10:00:00Z")
    assert store.is_enabled("update_sweep")


def test_the_last_completed_check_survives_a_new_store(store):
    store.mark_done("removal_sweep", 1_000_000.5)
    assert AutomationStore(store.path.parent).last_done("removal_sweep") == 1_000_000.5
    assert store.last_done("update_sweep") is None


def test_runs_are_kept_newest_first_and_capped(store):
    for number in range(RUNS_LIMIT + 5):
        store.record_run({"automation": "removal_sweep", "started": str(number)})
    runs = store.runs(limit=RUNS_LIMIT + 10)
    assert len(runs) == RUNS_LIMIT
    assert runs[0]["started"] == str(RUNS_LIMIT + 4)
    assert len(store.runs(limit=3)) == 3


def test_the_day_of_the_last_timer_pass_is_kept(store):
    store.mark_pass("2026-12-03")
    assert AutomationStore(store.path.parent).last_pass_day() == "2026-12-03"


def test_a_file_that_is_not_json_is_unreadable(store):
    store.path.parent.mkdir(parents=True)
    store.path.write_text("{not json", encoding="utf-8")
    with pytest.raises(StoreError) as caught:
        store.settings()
    assert str(caught.value) == "error.config_unreadable"


def test_entries_edited_by_hand_into_the_wrong_shape_are_ignored_and_backed_up(store):
    store.path.parent.mkdir(parents=True)
    content = {
        "settings": {"daily_at": "99:99", "tz": 3},
        "automations": {"removal_sweep": "on", "update_sweep": {"enabled": False}},
        "runs": ["x", {"automation": "update_sweep"}],
        "scheduler": [],
    }
    store.path.write_text(json.dumps(content), encoding="utf-8")
    assert store.settings() == {
        "daily_at": "06:40",
        "tz": "Europe/Paris",
        "languages": [],
        "winget_excluded": [],
    }
    assert store.is_enabled("removal_sweep")
    assert not store.is_enabled("update_sweep")
    assert store.runs() == [{"automation": "update_sweep"}]
    assert store.last_pass_day() == ""
    backup = store.path.with_name("automations.json.bak")
    assert json.loads(backup.read_text(encoding="utf-8")) == content


def test_a_stored_last_check_that_is_not_a_number_counts_as_none(store):
    store.path.parent.mkdir(parents=True)
    store.path.write_text(
        json.dumps({"automations": {"removal_sweep": {"last_done": "yesterday"}}}),
        encoding="utf-8",
    )
    assert store.last_done("removal_sweep") is None


# --------------------------------------------------------------------------- app-only


def test_an_automation_runs_as_a_person_until_switched(store):
    assert store.execution("win32_apps") == "delegated"

    store.set_execution("win32_apps", "app", "admin@contoso.com", "2026-12-09T08:00:00Z")

    assert store.execution("win32_apps") == "app"
    record = store.record("win32_apps")
    assert record["execution_by"] == "admin@contoso.com"
    assert record["execution_at"] == "2026-12-09T08:00:00Z"
    assert store.is_enabled("win32_apps")  # the switch on or off is its own


def test_an_unknown_execution_is_refused(store):
    with pytest.raises(StoreError):
        store.set_execution("win32_apps", "root", "admin@contoso.com", "now")


def test_an_execution_damaged_in_the_file_reads_as_a_person(store):
    store.set_execution("win32_apps", "app", "a", "now")
    data = json.loads(store.path.read_text(encoding="utf-8"))
    data["automations"]["win32_apps"]["execution"] = ["app"]
    store.path.write_text(json.dumps(data), encoding="utf-8")

    assert store.execution("win32_apps") == "delegated"


def test_the_tool_identity_is_not_paused_until_someone_pauses_it(store):
    assert store.app_only() == {"paused": False, "by": "", "at": ""}

    store.set_app_only_paused(True, "admin@contoso.com", "2026-12-09T08:00:00Z")

    assert store.app_only() == {
        "paused": True,
        "by": "admin@contoso.com",
        "at": "2026-12-09T08:00:00Z",
    }
    store.set_app_only_paused(False, "other@contoso.com", "later")
    assert store.app_only()["paused"] is False


def test_a_pause_that_cannot_be_read_counts_as_paused(store):
    store.set_app_only_paused(False, "a", "now")
    data = json.loads(store.path.read_text(encoding="utf-8"))
    data["app_only"] = {"paused": "no"}
    store.path.write_text(json.dumps(data), encoding="utf-8")

    assert store.app_only()["paused"] is True
