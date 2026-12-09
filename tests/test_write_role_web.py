"""Routes that change what the automations later do with nobody signed in prove a write
role first (``intunerole.require_write_role``); reads of the same data prove a read role.

The fake answers ``getEffectivePermissions`` with ``role_actions`` (every action the write
proof asks for, unless a test narrows it); ``no_intune_role`` makes every Intune read 403.
"""

import time

import pytest
from fastapi.testclient import TestClient

from iafd.intunerole import WRITE_PERMISSION

from .demo import build, demo_permissions
from .test_win32_web import saved

READ_ONLY = ["Microsoft.Intune_MobileApps_Read", "Microsoft.Intune_DeviceCompliancePolices_Read"]


def make_client(**kwargs) -> TestClient:
    test_client = TestClient(build(**kwargs))
    test_client.headers["X-IAFD"] = "1"
    return test_client


@pytest.fixture
def client():
    with make_client(app_only=True) as test_client:
        yield test_client


def error_of(answer) -> str:
    return answer.json()["error"]["code"]


def win32_id(client) -> str:
    return saved(client)


# Each write route, as (method, path, body); a path may need the client to build it.
WRITES = {
    "automation settings": ("PUT", "/api/automations/settings", {"daily_at": "07:15"}),
    "automation switch": ("PUT", "/api/automations/update_sweep", {"enabled": False}),
    "windows build switch": ("PUT", "/api/automations/windows_build", {"enabled": False}),
    "execution": ("PUT", "/api/automations/win32_apps", {"execution": "app"}),
    "pause": ("PUT", "/api/automations/app-only", {"paused": True}),
    "win32 settings": ("PUT", "/api/automations/win32/{win32}", {"name": "Other"}),
    "win32 confirm": ("POST", "/api/automations/win32/{win32}/confirm", {}),
    "win32 forget": ("DELETE", "/api/automations/win32/{win32}", None),
    "winget excluded": (
        "PUT",
        "/api/winget/excluded",
        {"package_id": "Notepad++.Notepad++", "excluded": True},
    ),
    "windows build settings": (
        "PUT",
        "/api/windows-build/settings",
        {"mode": "automatic", "lag_days": 7},
    ),
    "rollout": ("PUT", "/api/apps/app-3/rollout", {"name": "Notepad++", "pilot": [], "prod": []}),
    "notifications": ("PUT", "/api/alerts", {"language": "en"}),
}


def send(client, route: str):
    method, path, body = WRITES[route]
    if "{win32}" in path:
        path = path.format(win32=win32_id(client))
    return client.request(method, path, json=body)


@pytest.mark.parametrize("route", sorted(WRITES))
def test_a_read_only_intune_role_cannot_change_what_the_automations_do(client, route):
    client.app.state.intune.role_actions = list(READ_ONLY)
    answer = send(client, route)
    assert answer.status_code == 403, answer.text
    assert error_of(answer) == "error.write_role_required"


@pytest.mark.parametrize("route", sorted(WRITES))
def test_a_full_intune_role_passes_the_proof(client, route):
    answer = send(client, route)
    # Past the proof: done, or refused for what the request asks (nothing to confirm).
    assert answer.status_code != 403, answer.text


def test_a_read_only_role_leaves_the_settings_as_they_were(client):
    client.app.state.intune.role_actions = list(READ_ONLY)
    client.put("/api/automations/settings", json={"daily_at": "07:15"})
    client.put("/api/automations/update_sweep", json={"enabled": False})
    page = client.get("/api/automations").json()
    assert page["settings"]["daily_at"] == "06:40"
    assert {row["id"]: row["enabled"] for row in page["automations"]}["update_sweep"] is True


def test_a_role_without_intune_at_all_is_told_so_first(client):
    client.app.state.intune.no_intune_role = True
    answer = send(client, "automation settings")
    assert error_of(answer) == "error.intune_role_required"


def test_an_action_taken_away_by_the_role_counts_over_a_wildcard(client):
    intune = client.app.state.intune
    intune.role_actions = ["*"]
    intune.denied_actions = ["Microsoft.Intune_MobileApps_Assign"]
    assert error_of(send(client, "rollout")) == "error.write_role_required"
    # The Windows build domain does not need that action.
    assert send(client, "windows build settings").status_code == 200


def test_the_listed_automation_admins_and_the_roles_both_decide_when_both_are_there(client):
    settings = client.app.state.settings
    intune = client.app.state.intune

    settings.automation_admins = ["admin@example.test"]
    intune.role_actions = list(READ_ONLY)
    answer = send(client, "automation settings")
    assert error_of(answer) == "error.write_role_required"  # listed, but the role reads only

    intune.role_actions = ["*"]
    assert send(client, "automation settings").status_code == 200

    settings.automation_admins = ["someone.else@example.test"]
    answer = send(client, "automation switch")
    assert answer.status_code == 403
    assert error_of(answer) == "error.write_role_required"


def test_without_admins_nor_the_rbac_permission_a_write_is_refused():
    granted = [name for name in demo_permissions() if name != WRITE_PERMISSION]
    with make_client(permissions=granted) as client:
        answer = send(client, "automation settings")
        assert answer.status_code == 403
        assert error_of(answer) == "error.write_role_unproven"
        # A listed person needs no RBAC read.
        client.app.state.settings.automation_admins = ["admin@example.test"]
        assert send(client, "automation settings").status_code == 200


def test_a_refused_read_of_the_roles_refuses_the_write(client):
    client.app.state.intune.refuse_effective_permissions = True
    answer = send(client, "winget excluded")
    assert answer.status_code == 403
    assert error_of(answer) == "error.write_role_required"


# ---------------------------------------------------------------- reads


READS = [
    ("GET", "/api/automations/win32"),
    ("GET", "/api/automations/win32/{win32}"),
    ("GET", "/api/removals"),
    ("POST", "/api/removals/recover"),
    ("POST", "/api/removals/rule-1/finish"),
    ("GET", "/api/updates/rules"),
    ("GET", "/api/updates/rules/rule-1"),
]


@pytest.mark.parametrize(("method", "path"), READS)
def test_reading_what_the_automations_keep_needs_an_intune_role(client, method, path):
    if "{win32}" in path:
        path = path.format(win32=win32_id(client))
    client.app.state.intune.no_intune_role = True
    answer = client.request(method, path)
    assert answer.status_code == 403, answer.text
    assert error_of(answer) == "error.intune_role_required"


@pytest.mark.parametrize(("method", "path"), READS[:4] + READS[5:6])
def test_a_read_only_role_still_reads_them(client, method, path):
    if "{win32}" in path:
        path = path.format(win32=win32_id(client))
    client.app.state.intune.role_actions = list(READ_ONLY)
    assert client.request(method, path).status_code == 200


# ---------------------------------------------------------------- sign-in


def test_a_sign_in_without_an_intune_role_starts_no_automation(client):
    client.app.state.intune.no_intune_role = True
    client.get("/auth/callback", follow_redirects=False)
    automations = client.app.state.automations
    for _ in range(500):  # each check proves the role in its own thread
        if not any(kind.check.running for kind in automations.kinds()):
            break
        time.sleep(0.01)
    assert not any(kind.check.running for kind in automations.kinds())
    assert automations.store.runs(10) == []
