"""Which optional sections a signed-in person may use: the Entra app registration decides."""

import re

import pytest
from fastapi.testclient import TestClient

from iafd import config
from iafd.config import Settings

from .demo import build

BASE = "DeviceManagementApps.ReadWrite.All"
INVENTORY = "DeviceManagementManagedDevices.Read.All"
SCRIPTS = "DeviceManagementScripts.Read.All"
SCRIPTS_WRITE = "DeviceManagementScripts.ReadWrite.All"
CONFIGURATION = "DeviceManagementConfiguration.ReadWrite.All"


def test_nothing_optional_is_asked_for_by_name():
    assert Settings().scopes == ["https://graph.microsoft.com/.default"]
    other_cloud = Settings(graph_url="https://graph.microsoft.us/beta")
    assert other_cloud.scopes == ["https://graph.microsoft.us/.default"]


def test_no_setting_turns_a_section_on_any_more(monkeypatch):
    for name in ("GROUP_PICKER", "DEVICE_INVENTORY", "REMEDIATIONS", "DEVICE_GROUPS"):
        monkeypatch.setenv(f"ENABLE_{name}", "true")
    settings = Settings.from_env()
    assert not [name for name in vars(settings) if name.startswith("enable_")]
    assert settings.scopes == ["https://graph.microsoft.com/.default"]


def test_each_section_names_the_permissions_it_needs():
    assert config.features([BASE]) == {
        "group_picker": {"available": False, "missing": ["GroupMember.Read.All"]},
        "device_inventory": {"available": False, "missing": [INVENTORY]},
        # A section that needs the inventory lacks its permission too.
        "device_groups": {
            "available": False,
            "missing": [INVENTORY, "Group.ReadWrite.All", "Device.Read.All"],
        },
        "scripts": {"available": False, "missing": [SCRIPTS]},
        # Writing scripts needs reading them too.
        "scripts_write": {"available": False, "missing": [SCRIPTS, SCRIPTS_WRITE]},
        # Pending updates read the scripts' results and the device inventory.
        "updates": {"available": False, "missing": [SCRIPTS, INVENTORY]},
        # The Windows build section reads the inventory and writes configuration policies.
        "windows_build": {"available": False, "missing": [INVENTORY, CONFIGURATION]},
        # The Windows versions section reads the inventory and the configuration (read only).
        "windows_versions": {
            "available": False,
            "missing": [INVENTORY, "DeviceManagementConfiguration.Read.All"],
        },
        # Automated applications publish with the base permissions alone.
        "automated_apps": {"available": True, "missing": []},
        # Reading the person's Intune roles, for the write proof (``intunerole``).
        "write_proof": {"available": False, "missing": ["DeviceManagementRBAC.Read.All"]},
    }


def test_the_windows_build_section_needs_the_inventory_and_configuration_access():
    assert config.features([BASE, INVENTORY])["windows_build"]["missing"] == [CONFIGURATION]
    assert config.features([BASE, CONFIGURATION])["windows_build"]["missing"] == [INVENTORY]
    assert config.features([BASE, INVENTORY, CONFIGURATION])["windows_build"] == {
        "available": True,
        "missing": [],
    }


def test_the_updates_section_needs_scripts_and_the_inventory():
    assert config.features([BASE, SCRIPTS])["updates"]["missing"] == [INVENTORY]
    assert config.features([BASE, SCRIPTS_WRITE, INVENTORY])["updates"]["available"] is True


def test_a_section_opens_when_all_its_permissions_are_granted():
    held = [BASE, INVENTORY, "Group.ReadWrite.All"]
    features = config.features(held)
    assert features["device_inventory"] == {"available": True, "missing": []}
    assert features["device_groups"] == {"available": False, "missing": ["Device.Read.All"]}
    held.append("device.read.all")  # case does not matter
    assert config.features(held)["device_groups"]["available"] is True


def test_the_read_write_permission_of_the_same_name_covers_the_read_one():
    held = [BASE, "DeviceManagementManagedDevices.ReadWrite.All"]
    assert config.features(held)["device_inventory"]["available"] is True


def test_a_narrower_or_unrelated_permission_does_not():
    assert config.features([BASE, "Group.Read.All", INVENTORY])["device_groups"]["missing"] == [
        "Group.ReadWrite.All",
        "Device.Read.All",
    ]
    # Each section names its own permission: another family does not stand in for it.
    assert not config.features([BASE, "Group.ReadWrite.All"])["group_picker"]["available"]
    assert not config.features([BASE, "Device.Read.All"])["device_inventory"]["available"]


def client_with(**options):
    client = TestClient(build(**options))
    client.headers["X-IAFD"] = "1"
    return client


def test_the_settings_shown_before_sign_in_say_nothing_of_the_sections():
    with client_with() as client:
        shown = client.get("/api/config").json()
        assert not {"group_picker", "device_inventory", "device_groups"} & set(shown)


def test_the_signed_in_person_is_told_which_sections_are_open(tmp_path):
    with client_with() as client:
        features = client.get("/api/me").json()["features"]
        assert features["device_inventory"] == {"available": True, "missing": []}
        assert features["group_picker"] == {"available": False, "missing": ["GroupMember.Read.All"]}
    with client_with(permissions=[BASE]) as client:
        features = client.get("/api/me").json()["features"]
        assert [name for name, state in features.items() if state["available"]] == [
            "automated_apps"
        ]


@pytest.mark.parametrize(
    ("method", "path", "missing"),
    [
        ("get", "/api/groups?q=a", "GroupMember.Read.All"),
        ("get", "/api/inventory/apps", INVENTORY),
        ("get", "/api/inventory/devices", INVENTORY),
        ("get", "/api/removals", INVENTORY),
    ],
)
def test_a_locked_section_answers_with_the_permission_it_lacks(method, path, missing):
    with client_with(permissions=[BASE]) as client:
        intune = client.app.state.intune
        calls = len(intune.calls)
        refused = getattr(client, method)(path)
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"] == {"code": "error.permission_missing", "detail": missing}
        assert len(intune.calls) == calls, "nothing is asked of Intune"


def test_the_removal_on_one_device_is_gone_and_asks_for_no_permission():
    """Starting a script on one device needs a privileged permission: it stays out."""
    assert "remediations" not in config.FEATURE_PERMISSIONS
    granted = {p.casefold() for perms in config.FEATURE_PERMISSIONS.values() for p in perms}
    assert "devicemanagementmanageddevices.privilegedoperations.all" not in granted
    with client_with() as client:
        assert client.post("/api/removals/ondemand", json={}).status_code in (404, 405)


def test_the_application_list_never_depends_on_an_optional_permission():
    with client_with(permissions=[BASE]) as client:
        assert client.get("/api/apps").status_code == 200


def routes_of(app, *prefixes):
    """Every route under these prefixes, with something in place of each parameter."""
    found = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith(prefixes):
            continue
        for method in sorted(getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}):
            found.append((method, re.sub(r"\{[^}]+\}", "x", path)))
    return found


def refused_everywhere(permissions, prefixes, expected_missing):
    app = build(permissions=permissions)
    routes = routes_of(app, *prefixes)
    assert routes, prefixes
    with TestClient(app) as client:
        client.headers["X-IAFD"] = "1"
        calls = len(app.state.intune.calls)
        for method, path in routes:
            answer = client.request(method, path, json={} if method != "GET" else None)
            assert answer.status_code == 403, (method, path, answer.text)
            assert answer.json()["error"] == {
                "code": "error.permission_missing",
                "detail": expected_missing,
            }, (method, path)
        assert len(app.state.intune.calls) == calls, "nothing is asked of Intune"
    return routes


def test_every_route_of_a_locked_section_is_refused_including_the_ones_added_later():
    """Walks the routes instead of listing them: a new one cannot be left open by oversight."""
    routes = refused_everywhere([BASE], ("/api/inventory", "/api/removals"), INVENTORY)
    assert len(routes) >= 14
    refused_everywhere([BASE], ("/api/groups",), "GroupMember.Read.All")
    app = build(permissions=[BASE])
    routes = routes_of(app, "/api/scripts")
    assert len(routes) >= 10
    with TestClient(app) as client:
        client.headers["X-IAFD"] = "1"
        for method, path in routes:
            answer = client.request(method, path, json={} if method != "GET" else None)
            assert answer.status_code == 403, (method, path)
            # Reading is enough to look; changing needs both permissions.
            detail = answer.json()["error"]["detail"]
            assert detail in (SCRIPTS, f"{SCRIPTS}, {SCRIPTS_WRITE}"), (method, path)
        assert not app.state.intune.calls, "nothing is asked of Intune"


def test_the_scripts_can_be_read_without_being_changed():
    app = build(permissions=[BASE, SCRIPTS])
    writes = [route for route in routes_of(app, "/api/scripts") if route[0] != "GET"]
    writes = [route for route in writes if not route[1].startswith("/api/scripts/templates")]
    assert len(writes) == 4  # create, change, assign, delete
    with TestClient(app) as client:
        client.headers["X-IAFD"] = "1"
        assert client.get("/api/scripts").status_code == 200
        calls = len(app.state.intune.calls)
        for method, path in writes:
            answer = client.request(method, path, json={})
            assert answer.status_code == 403, (method, path)
            assert answer.json()["error"]["detail"] == SCRIPTS_WRITE
        assert len(app.state.intune.calls) == calls, "nothing is asked of Intune"


def test_the_read_write_scripts_permission_opens_both_sections():
    features = config.features([BASE, SCRIPTS_WRITE])
    assert features["scripts"]["available"] and features["scripts_write"]["available"]


def test_the_routes_of_the_devices_picked_one_by_one_need_their_own_permissions():
    app = build(permissions=[BASE, INVENTORY])
    routes = [route for route in routes_of(app, "/api/removals") if route[1].endswith("/devices")]
    assert len(routes) == 3  # pick on a rule (list, choose) and before a rule exists
    with TestClient(app) as client:
        client.headers["X-IAFD"] = "1"
        for method, path in routes:
            answer = client.request(method, path, json={} if method != "GET" else None)
            assert answer.status_code == 403, (method, path)
            assert answer.json()["error"]["detail"] == "Group.ReadWrite.All, Device.Read.All"


def test_what_the_browser_sends_cannot_open_a_section():
    with client_with(permissions=[BASE]) as client:
        forged = client.get(
            "/api/inventory/apps",
            headers={"X-Permissions": INVENTORY},
            params={"permissions": INVENTORY, "features": "device_inventory"},
        )
        assert forged.status_code == 403
        assert client.get("/api/me").json()["features"]["device_inventory"]["available"] is False
