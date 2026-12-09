"""One-off removal rules end themselves at the first administrator sign-in of the day."""

import dataclasses
import logging
import threading
import time

import pytest
from fastapi.testclient import TestClient

from iafd import web
from iafd.auth import COOKIE, AuthError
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


def create_rule(client, name=JAVA, permanent=False, device_ids=None, targets=None):
    body = {"config": {"names": [name]}, "confirm": name, "permanent": permanent}
    if device_ids:
        body["device_ids"] = device_ids
    else:
        body["targets"] = targets or [{"type": "allDevices"}]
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


def stamp(moment):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(moment))


def warnings_logged(caplog):
    return [
        record
        for record in caplog.records
        if record.name == "iafd.removals" and record.levelno >= logging.WARNING
    ]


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


def test_a_rule_whose_software_has_too_many_versions_to_read_is_kept(client, caplog, monkeypatch):
    """Past the bound, the devices are not known: the rule is not judged, so it stays."""
    from iafd import publish

    intune = client.app.state.intune
    rule_id = picked_rule(client, "PC-COMPTA-02")
    sync(client)  # the software is left on a device the rule never targeted
    monkeypatch.setattr(publish, "MAX_VERSION_READS", 0)
    sign_in(client)
    assert rule_id in intune.apps and rule_ids(client) == [rule_id]
    assert [r.getMessage() for r in warnings_logged(caplog)] == [
        f"removal rule {rule_id} kept: its software has more than 0 versions whose "
        "devices would be read one by one"
    ]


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


def test_a_picked_device_intune_does_not_list_yet_keeps_the_rule(client):
    intune = client.app.state.intune
    rule_id = picked_rule(client, "PC-COMPTA-02")
    sync(client)
    # Later, a second device that still has the software is picked.
    late = device_named(intune, "PC-COMPTA-03")
    answer = client.post(f"/api/removals/{rule_id}/devices", json={"device_ids": [late]})
    assert answer.status_code == 200
    group_id = answer.json()["rule"]["device_group"]["id"]
    # Intune has not taken the new member into account yet (up to an hour): it only
    # lists the first device, which is done.
    intune.groups[group_id]["members"].discard("obj-" + late)
    results = client.get(f"/api/removals/{rule_id}").json()["results"]
    assert [(row["device"], row["state"]) for row in results["rows"]] == [
        ("PC-COMPTA-02", "removed")
    ]
    sign_in(client)
    assert rule_ids(client) == [rule_id] and rule_id in intune.apps and group_id in intune.groups


@pytest.mark.parametrize("everyone", ["allDevices", "allUsers"])
def test_an_unlisted_device_with_the_software_keeps_a_rule_aimed_at_everyone(client, everyone):
    intune = client.app.state.intune
    sweeper = client.app.state.removal_sweeper
    rule_id = create_rule(client, targets=[{"type": everyone}])
    sync(client)
    # A device gets the software and has not checked in since: Intune does not list it.
    newcomer = device_named(intune, "PC-ATELIER-04")
    intune.installed[newcomer] = [*intune.installed[newcomer], JAVA_ENTRY]
    intune.unlisted_devices.add(newcomer)
    assert client.get(f"/api/removals/{rule_id}").json()["results"]["counts"] == {"removed": 2}
    sign_in(client)
    assert rule_ids(client) == [rule_id] and rule_id in intune.apps
    # Once that device has acted, the rule ends.
    intune.unlisted_devices.clear()
    intune.sync()
    result = sweeper.run(session_of(client))
    assert [entry["id"] for entry in result.ended] == [rule_id] and rule_id not in intune.apps


def change_targets(client, rule_id):
    body = {"targets": [{"type": "allDevices"}, {"type": "allUsers"}]}
    assert client.put(f"/api/removals/{rule_id}/targets", json=body).status_code == 200


def change_settings(client, rule_id):
    body = {"config": {"names": [JAVA], "timeout_seconds": 900}, "confirm": JAVA}
    assert wait(client, client.put(f"/api/removals/{rule_id}", json=body).json())["state"] == "done"


@pytest.mark.parametrize("change", [change_targets, change_settings])
def test_a_rule_changed_less_than_a_day_ago_waits(client, change):
    intune = client.app.state.intune
    sweeper = client.app.state.removal_sweeper
    rule_id = create_rule(client)
    sync(client)
    now = time.time()
    # Created three days ago, changed now.
    sweeper.removals.save({**sweeper.removals.get(rule_id), "created_at": stamp(now - 3 * 86400)})
    change(client, rule_id)
    sweeper.clock = lambda: now + 23 * 3600
    result = sweeper.run(session_of(client))
    assert result.completed is True and result.ended == []
    assert rule_ids(client) == [rule_id] and rule_id in intune.apps
    sweeper.clock = lambda: now + 25 * 3600
    result = sweeper.run(session_of(client))
    assert [entry["id"] for entry in result.ended] == [rule_id] and rule_id not in intune.apps


def test_a_rule_changed_during_the_check_is_judged_again(client):
    intune = client.app.state.intune
    sweeper = client.app.state.removal_sweeper
    rule_id = create_rule(client)
    sync(client)
    judge = sweeper._finished

    def judged_then_changed(graph, rule, inventory):
        finished = judge(graph, rule, inventory)
        assert finished is True
        change_targets(client, rule_id)  # an administrator changes it meanwhile
        return finished

    sweeper._finished = judged_then_changed
    result = sweeper.run(session_of(client))
    assert result.ended == [] and result.completed is True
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


def test_an_incomplete_inventory_does_not_complete_the_check(client, monkeypatch, caplog):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    sync(client)
    monkeypatch.setattr(web, "DEVICE_SCAN_LIMIT", 1)
    intune.detected_list_empty = True
    sign_in(client)
    assert rule_ids(client) == [rule_id] and rule_id in intune.apps
    assert client.app.state.removal_sweeper.last_done is None
    [warning] = warnings_logged(caplog)
    assert warning.getMessage().startswith(
        "removal check not completed: the inventory is incomplete (device scan limit reached)"
    )


def test_an_empty_inventory_does_not_complete_the_check(client, caplog):
    sweeper = client.app.state.removal_sweeper
    sweeper.read_inventory = lambda _session: Inventory([], None, True)
    assert sweeper.run(session_of(client)).completed is False
    [warning] = warnings_logged(caplog)
    assert warning.getMessage().startswith("removal check not completed: the inventory is empty")


def test_a_refused_deletion_stops_the_check_without_completing_it(client):
    intune = client.app.state.intune
    first = create_rule(client)
    second = create_rule(client, "TeamViewer")
    sync(client)
    assigned = {rule_id: list(intune.assignments[rule_id]) for rule_id in (first, second)}
    assert assigned[first] and assigned[second]
    intune.refuse_app_delete = True
    sign_in(client)
    listed = client.get("/api/removals").json()
    assert sorted(rule["id"] for rule in listed["rules"]) == sorted([first, second])
    assert listed["ended"] == []
    assert client.app.state.removal_sweeper.last_done is None
    # The check stopped at the first refusal: the second rule was not tried.
    assert [call for call in intune.calls if call[0] == "DELETE"] == [("DELETE", f"/{first}")]
    # The refused application targets its devices again, as its rule says.
    assert {rule_id: intune.assignments[rule_id] for rule_id in assigned} == assigned
    assert intune.apps[first]["isAssigned"] is True


def test_a_refused_group_deletion_does_not_stop_the_check(client):
    intune = client.app.state.intune
    sweeper = client.app.state.removal_sweeper
    rule_id = picked_rule(client)
    group = client.get(f"/api/removals/{rule_id}").json()["rule"]["device_group"]
    sync(client)
    intune.refuse_group_delete = True
    sign_in(client)
    body = client.get("/api/removals").json()
    assert body["rules"] == [] and rule_id not in intune.apps
    [entry] = body["ended"]
    assert entry["id"] == rule_id and entry["automatic"] is True
    assert entry["group_left"] == group["name"] and group["id"] in intune.groups
    assert sweeper.last_done is not None


@pytest.mark.parametrize("moment", ["before the inventory", "after the inventory"])
def test_a_session_ended_during_a_check_stops_it_without_completing_it(
    client, monkeypatch, caplog, moment
):
    intune = client.app.state.intune
    sweeper = client.app.state.removal_sweeper
    auth = client.app.state.demo_auth
    first = create_rule(client)
    second = create_rule(client, "TeamViewer")
    sync(client)

    def signed_out(_session):
        raise AuthError("error.session_expired")

    read = sweeper.read_inventory
    if moment == "before the inventory":
        # After the role proof of the sign-in, which reads Intune with the same token.
        def sign_out_then_read(session):
            monkeypatch.setattr(auth, "token", signed_out)
            return read(session)

        sweeper.read_inventory = sign_out_then_read
    else:

        def read_then_sign_out(session):
            inventory = read(session)
            monkeypatch.setattr(auth, "token", signed_out)  # logged out meanwhile
            return inventory

        sweeper.read_inventory = read_then_sign_out
    sign_in(client)
    assert sweeper.running is False and sweeper.last_done is None
    monkeypatch.undo()  # signed in again: the list reads Intune too
    assert sorted(rule_ids(client)) == sorted([first, second])
    assert first in intune.apps and second in intune.apps
    # One line says why, without a traceback, instead of one per remaining rule.
    [warning] = warnings_logged(caplog)
    assert warning.exc_info is None and "error.session_expired" in warning.getMessage()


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


def test_a_rule_outside_the_administrators_scope_tags_is_kept(client, caplog):
    """Seen on a real tenant: such an application answers 404, like a deleted one."""
    intune = client.app.state.intune
    rule_id = create_rule(client)
    sync(client)
    groups = dict(intune.groups)
    intune.out_of_scope.add(rule_id)
    sign_in(client)
    body = client.get("/api/removals").json()
    assert [rule["id"] for rule in body["rules"]] == [rule_id] and body["ended"] == []
    assert rule_id in intune.apps and intune.groups == groups
    assert any(
        record.levelno == logging.WARNING and rule_id in record.getMessage()
        for record in caplog.records
    )
