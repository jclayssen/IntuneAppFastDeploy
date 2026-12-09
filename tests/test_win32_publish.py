"""Publication at a sign-in, and promotion after the pilot, against the fake Intune."""

import hashlib
from types import SimpleNamespace

import pytest

from iafd import win32record
from iafd.automationstore import AutomationStore
from iafd.config import Settings
from iafd.download import DownloadResult
from iafd.graph import Graph
from iafd.publishflow import PublishFlow
from iafd.store import RemovalStore, RolloutStore, UpdateStore
from iafd.win32publish import Win32Publisher

from .demo import seed
from .fake_intune import BASE, FakeIntune

NOTEPAD = "app-3"
NOW = 1_800_000_000.0
DAY = 24 * 3600
CONTENT = b"MZ" + b"\x00" * 4096
SHA = hashlib.sha256(CONTENT).hexdigest()
OVERRIDES = {
    "detection": {
        "type": "file",
        "path": "%ProgramFiles%\\Notepad++",
        "name": "notepad++.exe",
        "operator": "version_ge",
        "value": "8.6.0",
        "check32": False,
    }
}


class World:
    def __init__(self, tmp_path):
        self.intune = FakeIntune()
        seed(self.intune)
        settings = Settings(tenant_id="t", client_id="c", config_dir=tmp_path / "config")
        config = settings.config_dir
        self.rollout = RolloutStore(config)
        flow = PublishFlow(settings, self.rollout, RemovalStore(config), UpdateStore(config))
        self.store = AutomationStore(config)
        self.alerts = []
        self.content = CONTENT
        self.id = win32record.new_id("Notepad++")
        self.store.save_win32(self.id, self.record(), "admin", "now")
        self.publisher = Win32Publisher(
            self.store,
            flow,
            self.rollout,
            self.graph,
            self.fetch,
            tmp_path / "work",
            notify=self.alerts.append,
        )
        self.publisher.clock = lambda: NOW

    def record(self) -> dict:
        return {
            "name": "Notepad++",
            "source": {"type": "winget", "package_id": "Notepad++.Notepad++"},
            "app_id": NOTEPAD,
            "lineage": [NOTEPAD],
            "known": {"version": "8.6.0"},
            "overrides": OVERRIDES,
            "state": {
                "status": "ready",
                "pending": {
                    "version": "8.7.0",
                    "sha256": SHA,
                    "url": "https://github.com/notepad-plus-plus/npp.8.7.0.Installer.x64.exe",
                    "host": "github.com",
                },
            },
        }

    def graph(self, session):
        return Graph(
            lambda: "test-token", BASE, transport=self.intune.transport(), sleep=lambda _: None
        )

    def fetch(self, url, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / url.rsplit("/", 1)[-1]
        path.write_bytes(self.content)
        sha = hashlib.sha256(self.content).hexdigest()
        return DownloadResult(path, path.name, len(self.content), sha, url)

    def run(self):
        session = SimpleNamespace(login="admin@contoso.test", permissions=[])
        return self.publisher.run(session)

    def saved(self):
        return self.store.win32_record(self.id)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_a_ready_version_is_published_to_the_pilot_at_a_sign_in(world):
    result = world.run()

    assert result.completed
    record = world.saved()
    new_id = record["app_id"]
    assert new_id != NOTEPAD
    assert world.intune.apps[new_id]["displayVersion"] == "8.7.0"
    assert record["lineage"] == [NOTEPAD, new_id]
    assert record["known"] == {"version": "8.7.0", "sha256": SHA, "host": "github.com"}
    assert record["state"]["status"] == "pilot"
    assert record["state"]["pilot_since"].startswith("2027-01-15")
    assert record["snapshot"]["id"] == new_id
    assert [(alert.event, alert.key) for alert in world.alerts] == [("published", "8.7.0")]


def test_a_file_that_changed_since_the_check_is_not_published(world):
    world.content = b"MZ other file"
    world.run()
    assert world.saved()["state"]["status"] == "blocked"
    assert world.saved()["app_id"] == NOTEPAD
    assert [alert.key for alert in world.alerts] == ["8.7.0:hash_mismatch"]


def test_no_more_than_the_daily_cap_is_published(world):
    today = win32record.now_iso(NOW)
    world.store.update_win32(
        world.id,
        lambda current: {**current, "state": {**current["state"], "published": [today]}},
    )
    world.run()
    assert world.saved()["state"]["status"] == "ready"
    assert world.alerts == []


def test_a_field_missing_against_the_application_now_stops_the_publication(world):
    # Someone cleared the uninstall command of the application in Intune since the check.
    world.intune.apps[NOTEPAD]["uninstallCommandLine"] = ""
    world.run()
    state = world.saved()["state"]
    assert state["status"] == "needs_info"
    assert state["pending"]["missing"] == ["uninstall_command"]
    assert world.saved()["app_id"] == NOTEPAD
    assert [alert.key for alert in world.alerts] == ["8.7.0:missing_fields"]


def test_a_switched_off_automation_is_not_published(world):
    world.store.set_enabled(world.id, False, "admin", "now")
    world.run()
    assert world.saved()["state"]["status"] == "ready"


class StatusGraph:
    def __init__(self, states):
        self.states = states

    def device_statuses(self, app_id):
        return [{"installState": state} for state in self.states]

    def close(self):
        pass


def piloted(world, days_ago: float) -> dict:
    since = win32record.now_iso(NOW - days_ago * DAY)

    def change(current):
        state = {**current["state"], "status": "pilot", "pending": None, "pilot_since": since}
        return {**current, "known": {**current["known"], "version": "8.7.0"}, "state": state}

    return world.store.update_win32(world.id, change)


def test_a_pilot_without_failures_goes_to_production(world, monkeypatch):
    promoted = []
    monkeypatch.setattr(
        "iafd.publish.promote", lambda graph, store, app_id: promoted.append(app_id)
    )
    record = piloted(world, 4)
    done = world.publisher.promote(world.id, record, StatusGraph(["installed", "installed"]))
    assert done == "promoted"
    assert promoted == [NOTEPAD]
    assert world.saved()["state"]["status"] == "ok"
    assert [(alert.event, alert.values["installed"]) for alert in world.alerts] == [
        ("promoted", "2")
    ]


@pytest.mark.parametrize(
    ("states", "days"),
    [
        ([], 4),  # no device reported: never taken for success
        (["installed", "failed"], 4),
        (["installed"], 1),  # the pilot has not run long enough
    ],
)
def test_a_pilot_is_not_promoted_without_enough_proof(world, monkeypatch, states, days):
    promoted = []
    monkeypatch.setattr(
        "iafd.publish.promote", lambda graph, store, app_id: promoted.append(app_id)
    )
    record = piloted(world, days)
    world.publisher.promote(world.id, record, StatusGraph(states))
    assert promoted == []
    assert world.saved()["state"]["status"] == "pilot"


def test_a_failure_after_intune_took_the_version_never_publishes_it_twice(world, monkeypatch):
    from iafd.graph import GraphError

    real = Graph.get_app

    def broken(self, app_id):
        if app_id != NOTEPAD:  # the new version, read back for the snapshot
            raise GraphError(503, "Unavailable", "")
        return real(self, app_id)

    monkeypatch.setattr(Graph, "get_app", broken)
    world.run()
    record = world.saved()
    assert record["app_id"] != NOTEPAD, "the publication is recorded before anything else"
    assert record["state"]["status"] == "pilot"
    assert record["snapshot"] is None
    monkeypatch.undo()
    apps = len(world.intune.apps)
    world.run()
    assert len(world.intune.apps) == apps


def test_a_record_that_changed_since_the_run_started_is_not_published(world):
    def stale(automation_id, record, graph, login, app=False):
        world.store.update_win32(
            automation_id,
            lambda current: {**current, "state": {**current["state"], "status": "blocked"}},
        )
        return original(automation_id, record, graph, login, app=app)

    original = world.publisher.publish
    world.publisher.publish = stale
    world.run()
    assert world.saved()["app_id"] == NOTEPAD
    assert world.saved()["state"]["status"] == "blocked"


def test_a_version_not_newer_than_the_published_one_is_not_published(world):
    world.store.update_win32(
        world.id, lambda current: {**current, "known": {**current["known"], "version": "8.7.0"}}
    )
    world.run()
    assert world.saved()["app_id"] == NOTEPAD


def test_the_tool_publishing_alone_keeps_the_older_versions(world, monkeypatch):
    forms = []
    publish = world.publisher.flow.publish

    def spy(job, form, plan, graph, saved_by):
        forms.append(form)
        return publish(job, form, plan, graph, saved_by=saved_by)

    monkeypatch.setattr(world.publisher.flow, "publish", spy)
    session = SimpleNamespace(login="app:win32_apps", permissions=[], kind="app")

    result = world.publisher.run(session)

    assert result.completed
    assert world.saved()["state"]["status"] == "pilot"
    (form,) = forms
    assert form["cleanup_old"] is False
    assert not [call for call in world.intune.calls if call[0] == "DELETE"]
    (alert,) = world.alerts
    assert alert.values["who"] == "app:win32_apps"


def test_a_person_publishing_still_cleans_the_older_versions_they_reviewed(world, monkeypatch):
    forms = []
    publish = world.publisher.flow.publish

    def spy(job, form, plan, graph, saved_by):
        forms.append(form)
        return publish(job, form, plan, graph, saved_by=saved_by)

    monkeypatch.setattr(world.publisher.flow, "publish", spy)
    world.run()

    (form,) = forms
    assert form.get("cleanup_old", True) is True


@pytest.mark.parametrize("refusal", ["no_intune_role", "refuse_app_create"])
def test_a_refusal_by_intune_leaves_the_record_as_it_was(world, refusal):
    """The person who signed in lacks the role: nothing is written, the next one tries."""
    setattr(world.intune, refusal, True)
    before = world.saved()

    result = world.run()

    assert result.completed is False
    assert world.saved() == before
    assert world.saved()["state"]["status"] == "ready"
    assert world.alerts == []


def test_a_refusal_during_a_promotion_leaves_the_record_as_it_was(world):
    record = piloted(world, days_ago=30)
    world.intune.no_intune_role = True

    result = world.run()

    assert result.completed is False
    assert world.saved() == record


def test_one_refused_automation_does_not_stop_the_next(world):
    """A role whose scope leaves one application out: that one waits, the others run."""
    other = win32record.new_id("7-Zip")
    since = win32record.now_iso(NOW - 30 * DAY)
    world.store.save_win32(
        other,
        {
            **world.record(),
            "name": "7-Zip",
            "app_id": "app-1",
            "lineage": ["app-1"],
            "known": {"version": "24.08"},
            "state": {"status": "pilot", "pending": None, "pilot_since": since},
        },
        "admin",
        "now",
    )
    # Saved again so that the refused one comes first.
    world.store.forget(world.id)
    world.store.save_win32(world.id, world.record(), "admin", "now")
    assert list(world.store.win32_records()) == [other, world.id]
    world.intune.refused_apps = {"app-1"}
    refused_before = world.store.win32_record(other)

    result = world.run()

    assert result.completed is False
    assert world.store.win32_record(other) == refused_before
    assert world.saved()["state"]["status"] == "pilot"  # the next one was published
