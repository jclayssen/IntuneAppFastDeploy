"""The Updates section over HTTP, against the fake Intune."""

import base64

import pytest
from fastapi.testclient import TestClient

from iafd import winget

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
