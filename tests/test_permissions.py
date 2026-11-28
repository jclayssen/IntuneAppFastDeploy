"""Which optional sections a signed-in person may use: the Entra app registration decides."""

import pytest
from fastapi.testclient import TestClient

from iafd import config
from iafd.config import Settings

from .demo import build

BASE = "DeviceManagementApps.ReadWrite.All"
INVENTORY = "DeviceManagementManagedDevices.Read.All"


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
        "remediations": {
            "available": False,
            "missing": [
                INVENTORY,
                "DeviceManagementScripts.ReadWrite.All",
                "DeviceManagementManagedDevices.PrivilegedOperations.All",
            ],
        },
        "device_groups": {
            "available": False,
            "missing": [INVENTORY, "Group.ReadWrite.All", "Device.Read.All"],
        },
    }


def test_a_section_opens_when_all_its_permissions_are_granted():
    held = [BASE, INVENTORY, "DeviceManagementScripts.ReadWrite.All"]
    features = config.features(held)
    assert features["device_inventory"] == {"available": True, "missing": []}
    assert features["remediations"] == {
        "available": False,
        "missing": ["DeviceManagementManagedDevices.PrivilegedOperations.All"],
    }
    held.append("devicemanagementmanageddevices.privilegedoperations.all")  # case does not matter
    assert config.features(held)["remediations"]["available"] is True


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
        assert not {"group_picker", "device_inventory", "remediations", "device_groups"} & set(
            shown
        )


def test_the_signed_in_person_is_told_which_sections_are_open(tmp_path):
    with client_with() as client:
        features = client.get("/api/me").json()["features"]
        assert features["device_inventory"] == {"available": True, "missing": []}
        assert features["group_picker"] == {"available": False, "missing": ["GroupMember.Read.All"]}
    with client_with(permissions=[BASE]) as client:
        features = client.get("/api/me").json()["features"]
        assert [name for name, state in features.items() if state["available"]] == []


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


def test_the_removal_on_one_device_and_the_device_groups_have_their_own_lock():
    with client_with(permissions=[BASE, INVENTORY]) as client:
        on_demand = client.post("/api/removals/ondemand", json={})
        assert on_demand.status_code == 403
        assert on_demand.json()["error"] == {
            "code": "error.permission_missing",
            "detail": "DeviceManagementScripts.ReadWrite.All, "
            "DeviceManagementManagedDevices.PrivilegedOperations.All",
        }
        assert client.get("/api/inventory/apps").status_code == 200


def test_the_application_list_never_depends_on_an_optional_permission():
    with client_with(permissions=[BASE]) as client:
        assert client.get("/api/apps").status_code == 200
