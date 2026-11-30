"""One-off removal rules end themselves at the first administrator sign-in of the day."""

import dataclasses
import logging
import threading
import time

import pytest
from fastapi.testclient import TestClient

from iafd import web
from iafd.auth import COOKIE
from iafd.config import BASE_PERMISSION, FEATURE_PERMISSIONS
from iafd.removalsweep import CHECK_INTERVAL, Inventory

from .demo import build

JAVA = "Java 8 Update 201 (64-bit)"
JAVA_ENTRY = (JAVA, "8.0.2010.9", "Oracle Corporation")
WINRAR = "WinRAR 5.91 (64-bit)"
(INVENTORY_PERMISSION,) = FEATURE_PERMISSIONS["device_inventory"]


@pytest.fixture
def client():
    with TestClient(build(group_picker=True)) as test_client:
        test_client.headers["X-IAFD"] = "1"
        sweeper = test_client.app.state.removal_sweeper
        # The check runs inside the sign-in, two days after the rules were created.
        sweeper.start = lambda fn: fn()
        sweeper.clock = lambda: time.time() + 2 * 86400
        yield test_client


def sign_in(client):
    response = client.get(
        "/auth/callback", params={"state": "s", "code": "c"}, follow_redirects=False
    )
    assert response.status_code == 302
    return response


def wait(client, job):
    for _ in range(200):
        job = client.get(f"/api/jobs/{job['id']}").json()
        if job["state"] in ("done", "error"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def create_rule(client, name=JAVA, permanent=False, device_ids=None):
    body = {"config": {"names": [name]}, "confirm": name, "permanent": permanent}
    if device_ids:
        body["device_ids"] = device_ids
    else:
        body["targets"] = [{"type": "allDevices"}]
    job = wait(client, client.post("/api/removals", json=body).json())
    assert job["state"] == "done", job
    return job["result"]["removal"]["id"]


def picked_rule(client, device_name="PC-COMPTA-02"):
    """A Java rule aimed at one device picked by name (it gets a device group)."""
    candidates = client.post("/api/removals/devices", json={"config": {"names": [JAVA]}}).json()
    device = next(item for item in candidates["devices"] if item["name"] == device_name)
    return create_rule(client, device_ids=[device["id"]])


def sync(client):
    """The devices check in, then the inventory is read again."""
    client.app.state.intune.sync()
    client.get("/api/inventory/apps", params={"refresh": "true"})


def rule_ids(client):
    return [rule["id"] for rule in client.get("/api/removals").json()["rules"]]


def device_named(intune, name):
    return next(
        device_id for device_id, device in intune.devices.items() if device["deviceName"] == name
    )


def session_of(client):
    return client.app.state.demo_auth.session(None)


# --------------------------------------------------------------------------- which rules end


def test_a_finished_one_off_rule_ends_at_the_next_sign_in(client, caplog):
    caplog.set_level(logging.INFO, logger="iafd.removals")
    intune = client.app.state.intune
    rule_id = create_rule(client)
    sync(client)
    sign_in(client)
    assert rule_id not in intune.apps
    body = client.get("/api/removals").json()
    assert body["rules"] == [] and body["ended"][0]["automatic"] is True
    assert body["ended"][0]["id"] == rule_id
    assert body["ended"][0]["ended_by"] == "admin@example.test"
    assert (
        f"removal rule {rule_id} ({JAVA}) ended automatically: gone from its devices; "
        "check started at the sign-in of admin@example.test"
    ) in caplog.text


def test_software_outside_the_targets_does_not_keep_the_rule(client):
    intune = client.app.state.intune
    rule_id = picked_rule(client, "PC-COMPTA-02")
    assert len(intune.groups) == 1
    sync(client)
    still = [
        intune.devices[d]["deviceName"] for d, s in intune.installed.items() if JAVA_ENTRY in s
    ]
    assert still == ["PC-COMPTA-03"]  # never targeted by the rule
    sign_in(client)
    assert rule_id not in intune.apps and intune.groups == {}
    assert rule_ids(client) == []


def test_a_rule_is_kept_while_a_listed_device_is_pending(client):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    sign_in(client)  # the devices have not checked in yet
    assert rule_ids(client) == [rule_id] and rule_id in intune.apps
    assert client.app.state.removal_sweeper.last_done is not None


def test_a_rule_is_kept_while_a_listed_device_still_has_the_software(client):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    sync(client)
    device = device_named(intune, "PC-COMPTA-02")
    intune.installed[device] = [*intune.installed[device], JAVA_ENTRY]  # installed again
    # Intune still reports the removal done there: only the inventory says otherwise.
    assert client.get(f"/api/removals/{rule_id}").json()["results"]["counts"] == {"removed": 2}
    sign_in(client)
    assert rule_ids(client) == [rule_id] and rule_id in intune.apps


def test_a_rule_is_kept_when_the_removal_failed(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, WINRAR)
    sync(client)
    assert client.get(f"/api/removals/{rule_id}").json()["results"]["counts"] == {"failed": 2}
    # Even once the inventory no longer shows it, a failed removal keeps the rule.
    intune.installed = {
        device: [entry for entry in software if entry[0] != WINRAR]
        for device, software in intune.installed.items()
    }
    sign_in(client)
    assert rule_ids(client) == [rule_id] and rule_id in intune.apps


def test_a_permanent_rule_is_never_ended(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, permanent=True)
    sync(client)
    sign_in(client)
    assert rule_ids(client) == [rule_id] and rule_id in intune.apps


def test_a_young_rule_is_kept(client):
    intune = client.app.state.intune
    client.app.state.removal_sweeper.clock = time.time
    rule_id = create_rule(client)
    sync(client)
    sign_in(client)
    assert rule_ids(client) == [rule_id] and rule_id in intune.apps


def test_a_rule_is_kept_when_intune_refuses_the_report(client, caplog):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    sync(client)
    intune.fail_statuses = True
    sign_in(client)
    assert rule_ids(client) == [rule_id] and rule_id in intune.apps
    assert any(
        record.levelno == logging.WARNING and rule_id in record.getMessage()
        for record in caplog.records
    )
    # One rule's error does not keep the check from counting as done.
    assert client.app.state.removal_sweeper.last_done is not None


def test_a_rule_is_kept_when_only_its_status_report_is_missing(client, caplog):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    sync(client)
    intune.statuses_not_found = True  # the application answers, its report does not
    sign_in(client)
    body = client.get("/api/removals").json()
    assert [rule["id"] for rule in body["rules"]] == [rule_id] and body["ended"] == []
    assert rule_id in intune.apps
    assert any(
        record.levelno == logging.WARNING and rule_id in record.getMessage()
        for record in caplog.records
    )


def test_a_rule_whose_app_is_gone_is_cleaned_up(client):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    del intune.apps[rule_id]  # deleted in the portal
    sign_in(client)
    body = client.get("/api/removals").json()
    assert body["rules"] == []
    assert body["ended"][0]["id"] == rule_id and body["ended"][0]["app_already_gone"] is True


# --------------------------------------------------------------------------- when a check runs


def test_one_check_a_day(client):
    assert CHECK_INTERVAL == 24 * 3600
    sweeper = client.app.state.removal_sweeper
    now = time.time() + 2 * 86400
    sweeper.clock = lambda: now
    sign_in(client)
    assert sweeper.last_done == now
    session = session_of(client)
    assert sweeper.on_sign_in(session) is False
    sweeper.clock = lambda: now + 24 * 3600 - 1
    assert sweeper.on_sign_in(session) is False
    sweeper.clock = lambda: now + 24 * 3600 + 1
    assert sweeper.on_sign_in(session) is True


def test_no_check_without_the_inventory_permission():
    with TestClient(build(permissions=[BASE_PERMISSION])) as locked:
        sweeper = locked.app.state.removal_sweeper
        started = []
        sweeper.start = started.append
        sign_in(locked)
        assert sweeper.last_done is None and sweeper.on_sign_in(session_of(locked)) is False
        assert started == [] and sweeper.running is False


def test_an_inventory_built_from_every_device_is_enough(client):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    sync(client)
    intune.detected_list_empty = True  # a new tenant: the list is built device by device
    sign_in(client)
    assert rule_ids(client) == [] and rule_id not in intune.apps


def test_an_incomplete_inventory_does_not_complete_the_check(client, monkeypatch):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    sync(client)
    monkeypatch.setattr(web, "DEVICE_SCAN_LIMIT", 1)
    intune.detected_list_empty = True
    sign_in(client)
    assert rule_ids(client) == [rule_id] and rule_id in intune.apps
    assert client.app.state.removal_sweeper.last_done is None


def test_a_refused_deletion_stops_the_check_without_completing_it(client):
    intune = client.app.state.intune
    first = create_rule(client)
    second = create_rule(client, "TeamViewer")
    sync(client)
    intune.refuse_app_delete = True
    sign_in(client)
    listed = client.get("/api/removals").json()
    assert sorted(rule["id"] for rule in listed["rules"]) == sorted([first, second])
    assert listed["ended"] == []
    assert client.app.state.removal_sweeper.last_done is None
    # The check stopped at the first refusal: the second rule was not tried.
    assert [call for call in intune.calls if call[0] == "DELETE"] == [("DELETE", f"/{first}")]


def test_a_rule_with_a_group_waits_for_someone_allowed_to_delete_it(client):
    intune = client.app.state.intune
    sweeper = client.app.state.removal_sweeper
    rule_id = picked_rule(client)
    sync(client)
    session = session_of(client)
    inventory_only = frozenset([BASE_PERMISSION, INVENTORY_PERMISSION])
    result = sweeper.run(dataclasses.replace(session, permissions=inventory_only))
    assert result.completed is False and result.ended == []
    assert rule_id in intune.apps and len(intune.groups) == 1
    # Someone allowed to delete the group ends it.
    result = sweeper.run(session)
    assert result.completed is True and [entry["id"] for entry in result.ended] == [rule_id]
    assert rule_id not in intune.apps and intune.groups == {}


def test_two_sign_ins_start_one_check(client):
    sweeper = client.app.state.removal_sweeper
    started = []
    sweeper.start = started.append
    session = session_of(client)
    assert [sweeper.on_sign_in(session), sweeper.on_sign_in(session)] == [True, False]
    assert len(started) == 1 and sweeper.running is True
    started[0]()
    assert sweeper.running is False and sweeper.last_done is not None


def test_the_sign_in_does_not_wait_for_the_check():
    with TestClient(build(group_picker=True)) as client:
        sweeper = client.app.state.removal_sweeper
        reading = threading.Event()
        release = threading.Event()

        def slow_inventory(_session):
            reading.set()
            release.wait(timeout=10)
            return Inventory([], None, True)

        sweeper.read_inventory = slow_inventory
        sign_in(client)
        try:
            assert reading.wait(timeout=10)
            # The sign-in has answered while the check still reads the inventory.
            assert sweeper.running is True and not release.is_set()
            threads = [t for t in threading.enumerate() if t.name == "iafd-removal-sweep"]
            assert len(threads) == 1 and threads[0].daemon
        finally:
            release.set()
            for thread in threading.enumerate():
                if thread.name == "iafd-removal-sweep":
                    thread.join(timeout=10)
        assert sweeper.running is False and sweeper.last_done is None


def test_a_crash_in_a_check_is_logged_and_retried(client, caplog):
    sweeper = client.app.state.removal_sweeper

    def broken(_session):
        raise RuntimeError("a bug")

    sweeper.read_inventory = broken
    sign_in(client)
    assert sweeper.running is False and sweeper.last_done is None
    assert any(
        record.levelno == logging.ERROR and record.exc_info and record.name == "iafd.removals"
        for record in caplog.records
    )
    started = []
    sweeper.start = started.append
    assert sweeper.on_sign_in(session_of(client)) is True and len(started) == 1


def test_a_check_that_cannot_start_leaves_the_sweeper_free(client):
    sweeper = client.app.state.removal_sweeper

    def no_thread(_work):
        raise RuntimeError("can't start new thread")

    sweeper.start = no_thread
    with pytest.raises(RuntimeError):
        sweeper.on_sign_in(session_of(client))
    assert sweeper.running is False


def test_the_sign_in_survives_a_broken_sweeper(client, monkeypatch, caplog):
    def broken(_session):
        raise RuntimeError("a bug")

    monkeypatch.setattr(client.app.state.removal_sweeper, "on_sign_in", broken)
    response = sign_in(client)
    assert response.headers["location"] == "/" and response.cookies.get(COOKIE)
    assert "RuntimeError: a bug" in caplog.text
