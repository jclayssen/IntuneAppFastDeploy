import pytest
from fastapi.testclient import TestClient

from iafd import inventory
from iafd.config import BASE_PERMISSION, FEATURE_PERMISSIONS

from .demo import build

(INVENTORY_PERMISSION,) = FEATURE_PERMISSIONS["device_inventory"]


@pytest.fixture
def client():
    with TestClient(build()) as test_client:
        test_client.headers["X-IAFD"] = "1"
        yield test_client


def test_group_apps_merges_versions_and_ignores_other_platforms():
    groups = inventory.group_apps(
        [
            {"id": "a", "displayName": "7-Zip", "version": "9.20", "deviceCount": 1},
            {
                "id": "b",
                "displayName": "7-zip",
                "version": "23.01",
                "deviceCount": 4,
                "publisher": "Igor Pavlov",
                "platform": "windows",
            },
            {
                "id": "c",
                "displayName": "Outlook",
                "version": "4",
                "platform": "ios",
                "deviceCount": 9,
            },
            {"id": "d", "displayName": "", "version": "1"},
        ]
    )
    assert len(groups) == 1
    assert groups[0]["installs"] == 5 and groups[0]["publisher"] == "Igor Pavlov"
    # Newest first, and 23.01 is newer than 9.20 (numbers, not text).
    assert [entry["version"] for entry in groups[0]["versions"]] == ["23.01", "9.20"]


def test_search_needs_every_word_and_paginate_stays_in_range():
    items = [{"name": "Google Chrome", "publisher": "Google LLC"}, {"name": "VLC", "publisher": ""}]
    assert inventory.search(items, "chrome google", ("name", "publisher")) == items[:1]
    assert inventory.search(items, "chrome vlc", ("name", "publisher")) == []
    page = inventory.paginate(list(range(120)), 99, size=50)
    assert page["page"] == 3 and page["pages"] == 3 and page["items"] == list(range(100, 120))
    assert inventory.paginate([], 1)["pages"] == 1


@pytest.mark.parametrize(
    "value", ["../x", "a/b", "a?b=c", "", "x" * 200, "a b", ".", "..", "....."]
)
def test_identifiers_that_could_alter_a_graph_url_are_refused(value):
    with pytest.raises(ValueError):
        inventory.safe_id(value)


def test_inventory_is_locked_until_its_permission_is_granted():
    with TestClient(build(permissions=[BASE_PERMISSION])) as locked:
        state = locked.get("/api/me").json()["features"]["device_inventory"]
        assert state == {"available": False, "missing": [INVENTORY_PERMISSION]}
        response = locked.get("/api/inventory/apps")
        assert response.status_code == 403
        assert response.json()["error"] == {
            "code": "error.permission_missing",
            "detail": INVENTORY_PERMISSION,
        }


def test_software_list_search_and_devices(client):
    listing = client.get("/api/inventory/apps").json()
    names = [item["name"] for item in listing["items"]]
    assert "Outlook" not in names and "Google Chrome" in names
    assert names == sorted(names, key=str.casefold)
    notepad = next(item for item in listing["items"] if item["name"].startswith("Notepad++"))
    assert [entry["version"] for entry in notepad["versions"]] == ["8.6", "7.9.5"]
    assert notepad["installs"] == 3

    found = client.get("/api/inventory/apps", params={"q": "oracle"}).json()
    assert [item["name"] for item in found["items"]] == ["Java 8 Update 201 (64-bit)"]

    old = notepad["versions"][1]
    devices = client.get(f"/api/inventory/apps/{old['id']}/devices").json()["devices"]
    assert [device["name"] for device in devices] == ["PC-ATELIER-04"]
    assert devices[0]["user"] == "atelier@example.test"


def test_device_list_and_its_software(client):
    devices = client.get("/api/inventory/devices", params={"q": "compta"}).json()
    assert [device["name"] for device in devices["items"]] == ["PC-COMPTA-02", "PC-COMPTA-03"]
    detail = client.get(f"/api/inventory/devices/{devices['items'][1]['id']}").json()
    assert detail["device"]["name"] == "PC-COMPTA-03"
    assert [app["name"] for app in detail["apps"]] == [
        "7-Zip 19.00 (x64 edition)",
        "Google Chrome",
        "Java 8 Update 201 (64-bit)",
    ]


def test_bad_identifier_never_reaches_intune(client):
    response = client.get("/api/inventory/devices/a%3Fb")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "error.bad_id"


def test_the_inventory_is_cached_between_requests(client, monkeypatch):
    from iafd.graph import Graph

    calls = []
    original = Graph.detected_apps
    monkeypatch.setattr(Graph, "detected_apps", lambda self: calls.append(1) or original(self))
    client.get("/api/inventory/apps")
    client.get("/api/inventory/apps", params={"q": "zip"})
    assert len(calls) == 1
    client.get("/api/inventory/apps", params={"refresh": "true"})
    assert len(calls) == 2


def test_software_is_grouped_from_the_devices_own_inventories():
    pc1 = {
        "id": "d1",
        "deviceName": "PC-1",
        "detectedApps": [
            {"id": "a1", "displayName": "Razer Synapse", "version": "3.9", "publisher": "Razer"},
            {"id": "b1", "displayName": "7-Zip", "version": "24.0", "publisher": "Igor"},
        ],
    }
    pc2 = {
        "id": "d2",
        "deviceName": "PC-2",
        "detectedApps": [
            {"id": "a1", "displayName": "Razer Synapse", "version": "3.9", "publisher": "Razer"},
            {"id": "", "displayName": ""},
        ],
    }

    groups, owners = inventory.group_from_devices([pc1, pc2])

    assert [g["name"] for g in groups] == ["7-Zip", "Razer Synapse"]
    razer = groups[1]
    assert razer["installs"] == 2 and razer["publisher"] == "Razer"
    assert [d["deviceName"] for d in owners["a1"]] == ["PC-1", "PC-2"]
    assert "detectedApps" not in owners["a1"][0]


def test_by_software_falls_back_on_the_devices_while_intune_has_no_tenant_list(client, monkeypatch):
    from iafd.graph import Graph

    monkeypatch.setattr(Graph, "detected_apps", lambda self: [])
    listing = client.get("/api/inventory/apps", params={"refresh": "true"}).json()
    assert listing["source"] == "devices"
    notepad = next(item for item in listing["items"] if item["name"].startswith("Notepad++"))
    assert notepad["installs"] == 3

    old = next(v for v in notepad["versions"] if v["version"] == "7.9.5")
    devices = client.get(f"/api/inventory/apps/{old['id']}/devices").json()["devices"]
    assert [device["name"] for device in devices] == ["PC-ATELIER-04"]

    # Searching a name seen on a device finds it, as the link from a device page does.
    found = client.get("/api/inventory/apps", params={"q": "Notepad++"}).json()
    assert found["total"] == 1


def test_the_devices_of_a_version_found_on_the_devices_outlive_the_cache(client, monkeypatch):
    """Clicking a version after the five minutes reads the list again, not Intune's list."""
    from iafd.graph import Graph

    monkeypatch.setattr(Graph, "detected_apps", lambda self: [])
    # Intune has no tenant-wide list yet: it knows no device for these versions either.
    monkeypatch.setattr(Graph, "detected_app_devices", lambda self, detected_id: [])
    listing = client.get("/api/inventory/apps", params={"refresh": "true"}).json()
    notepad = next(item for item in listing["items"] if item["name"].startswith("Notepad++"))
    old = next(v for v in notepad["versions"] if v["version"] == "7.9.5")
    person = client.app.state.demo_auth._session
    person.data["detected"]["at"] -= 3600
    client.get("/api/inventory/devices")  # stores another entry: the old list is dropped

    devices = client.get(f"/api/inventory/apps/{old['id']}/devices").json()["devices"]

    assert [device["name"] for device in devices] == ["PC-ATELIER-04"]


def test_by_software_says_when_the_list_comes_from_intune(client):
    assert client.get("/api/inventory/apps").json()["source"] == "intune"
