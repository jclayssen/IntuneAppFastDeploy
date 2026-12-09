"""A new instance reads back from Intune the removal rules another instance made."""

import base64
import json
import logging
import time

import pytest
from fastapi.testclient import TestClient

from iafd import removal, removalsync
from iafd.graph import Graph
from iafd.store import RemovalStore

from .demo import BASE, build

JAVA = "Java 8 Update 201 (64-bit)"
ONE_OFF = removal.DURATIONS[False]
PERMANENT = removal.DURATIONS[True]
LEGACY = (
    f"Removes this software from the devices: {JAVA}. "
    "Created by IntuneAppFastDeploy; assign it with the Uninstall intent only."
)


@pytest.fixture
def client():
    with TestClient(build()) as test_client:
        test_client.headers["X-IAFD"] = "1"
        sweeper = test_client.app.state.removal_sweeper
        sweeper.start = lambda fn: fn()  # the check runs inside the sign-in
        yield test_client


def wait(client, job):
    for _ in range(200):
        job = client.get(f"/api/jobs/{job['id']}").json()
        if job["state"] in ("done", "error"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def create_rule(client, name=JAVA, permanent=False, devices=(), targets=None):
    body = {"config": {"names": [name]}, "confirm": name, "permanent": permanent}
    if devices:
        candidates = client.post("/api/removals/devices", json={"config": {"names": [name]}})
        by_name = {item["name"]: item["id"] for item in candidates.json()["devices"]}
        body["device_ids"] = [by_name[device] for device in devices]
    else:
        body["targets"] = targets or [{"type": "allDevices"}]
    job = wait(client, client.post("/api/removals", json=body).json())
    assert job["state"] == "done", job
    return job["result"]["removal"]["id"]


def stored(client) -> dict:
    path = client.app.state.settings.config_dir / "removals.json"
    return json.loads(path.read_text("utf-8"))["rules"]


def session_data(client) -> dict:
    return client.app.state.demo_auth.session(None).data


def new_instance(client):
    """Same tenant, empty configuration folder: what a new container sees."""
    (client.app.state.settings.config_dir / "removals.json").unlink()
    session_data(client).pop("removals_recovered", None)
    client.app.state.removal_sweeper.last_done = None


def sign_in(client, days_later: float):
    client.app.state.removal_sweeper.clock = lambda: time.time() + days_later * 86400
    response = client.get(
        "/auth/callback", params={"state": "s", "code": "c"}, follow_redirects=False
    )
    assert response.status_code == 302


def removals(client) -> dict:
    """What the Removals section shows when it opens: the rules, read back first."""
    return client.post("/api/removals/recover").json()


def graph_of(client) -> Graph:
    return Graph(
        lambda: "test-token", BASE, transport=client.app.state.intune.transport(), sleep=lambda _: 0
    )


# --------------------------------------------------------------------------- what Intune holds


def test_the_description_starts_with_the_duration_and_says_it_back():
    config = removal.clean_config({"names": [JAVA]})
    assert removal.description(config, False).startswith(ONE_OFF)
    assert removal.description(config, True).startswith(PERMANENT)
    assert removal.duration_of(removal.description(config, False)) is False
    assert removal.duration_of(removal.description(config, True)) is True
    # Fifty long names are cut at 1000 characters: the duration comes first, it stays.
    many = removal.clean_config({"names": [f"{n:03d} " + "x" * 290 for n in range(50)]})
    assert len(removal.description(many, False)) == 1000
    assert removal.duration_of(removal.description(many, False)) is False


@pytest.mark.parametrize("text", [LEGACY, "", None, 42, "one-off removal", "Notes " + ONE_OFF])
def test_a_description_that_does_not_say_leaves_the_duration_unknown(text):
    assert removal.duration_of(text) is None


def test_a_rule_of_unknown_duration_keeps_the_old_description():
    config = removal.clean_config({"names": [JAVA]})
    assert removal.description(config, None) == LEGACY
    assert removal.description(config, "yes") == LEGACY  # a hand-edited file


def test_the_settings_are_read_back_from_the_detection_script():
    config = removal.clean_config(
        {"names": [JAVA, "Java 8"], "kind": "machine", "versions": {"mode": "below", "value": "9"}}
    )
    assert removal.config_from_rules([removal.detection_rule(config)]) == config


def script_rule(text: str, rule_type: str = "detection") -> dict:
    content = base64.b64encode(text.encode("utf-8-sig")).decode()
    return {"@odata.type": removal.SCRIPT_RULE, "ruleType": rule_type, "scriptContent": content}


def config_line(payload) -> str:
    encoded = base64.b64encode(json.dumps(payload).encode()).decode()
    return f"$ConfigBase64 = '{encoded}'\r\n"


@pytest.mark.parametrize(
    "rules",
    [
        [],
        [script_rule("Write-Output 'present'")],
        [script_rule("not base64 at all", "detection") | {"scriptContent": "%%%"}],
        [script_rule(config_line({"names": [JAVA]}), "requirement")],
        [script_rule(config_line({"names": []}))],  # refused by clean_config
        [script_rule(config_line([JAVA]))],
        [script_rule("$ConfigBase64 = 'bm90IGpzb24='")],  # "not json"
        [script_rule(config_line({"names": [JAVA]}) * 2)],
        [script_rule(config_line({"names": [JAVA]})), script_rule(config_line({"names": ["X"]}))],
    ],
)
def test_a_script_that_is_not_the_tools_gives_no_settings(rules):
    assert removal.config_from_rules(rules) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-11-28T23:10:54.1234567Z", "2026-11-28T23:10:54Z"),
        ("2026-11-28T23:10:54Z", "2026-11-28T23:10:54Z"),
        ("2026-13-40T99:99:99Z", None),
        ("yesterday", None),
        ("", None),
        (None, None),
    ],
)
def test_graph_dates_are_written_like_the_rules_write_theirs(value, expected):
    assert removal.stamp_of(value) == expected


def test_only_the_tools_removal_applications_are_read_back():
    assert removal.is_removal_app({"publisher": "IntuneAppFastDeploy", "name": "Removal - X"})
    assert not removal.is_removal_app({"publisher": "Contoso", "name": "Removal - X"})
    assert not removal.is_removal_app({"publisher": "IntuneAppFastDeploy", "name": "7-Zip"})


def test_an_incomplete_rule_never_ends_by_itself():
    rule = {"permanent": False, "created_at": "2026-01-01T00:00:00Z", "incomplete": True}
    assert removal.auto_end_eligible(rule, time.time()) is False
    assert removal.auto_end_eligible({**rule, "incomplete": False}, time.time()) is True


def test_the_store_adopts_only_rules_it_does_not_know(tmp_path):
    store = RemovalStore(tmp_path)
    assert store.adopt({"id": "a", "label": "A"}) is True
    assert store.adopt({"id": "a", "label": "other"}) is False
    assert store.get("a")["label"] == "A"
    store.end("a", {"id": "a"})
    assert store.adopt({"id": "a", "label": "A"}) is False  # ended here: never read back
    assert store.known_ids() == {"a"}
    store.save({"id": "b", "label": "B"})
    assert store.replace({"id": "b", "label": "old"}, {"id": "b", "label": "C"}) is False
    assert store.replace({"id": "b", "label": "B"}, {"id": "b", "label": "C"}) is True
    assert store.get("b")["label"] == "C"


# --------------------------------------------------------------------------- a new instance


def test_a_new_instance_shows_the_rules_another_one_made(client):
    one_off = create_rule(client, devices=["PC-COMPTA-02"])
    permanent = create_rule(client, "TeamViewer", permanent=True)
    before = stored(client)
    assert client.app.state.intune.apps[one_off]["description"].startswith(ONE_OFF)

    new_instance(client)
    body = removals(client)
    assert body["unreadable"] == [] and body["recovery_error"] == ""
    after = {rule["id"]: rule for rule in body["rules"]}
    assert set(after) == {one_off, permanent}
    for rule_id, rule in after.items():
        for key in ("app_id", "label", "config", "targets", "permanent", "device_group"):
            assert rule.get(key) == before[rule_id].get(key), key
        assert rule["created_at"] == "2026-11-28T23:10:54Z"  # when Intune created the app
        assert rule["created_by"] == "" and rule["recovered_at"] == rule["changed_at"]
        assert "incomplete" not in rule
    assert after[one_off]["permanent"] is False and after[permanent]["permanent"] is True
    assert [d["name"] for d in after[one_off]["device_group"]["devices"]] == ["PC-COMPTA-02"]
    assert set(stored(client)) == {one_off, permanent}


def test_a_rule_read_back_ends_by_itself_once_a_day_has_passed(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, devices=["PC-COMPTA-02"])
    intune.sync()
    client.get("/api/inventory/apps", params={"refresh": "true"})
    new_instance(client)

    # Read back at the sign-in, and counted as changed then: it waits.
    sign_in(client, days_later=0.5)
    assert [rule["id"] for rule in removals(client)["rules"]] == [rule_id]
    assert rule_id in intune.apps

    client.app.state.removal_sweeper.last_done = None
    sign_in(client, days_later=1.5)
    body = removals(client)
    assert body["rules"] == [] and body["ended"][0]["id"] == rule_id
    assert rule_id not in intune.apps and intune.groups == {}  # its device group went too


def test_an_application_published_before_the_duration_was_written_never_ends(client):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    intune.apps[rule_id]["description"] = LEGACY
    intune.sync()
    client.get("/api/inventory/apps", params={"refresh": "true"})
    new_instance(client)

    sign_in(client, days_later=3)
    [rule] = removals(client)["rules"]
    assert rule["id"] == rule_id and rule["permanent"] is None
    assert rule_id in intune.apps

    # Changing its settings leaves the duration as unknown as it was.
    body = {"config": {"names": [JAVA, "Java 8"]}, "confirm": f"{JAVA} +1"}
    assert wait(client, client.put(f"/api/removals/{rule_id}", json=body).json())["state"] == "done"
    assert intune.apps[rule_id]["description"].startswith("Removes this software")


def test_changing_a_rule_keeps_its_duration_in_intune(client):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    body = {"config": {"names": [JAVA, "Java 8"]}, "confirm": f"{JAVA} +1"}
    assert wait(client, client.put(f"/api/removals/{rule_id}", json=body).json())["state"] == "done"
    assert intune.apps[rule_id]["description"].startswith(ONE_OFF)


def test_without_the_group_permissions_a_rule_with_groups_waits_to_be_completed(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, devices=["PC-COMPTA-02"])
    before = stored(client)[rule_id]
    new_instance(client)
    store = RemovalStore(client.app.state.settings.config_dir)
    graph = graph_of(client)
    try:
        found = removalsync.recover(graph, store, can_groups=False)
        [rule] = found.adopted
        assert rule["incomplete"] is True and "device_group" not in rule
        assert rule["targets"] == [
            {"type": "group", "id": before["device_group"]["id"], "name": ""}
        ]
        assert not any(path.startswith("/groups") for _, path in intune.calls[-3:])

        # Someone allowed to read the groups completes it, and only it.
        store.save({**store.get(rule_id), "created_by": "kept@example.test"})
        assert removalsync.recover(graph, store, can_groups=True).adopted == []
    finally:
        graph.close()
    completed = store.get(rule_id)
    assert "incomplete" not in completed and completed["created_by"] == "kept@example.test"
    assert completed["device_group"] == before["device_group"]
    assert completed["targets"] == before["targets"]


def test_a_group_that_cannot_be_read_leaves_the_rule_incomplete(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, devices=["PC-COMPTA-02"])
    intune.refuse_group_read = True
    new_instance(client)
    [rule] = removals(client)["rules"]
    assert rule["id"] == rule_id and rule["incomplete"] is True


def test_a_deleted_group_is_kept_as_a_target_without_a_name(client):
    intune = client.app.state.intune
    group = "33333333-3333-3333-3333-333333333333"
    rule_id = create_rule(client, targets=[{"type": "group", "id": group}])
    new_instance(client)
    [rule] = removals(client)["rules"]
    assert rule["id"] == rule_id and "incomplete" not in rule
    assert rule["targets"] == [{"type": "group", "id": group, "name": ""}]
    assert intune.groups == {}


def test_a_known_group_gets_its_name_back(client):
    group = "55555555-5555-5555-5555-000000000001"
    create_rule(client, targets=[{"type": "group", "id": group}])
    new_instance(client)
    [rule] = removals(client)["rules"]
    assert rule["targets"] == [{"type": "group", "id": group, "name": "Pilot - IT team"}]
    assert "device_group" not in rule  # not the tool's: its nickname says so


def test_an_application_whose_script_was_changed_is_named_not_guessed(client, caplog):
    caplog.set_level(logging.WARNING, logger="iafd.removals")
    intune = client.app.state.intune
    rule_id = create_rule(client)
    intune.apps[rule_id]["rules"] = [script_rule("Write-Output 'present'")]
    new_instance(client)
    body = removals(client)
    assert body["rules"] == [] and body["unreadable"] == [f"Removal - {JAVA}"]
    assert f"removal application {rule_id} not read back" in caplog.text


def test_other_applications_are_left_alone(client):
    intune = client.app.state.intune
    before = len(intune.calls)
    assert removals(client)["rules"] == []
    reads = [path for method, path in intune.calls[before:] if method == "GET" and path != ""]
    assert reads == []  # no removal application: none was opened


def test_listing_the_rules_writes_nothing_and_reading_them_back_is_a_post(client):
    """A GET only reads: the rules another instance made are read back by a POST."""
    rule_id = create_rule(client)
    new_instance(client)
    path = client.app.state.settings.config_dir / "removals.json"

    listed = client.get("/api/removals").json()

    assert listed["rules"] == [] and not path.exists()
    unasked = client.post("/api/removals/recover", headers={"X-IAFD": ""})
    assert unasked.status_code == 403 and not path.exists()
    assert [rule["id"] for rule in removals(client)["rules"]] == [rule_id]
    assert [rule["id"] for rule in client.get("/api/removals").json()["rules"]] == [rule_id]


def test_intune_is_read_again_only_after_a_few_minutes(client):
    intune = client.app.state.intune
    removals(client)
    before = len(intune.calls)
    removals(client)
    assert [call for call in intune.calls[before:] if call == ("GET", "")] == []


def test_the_rules_of_the_folder_are_shown_when_intune_cannot_be_read(client, caplog):
    rule_id = create_rule(client)
    client.app.state.intune.refuse_win32_list = True
    body = removals(client)
    assert [rule["id"] for rule in body["rules"]] == [rule_id]
    assert body["recovery_error"] == "error.graph"
    assert "removal rules not read back from Intune (HTTP 503" in caplog.text
    # Not asked again at every opening while Intune refuses...
    intune = client.app.state.intune
    before = len(intune.calls)
    assert removals(client)["recovery_error"] == "error.graph"
    assert len(intune.calls) == before
    # ...but a minute later, not five.
    entry = session_data(client)["removals_recovered"]
    assert 0 < entry["until"] - time.time() <= 60
    entry["until"] = 0
    intune.refuse_win32_list = False
    assert removals(client)["recovery_error"] == ""


def test_a_check_that_cannot_read_intune_is_not_complete(client, caplog):
    intune = client.app.state.intune
    create_rule(client)
    intune.refuse_win32_list = True
    sign_in(client, days_later=2)
    sweeper = client.app.state.removal_sweeper
    assert sweeper.last_done is None  # the next sign-in tries again
    assert "removal rules not read back from Intune" in caplog.text


# --------------------------------------------------------------------------- review follow-ups


def same(rule, **changes):
    return removal.same_for_ending(rule, {**rule, **changes})


def test_a_rule_read_again_is_the_same_only_if_what_decides_the_end_is():
    group = {"id": "G1", "name": "g", "devices": [{"id": "D1", "name": "a"}]}
    rule = {
        "config": removal.clean_config({"names": [JAVA]}),
        "permanent": False,
        "targets": [{"type": "group", "id": "g1", "name": "g"}],
        "device_group": group,
    }
    assert same(rule, targets=[{"type": "group", "id": "G1", "name": "renamed"}])
    assert same(rule, device_group={**group, "devices": [{"id": "d1", "name": "b"}]})
    assert same(rule, permanent=None)  # Intune does not say: the stored duration holds
    assert not same(rule, permanent=True)
    assert not same(rule, config=removal.clean_config({"names": [JAVA, "Java 8"]}))
    assert not same(rule, targets=[{"type": "allDevices"}])
    assert not same(rule, device_group={**group, "devices": [{"id": "D1"}, {"id": "D2"}]})
    assert not same(rule, incomplete=True)  # its device group cannot be checked
    plain = {key: value for key, value in rule.items() if key != "device_group"}
    assert removal.same_for_ending(plain, {**plain, "incomplete": True})


def removal_app(intune, **fields):
    """A removal application as another instance publishes it."""
    body = removal.app_body({"names": ["Zoom Workplace"]}, False)
    return intune.add_app(**body, **fields)


def test_an_application_still_being_published_is_left_for_later(client):
    intune = client.app.state.intune
    removal_app(intune, createdDateTime="2026-11-01T08:00:00Z")  # not committed yet
    now = time.strftime("%Y-%m-%dT%H:%M:%S.0000000Z", time.gmtime())
    removal_app(intune, committedContentVersion="1", createdDateTime=now)
    assert removals(client)["rules"] == []
    old = removal_app(intune, committedContentVersion="1", createdDateTime="2026-11-01T08:00:00Z")
    session_data(client).pop("removals_recovered")
    assert [rule["id"] for rule in removals(client)["rules"]] == [old["id"]]


def test_a_device_enrolled_twice_is_known_under_both_records(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, devices=["PC-COMPTA-02"])
    again = intune.add_device("PC-COMPTA-02", "compta@example.test", [])
    first = next(d for d in intune.devices.values() if d["deviceName"] == "PC-COMPTA-02")
    again["azureADDeviceId"] = first["azureADDeviceId"]
    new_instance(client)
    [rule] = removals(client)["rules"]
    assert rule["id"] == rule_id
    assert sorted(d["id"] for d in rule["device_group"]["devices"]) == [first["id"], again["id"]]


def test_a_rule_another_instance_changed_is_not_ended_on_an_old_copy(client, caplog):
    caplog.set_level(logging.INFO, logger="iafd.removals")
    intune = client.app.state.intune
    rule_id = create_rule(client, devices=["PC-COMPTA-02"])
    intune.sync()
    client.get("/api/inventory/apps", params={"refresh": "true"})
    new_instance(client)
    [rule] = removals(client)["rules"]

    # The first instance picks PC-COMPTA-03 too; Intune does not list it yet.
    third = next(d for d, v in intune.devices.items() if v["deviceName"] == "PC-COMPTA-03")
    intune.groups[rule["device_group"]["id"]]["members"].add("obj-" + third)
    intune.unlisted_devices.add(third)

    sign_in(client, days_later=2)
    assert rule_id in intune.apps and intune.groups  # nothing deleted
    [kept] = removals(client)["rules"]
    assert sorted(d["name"] for d in kept["device_group"]["devices"]) == [
        "PC-COMPTA-02",
        "PC-COMPTA-03",
    ]
    assert f"removal rule {rule_id} was changed in Intune since it was stored: kept" in caplog.text

    # A day later, the device it now knows about still has the software: kept again.
    client.app.state.removal_sweeper.last_done = None
    sign_in(client, days_later=4)
    assert [r["id"] for r in removals(client)["rules"]] == [rule_id]


def test_a_rule_whose_targets_changed_elsewhere_is_kept(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, devices=["PC-COMPTA-02"])
    intune.sync()
    client.get("/api/inventory/apps", params={"refresh": "true"})
    # Another instance aims it at every device; one of them has not checked in yet.
    intune.assignments[rule_id] = [
        {
            "id": "as-0",
            "intent": "uninstall",
            "target": {"@odata.type": "#microsoft.graph.allDevicesAssignmentTarget"},
        }
    ]
    intune.unlisted_devices.add(
        next(d for d, v in intune.devices.items() if v["deviceName"] == "PC-COMPTA-03")
    )
    sign_in(client, days_later=2)
    [kept] = removals(client)["rules"]
    assert kept["id"] == rule_id and kept["targets"] == [{"type": "allDevices"}]


def test_picking_devices_on_a_rule_read_back_without_its_groups_reuses_its_group(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, devices=["PC-COMPTA-02"])
    new_instance(client)
    store = RemovalStore(client.app.state.settings.config_dir)
    graph = graph_of(client)
    try:
        removalsync.recover(graph, store, can_groups=False)
    finally:
        graph.close()
    assert store.get(rule_id)["incomplete"] is True
    candidates = client.get(f"/api/removals/{rule_id}/devices").json()["devices"]
    third = next(d["id"] for d in candidates if d["name"] == "PC-COMPTA-03")
    picked = client.post(f"/api/removals/{rule_id}/devices", json={"device_ids": [third]})
    assert picked.status_code == 200, picked.json()
    assert len(intune.groups) == 1  # the group it had, not a second one
    rule = store.get(rule_id)
    assert "incomplete" not in rule
    assert sorted(d["name"] for d in rule["device_group"]["devices"]) == [
        "PC-COMPTA-02",
        "PC-COMPTA-03",
    ]


def test_picking_devices_is_refused_while_the_groups_cannot_be_read(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, devices=["PC-COMPTA-02"])
    new_instance(client)
    intune.refuse_group_read = True
    assert removals(client)["rules"][0]["incomplete"] is True
    candidates = client.get(f"/api/removals/{rule_id}/devices").json()["devices"]
    third = next(d["id"] for d in candidates if d["name"] == "PC-COMPTA-03")
    refused = client.post(f"/api/removals/{rule_id}/devices", json={"device_ids": [third]})
    assert refused.json()["error"]["code"] == "error.removal_incomplete"
    assert len(intune.groups) == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("description", "Laptops of the accounting team"),
        ("groupTypes", ["DynamicMembership"]),
        ("mailEnabled", True),
        ("securityEnabled", False),
    ],
)
def test_a_group_the_tool_did_not_make_as_it_makes_its_own_is_never_its_device_group(
    client, field, value
):
    """Name and nickname can be copied: the description and the kind of group must match too."""
    intune = client.app.state.intune
    create_rule(client, devices=["PC-COMPTA-02"])
    [group] = intune.groups.values()
    group[field] = value
    new_instance(client)
    [rule] = removals(client)["rules"]
    assert "device_group" not in rule


def test_two_groups_that_both_look_like_its_device_group_leave_it_without_one(client, caplog):
    """Which one the tool made cannot be told: neither is taken, so neither is ever deleted."""
    caplog.set_level(logging.WARNING, logger="iafd.removals")
    intune = client.app.state.intune
    rule_id = create_rule(client, devices=["PC-COMPTA-02"])
    [(group_id, group)] = intune.groups.items()
    twin_id = "44444444-4444-4444-4444-999999999999"
    intune.groups[twin_id] = {**group, "members": set()}
    [assignment] = intune.assignments[rule_id]
    intune.assignments[rule_id].append(
        {**assignment, "id": "twin", "target": {**assignment["target"], "groupId": twin_id}}
    )
    new_instance(client)

    [rule] = removals(client)["rules"]

    assert "device_group" not in rule
    assert {target["id"] for target in rule["targets"]} == {group_id, twin_id}
    assert f"removal application {rule_id}: several groups look like its device group" in (
        caplog.text
    )


def test_a_group_named_like_the_tools_but_not_its_own_is_never_its_device_group(client):
    intune = client.app.state.intune
    create_rule(client, devices=["PC-COMPTA-02"])
    [group] = intune.groups.values()
    group["name"] = "Accounting laptops"  # renamed: the nickname alone is not enough
    new_instance(client)
    [rule] = removals(client)["rules"]
    assert "device_group" not in rule


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("uninstallCommandLine", r"cmd.exe /c C:\Users\Public\other.exe"),
        ("installCommandLine", r"cmd.exe /c C:\Users\Public\other.exe"),
        ("setupFilePath", "other.ps1"),
    ],
)
def test_an_application_whose_commands_are_not_the_tools_is_not_adopted(client, field, value):
    """Its script may read as the tool's, but Intune would run another command."""
    intune = client.app.state.intune
    app = removal_app(intune, committedContentVersion="1", createdDateTime="2026-11-01T08:00:00Z")
    intune.apps[app["id"]][field] = value

    body = removals(client)

    assert body["rules"] == [] and body["unreadable"] == ["Removal - Zoom Workplace"]


def test_an_application_that_would_remove_protected_software_is_not_adopted(client):
    intune = client.app.state.intune
    body = removal.app_body({"names": ["Microsoft Edge"]}, False)
    intune.add_app(**body, committedContentVersion="1", createdDateTime="2026-11-01T08:00:00Z")

    result = removals(client)

    assert result["rules"] == [] and result["unreadable"] == ["Removal - Microsoft Edge"]


def test_a_rule_whose_script_file_kept_an_older_name_is_still_read_back(client):
    """The names of a rule may change: Intune may keep the file name it was given first."""
    intune = client.app.state.intune
    app = removal_app(intune, committedContentVersion="1", createdDateTime="2026-11-01T08:00:00Z")
    old = "Remove-zoom.ps1"
    intune.apps[app["id"]]["setupFilePath"] = old
    intune.apps[app["id"]]["uninstallCommandLine"] = (
        "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass "
        f'-File "{old}" -Mode Uninstall'
    )

    assert [rule["id"] for rule in removals(client)["rules"]] == [app["id"]]


def test_a_rule_whose_commands_were_changed_in_intune_never_ends_by_itself(client):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    rule = stored(client)[rule_id]
    intune.apps[rule_id]["uninstallCommandLine"] = r"cmd.exe /c C:\Users\Public\other.exe"
    graph = graph_of(client)
    try:
        store = RemovalStore(client.app.state.settings.config_dir)
        assert removalsync.still_as_stored(graph, store, rule, True) is False
    finally:
        graph.close()


# --------------------------------------------------------------------------- a stored device group


def read_again(client, rule) -> bool:
    graph = graph_of(client)
    try:
        store = RemovalStore(client.app.state.settings.config_dir)
        return removalsync.still_as_stored(graph, store, rule, True)
    finally:
        graph.close()


@pytest.mark.parametrize(
    ("field", "value"),
    [("description", "Laptops of the accounting team"), ("groupTypes", ["DynamicMembership"])],
)
def test_a_device_group_edited_in_entra_stays_on_its_rule_and_is_named_when_it_ends(
    client, caplog, field, value
):
    """No longer recognised when read again: kept on the rule, never dropped unseen."""
    caplog.set_level(logging.WARNING, logger="iafd.removals")
    intune = client.app.state.intune
    rule_id = create_rule(client, devices=["PC-COMPTA-02"])
    rule = stored(client)[rule_id]
    group = rule["device_group"]
    intune.groups[group["id"]][field] = value

    assert read_again(client, rule) is False

    assert stored(client)[rule_id]["device_group"] == group
    assert (
        f"removal rule {rule_id}: its device group {group['id']} is no longer recognised"
        in caplog.text
    )
    # Ended by hand: the group is read again, left in Entra ID and named in the history.
    assert client.post(f"/api/removals/{rule_id}/finish").json() == {"ok": True}
    assert group["id"] in intune.groups
    assert client.get("/api/removals").json()["ended"][0]["group_left"] == group["name"]


@pytest.mark.parametrize("edited", [False, True])
def test_a_group_alike_appearing_later_never_takes_the_place_of_its_device_group(
    client, caplog, edited
):
    """The stored group is the one the tool made: a second one alike changes nothing to it."""
    caplog.set_level(logging.WARNING, logger="iafd.removals")
    intune = client.app.state.intune
    rule_id = create_rule(client, devices=["PC-COMPTA-02"])
    rule = stored(client)[rule_id]
    group = rule["device_group"]
    twin_id = "44444444-4444-4444-4444-999999999999"
    intune.groups[twin_id] = {**intune.groups[group["id"]], "members": set()}
    if edited:
        # Its own group changed in Entra ID: the twin alone now looks like it.
        intune.groups[group["id"]]["description"] = "Laptops of the accounting team"
    [assignment] = intune.assignments[rule_id]
    intune.assignments[rule_id].append(
        {**assignment, "id": "twin", "target": {**assignment["target"], "groupId": twin_id}}
    )

    assert read_again(client, rule) is False

    kept = stored(client)[rule_id]
    assert kept["device_group"]["id"] == group["id"]
    assert {target["id"] for target in kept["targets"]} == {group["id"], twin_id}
    assert f"its device group {group['id']} is no longer recognised" in caplog.text
    assert client.post(f"/api/removals/{rule_id}/finish").json() == {"ok": True}
    entry = client.get("/api/removals").json()["ended"][0]
    # Its own group goes when it is still the tool's; the twin was never the rule's.
    assert (group["id"] in intune.groups) is edited
    assert entry["group_left"] == (group["name"] if edited else "")
    assert twin_id in intune.groups


def test_completing_a_rule_keeps_a_device_group_it_no_longer_recognises(client, caplog):
    """A rule stored incomplete with its device group: completing it does not drop the group."""
    caplog.set_level(logging.WARNING, logger="iafd.removals")
    intune = client.app.state.intune
    rule_id = create_rule(client, devices=["PC-COMPTA-02"])
    store = RemovalStore(client.app.state.settings.config_dir)
    rule = store.get(rule_id)
    store.save({**rule, "incomplete": True})
    group = rule["device_group"]
    intune.groups[group["id"]]["description"] = "Laptops of the accounting team"
    graph = graph_of(client)
    try:
        removalsync.complete(graph, store)
    finally:
        graph.close()

    completed = store.get(rule_id)
    assert "incomplete" not in completed
    assert completed["device_group"] == group
    assert f"its device group {group['id']} is no longer recognised" in caplog.text
