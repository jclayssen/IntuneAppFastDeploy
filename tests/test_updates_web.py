"""The Updates section over HTTP, against the fake Intune."""

import base64

import pytest
from fastapi.testclient import TestClient

from iafd import scripttemplates, winget

from .demo import build

BASE = "DeviceManagementApps.ReadWrite.All"
INVENTORY = "DeviceManagementManagedDevices.Read.All"
SCRIPTS = "DeviceManagementScripts.Read.All"
SCRIPTS_WRITE = "DeviceManagementScripts.ReadWrite.All"
GROUP = "55555555-5555-5555-5555-000000000001"
TARGETS = [{"type": "group", "id": GROUP}]


def make_client(**kwargs):
    test_client = TestClient(build(**kwargs))
    test_client.headers["X-IAFD"] = "1"
    return test_client


@pytest.fixture
def client():
    with make_client() as test_client:
        yield test_client


def drop_user_collector(intune) -> None:
    for script_id, script in list(intune.health_scripts.items()):
        if winget.collector(script) and script["runAsAccount"] == "user":
            for store in (intune.health_scripts, intune.health_states, intune.health_assignments):
                del store[script_id]


def package(client, scope, package_id):
    found = client.get("/api/updates").json()["packages"]
    return next(p for p in found if p["scope"] == scope and p["id"] == package_id)


def test_the_section_is_locked_without_the_inventory():
    with make_client(permissions=[BASE, SCRIPTS]) as locked:
        answer = locked.get("/api/updates")
    assert answer.status_code == 403
    assert answer.json()["error"]["code"] == "error.permission_missing"


def test_the_list_groups_what_the_collectors_report(client):
    body = client.get("/api/updates").json()
    assert package(client, "machine", "Notepad++.Notepad++")["devices"] == 3
    assert body["health"]["machine"]["errors"] == {"no_winget": 1}
    assert len(body["health"]["user"]["collectors"]) == 1
    assert body["health"]["missing"] == []
    assert body["can_setup"] is True
    assert body["fetched_at"]


def test_an_id_with_plus_signs_opens_its_devices(client):
    found = client.get(
        "/api/updates/devices", params={"scope": "machine", "id": "Notepad++.Notepad++"}
    ).json()["devices"]
    assert len(found) == 3
    assert all(device["installed"] and device["available"] for device in found)
    raw = client.get("/api/updates/devices?scope=machine&id=Notepad%2B%2B.Notepad%2B%2B")
    assert raw.json()["devices"] == found


def test_a_bad_or_unknown_id_is_refused(client):
    def refuse(scope, package_id, code):
        answer = client.get("/api/updates/devices", params={"scope": scope, "id": package_id})
        assert answer.status_code == 400
        assert answer.json()["error"]["code"] == code

    refuse("machine", "a..b", "error.updates_bad_id")
    refuse("machine", "No.Such", "error.updates_unknown_package")
    refuse("all", "Notepad++.Notepad++", "error.updates_bad_id")


def test_the_list_is_kept_a_few_minutes(client):
    intune = client.app.state.intune
    client.get("/api/updates")
    calls = len(intune.calls)
    client.get("/api/updates")
    client.get("/api/updates/devices", params={"scope": "machine", "id": "Notepad++.Notepad++"})
    assert len(intune.calls) == calls
    client.get("/api/updates?refresh=true")
    assert len(intune.calls) > calls


def test_setting_up_creates_only_the_missing_collectors(client):
    intune = client.app.state.intune
    drop_user_collector(intune)
    assert client.get("/api/updates").json()["health"]["missing"] == ["user"]
    done = client.post("/api/updates/collectors", json={"targets": TARGETS, "time": "09:30"})
    assert done.status_code == 200, done.text
    assert done.json() == {"created": ["user"], "existing": ["machine"], "assigned": True}
    created = [s for s in intune.health_scripts.values() if s["displayName"].endswith("(user)")]
    assert len(created) == 1
    script = created[0]
    assert script["runAsAccount"] == "user"
    assert script["publisher"] == "IntuneAppFastDeploy"
    assert (
        winget.embedded_config(base64.b64decode(script["detectionScriptContent"]).decode())["scope"]
        == "user"
    )
    schedule = intune.health_assignments[script["id"]][0]["runSchedule"]
    assert schedule["time"] == "09:30:00" and schedule["interval"] == 1
    assert schedule["@odata.type"].endswith("DailySchedule")
    assert client.get("/api/updates").json()["health"]["missing"] == []
    again = client.post("/api/updates/collectors", json={"targets": TARGETS, "time": "09:30"})
    assert again.json() == {"created": [], "existing": ["machine", "user"], "assigned": True}


def test_a_refused_assignment_keeps_the_created_collector(client):
    intune = client.app.state.intune
    drop_user_collector(intune)
    intune.refuse_health_assign = True
    done = client.post("/api/updates/collectors", json={"targets": TARGETS, "time": "09:30"})
    assert done.json()["created"] == ["user"] and done.json()["assigned"] is False


def test_a_bad_time_is_refused(client):
    drop_user_collector(client.app.state.intune)
    answer = client.post("/api/updates/collectors", json={"targets": TARGETS, "time": "25:00"})
    assert answer.status_code == 400
    assert answer.json()["error"]["code"] == "error.script_bad_time"


def test_setting_up_needs_the_write_permission():
    with make_client(permissions=[BASE, SCRIPTS, INVENTORY]) as readonly:
        assert readonly.get("/api/updates").json()["can_setup"] is False
        answer = readonly.post(
            "/api/updates/collectors", json={"targets": TARGETS, "time": "09:30"}
        )
    assert answer.status_code == 403


def test_two_clicks_at_once_create_one_collector_per_scope():
    from concurrent.futures import ThreadPoolExecutor

    with make_client() as client:
        intune = client.app.state.intune
        for script_id in list(intune.health_scripts):
            if winget.collector(intune.health_scripts[script_id]):
                for store in (
                    intune.health_scripts,
                    intune.health_states,
                    intune.health_assignments,
                ):
                    del store[script_id]
        body = {"targets": TARGETS, "time": "09:30"}
        with ThreadPoolExecutor(2) as pool:
            answers = list(
                pool.map(lambda _: client.post("/api/updates/collectors", json=body), range(2))
            )
        assert all(answer.status_code == 200 for answer in answers)
        names = [s["displayName"] for s in intune.health_scripts.values()]
        assert sum("winget updates (machine)" in n for n in names) == 1
        assert sum("winget updates (user)" in n for n in names) == 1


def test_a_misconfigured_collector_is_not_created_again(client):
    intune = client.app.state.intune
    wrong = base64.b64encode(
        scripttemplates.render("winget_updates", {"scope": "machine"}).encode()
    )
    for script in intune.health_scripts.values():
        if winget.collector(script) and script["runAsAccount"] == "user":
            script["detectionScriptContent"] = wrong.decode()  # runs as user, embeds "machine"
    count = len(intune.health_scripts)
    assert client.get("/api/updates").json()["health"]["missing"] == []
    done = client.post("/api/updates/collectors", json={"targets": TARGETS, "time": "09:30"})
    assert done.json() == {"created": [], "existing": ["machine", "user"], "assigned": True}
    assert len(intune.health_scripts) == count


def test_setup_without_targets_is_refused_before_creating_anything(client):
    drop_user_collector(client.app.state.intune)
    count = len(client.app.state.intune.health_scripts)
    answer = client.post("/api/updates/collectors", json={"targets": [], "time": "09:30"})
    assert answer.status_code == 400
    assert answer.json()["error"]["code"] == "error.script_bad_targets"
    assert len(client.app.state.intune.health_scripts) == count


@pytest.mark.parametrize("flag", ["list_without_content", "list_null_content"])
def test_collectors_are_found_when_the_list_has_no_content(client, flag):
    intune = client.app.state.intune
    setattr(intune, flag, True)
    count = len(intune.health_scripts)
    body = client.get("/api/updates").json()
    assert body["health"]["missing"] == []
    assert package(client, "machine", "Notepad++.Notepad++")["devices"] == 3
    done = client.post("/api/updates/collectors", json={"targets": TARGETS, "time": "09:30"})
    assert done.json() == {"created": [], "existing": ["machine", "user"], "assigned": True}
    assert len(intune.health_scripts) == count


def test_a_script_with_the_collector_name_is_not_created_again(client):
    intune = client.app.state.intune
    for script in intune.health_scripts.values():
        if winget.collector(script) and script["runAsAccount"] == "user":
            # Same name, but not a collector any more (its content was changed by hand).
            script["detectionScriptContent"] = base64.b64encode(b"Write-Output 'x'").decode()
    count = len(intune.health_scripts)
    assert client.get("/api/updates").json()["health"]["missing"] == ["user"]
    done = client.post("/api/updates/collectors", json={"targets": TARGETS, "time": "09:30"})
    assert done.json() == {"created": [], "existing": ["machine", "user"], "assigned": True}
    assert len(intune.health_scripts) == count


def test_a_script_of_another_publisher_with_the_collector_name_does_not_stop_the_setup(client):
    """Only a script the tool made (its name and its publisher) stands for a collector."""
    intune = client.app.state.intune
    drop_user_collector(intune)
    other = intune.add_health_script(
        "IntuneAppFastDeploy - winget updates (user)", "Write-Output 'x'", publisher="Contoso IT"
    )
    done = client.post("/api/updates/collectors", json={"targets": TARGETS, "time": "09:30"})
    assert done.json() == {"created": ["user"], "existing": ["machine"], "assigned": True}
    assert (
        intune.health_scripts[other["id"]]["detectionScriptContent"]
        == other["detectionScriptContent"]
    )


def test_unreadable_assignments_are_unknown_not_missing(client):
    intune = client.app.state.intune
    intune.refuse_health_assignments_read = True
    collectors = client.get("/api/updates").json()["health"]["machine"]["collectors"]
    assert [c["assigned"] for c in collectors] == [None]


@pytest.mark.parametrize("list_without_content", [True, False])
def test_updates_list_skips_unreadable_script(client, list_without_content):
    # The script itself (read alone when the list leaves its content out) or its states.
    intune = client.app.state.intune
    intune.list_without_content = list_without_content
    for script_id, script in intune.health_scripts.items():
        if winget.collector(script) and script["runAsAccount"] == "user":
            intune.unreadable_health_scripts.add(script_id)
    answer = client.get("/api/updates")
    assert answer.status_code == 200
    health = answer.json()["health"]
    assert len(health["machine"]["collectors"]) == 1
    assert health["user"]["collectors"] == []
    assert package(client, "machine", "Notepad++.Notepad++")["devices"] == 3
    # The collector exists: unreadable, not missing, so it is not offered for setup.
    assert health["missing"] == []
    assert health["unreadable"] == ["user"]
    assert health["unreadable_scripts"] == 0


def test_an_unreadable_script_of_another_name_is_only_counted(client):
    intune = client.app.state.intune
    intune.list_without_content = True
    for script_id, script in intune.health_scripts.items():
        if winget.collector(script) and script["runAsAccount"] == "user":
            script["displayName"] = "Renamed by hand"
            intune.unreadable_health_scripts.add(script_id)
    health = client.get("/api/updates").json()["health"]
    assert health["unreadable"] == []
    assert health["unreadable_scripts"] == 1
    assert health["missing"] == ["user"]
