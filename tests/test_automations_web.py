"""The Automations page over HTTP, against the fake Intune."""

import time

import pytest
from fastapi.testclient import TestClient

from .demo import build

BASE = "DeviceManagementApps.ReadWrite.All"
INVENTORY = "DeviceManagementManagedDevices.Read.All"
IDS = ["removal_sweep", "update_sweep", "windows_build", "win32_apps", "winget_apps"]


def make_client(**kwargs) -> TestClient:
    test_client = TestClient(build(**kwargs))
    test_client.headers["X-IAFD"] = "1"
    return test_client


@pytest.fixture
def client():
    with make_client() as test_client:
        yield test_client


def rows(client) -> dict:
    answer = client.get("/api/automations")
    assert answer.status_code == 200, answer.text
    return {row["id"]: row for row in answer.json()["automations"]}


def wait_idle(client, automation_id: str) -> None:
    check = client.app.state.automations.get(automation_id).check
    for _ in range(500):
        if not check.running:
            return
        time.sleep(0.01)
    raise AssertionError("the check did not end")


def error_of(answer) -> str:
    return answer.json()["error"]["code"]


def test_the_page_lists_the_daily_checks_and_the_timer(client):
    answer = client.get("/api/automations").json()
    assert [row["id"] for row in answer["automations"]] == IDS
    assert all(row["status"] == "waiting" for row in answer["automations"])
    assert answer["settings"] == {
        "daily_at": "06:40",
        "tz": "Europe/Paris",
        "languages": [],
        "winget_excluded": [],
    }
    assert answer["scheduler"]["active"] is True
    assert answer["scheduler"]["next_pass"]


def test_the_windows_build_check_says_when_its_mode_is_manual(client):
    row = rows(client)["windows_build"]
    assert row["note_key"] == "auto.windows_build_manual"
    assert row["settings_route"] == "#/updates/windows"


def test_run_now_starts_the_check_and_records_it(client):
    answer = client.post("/api/automations/update_sweep/run")
    assert answer.status_code == 202, answer.text
    wait_idle(client, "update_sweep")

    (run,) = client.get("/api/automations/runs").json()["runs"]
    assert run["automation"] == "update_sweep"
    assert run["trigger"] == "run_now"
    assert run["actor"] == "delegated:admin@example.test"
    assert run["result"] == "done"
    assert rows(client)["update_sweep"]["status"] == "ok"


def test_run_now_refuses_a_check_already_running(client):
    client.app.state.automations.get("update_sweep").check.running = True
    answer = client.post("/api/automations/update_sweep/run")
    assert answer.status_code == 409
    assert error_of(answer) == "error.automation_running"


def test_run_now_refuses_a_disabled_automation(client):
    answer = client.put("/api/automations/update_sweep", json={"enabled": False})
    assert answer.status_code == 200, answer.text
    assert answer.json()["automation"]["status"] == "disabled"

    refused = client.post("/api/automations/update_sweep/run")
    assert refused.status_code == 409
    assert error_of(refused) == "error.automation_disabled"
    assert rows(client)["update_sweep"]["enabled"] is False


def test_an_automation_switched_back_on_can_run(client):
    client.put("/api/automations/update_sweep", json={"enabled": False})
    client.put("/api/automations/update_sweep", json={"enabled": True})
    assert client.post("/api/automations/update_sweep/run").status_code == 202
    wait_idle(client, "update_sweep")


def test_a_person_missing_the_section_sees_it_locked_and_cannot_run_it():
    with make_client(permissions=[BASE]) as client:
        row = rows(client)["removal_sweep"]
        assert row["locked"] and row["missing"] == [INVENTORY]
        answer = client.post("/api/automations/removal_sweep/run")
        assert answer.status_code == 403
        assert error_of(answer) == "error.permission_missing"


@pytest.mark.parametrize(
    "body", [{"enabled": "yes"}, {"enabled": True, "extra": 1}, {}, ["enabled"]]
)
def test_a_bad_switch_is_refused(client, body):
    answer = client.put("/api/automations/update_sweep", json=body)
    assert answer.status_code in (400, 422)
    assert rows(client)["update_sweep"]["enabled"] is True


def test_an_unknown_automation_is_not_found(client):
    assert client.put("/api/automations/nope", json={"enabled": False}).status_code == 404
    assert client.post("/api/automations/nope/run").status_code == 404


def test_the_daily_time_and_time_zone_are_saved(client):
    answer = client.put("/api/automations/settings", json={"daily_at": "07:15", "tz": "UTC"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["settings"] == {
        "daily_at": "07:15",
        "tz": "UTC",
        "languages": [],
        "winget_excluded": [],
    }
    assert client.get("/api/automations").json()["settings"]["tz"] == "UTC"


@pytest.mark.parametrize("body", [{"daily_at": "24:00"}, {"tz": "Mars/Olympus"}, {"x": 1}])
def test_a_bad_time_or_time_zone_is_refused(client, body):
    answer = client.put("/api/automations/settings", json=body)
    assert answer.status_code == 400
    assert error_of(answer) == "error.automation_bad_setting"


def test_settings_need_an_intune_role(client):
    client.app.state.intune.no_intune_role = True
    settings = client.put("/api/automations/settings", json={"daily_at": "07:15"})
    switch = client.put("/api/automations/update_sweep", json={"enabled": False})
    assert settings.status_code == switch.status_code == 403
    assert error_of(settings) == error_of(switch) == "error.intune_role_required"
    assert client.get("/api/automations").json()["settings"]["daily_at"] == "06:40"
    assert rows(client)["update_sweep"]["enabled"] is True


def test_changes_need_the_header_against_cross_site_requests(client):
    del client.headers["X-IAFD"]
    answer = client.put("/api/automations/settings", json={"daily_at": "07:15"})
    assert answer.status_code == 403
    assert error_of(answer) == "error.csrf"
    assert client.post("/api/automations/update_sweep/run").status_code == 403


def test_a_sign_in_starts_the_checks_that_are_due_and_open_to_the_person(client):
    open_to_them = {key for key, row in rows(client).items() if not row["locked"]}
    assert "update_sweep" in open_to_them
    client.get("/auth/callback", follow_redirects=False)
    for automation_id in IDS:
        wait_idle(client, automation_id)
    started = {run["automation"] for run in client.get("/api/automations/runs").json()["runs"]}
    assert started == open_to_them


def test_run_now_waits_a_few_minutes_between_two_runs(client):
    assert client.post("/api/automations/update_sweep/run").status_code == 202
    wait_idle(client, "update_sweep")
    again = client.post("/api/automations/update_sweep/run")
    assert again.status_code == 429
    assert error_of(again) == "error.automation_too_soon"
    assert client.post("/api/automations/removal_sweep/run").status_code == 202, "per automation"
    wait_idle(client, "removal_sweep")


def test_a_refused_run_now_does_not_start_the_wait(client):
    check = client.app.state.automations.get("update_sweep").check
    check.running = True
    assert client.post("/api/automations/update_sweep/run").status_code == 409
    check.running = False
    assert client.post("/api/automations/update_sweep/run").status_code == 202
    wait_idle(client, "update_sweep")


def test_run_now_needs_an_intune_role(client):
    client.app.state.intune.no_intune_role = True
    answer = client.post("/api/automations/update_sweep/run")
    assert answer.status_code == 403
    assert error_of(answer) == "error.intune_role_required"
    assert client.get("/api/automations/runs").json()["runs"] == []


def test_the_windows_build_switch_proves_a_role_on_compliance_policies(client):
    intune = client.app.state.intune
    before = len(intune.calls)
    assert client.put("/api/automations/windows_build", json={"enabled": False}).status_code == 200
    reads = [str(call) for call in intune.calls[before:]]
    assert any("deviceCompliancePolicies" in call for call in reads), reads


def test_who_switched_an_automation_off_is_shown(client):
    client.put("/api/automations/update_sweep", json={"enabled": False})
    row = rows(client)["update_sweep"]
    assert row["updated_by"] == "admin@example.test"
    assert row["updated_at"]


def test_the_history_lists_only_what_the_person_can_run():
    with make_client(permissions=[BASE, INVENTORY]) as client:
        store = client.app.state.automations.store
        store.record_run({"automation": "removal_sweep", "actor": "delegated:other@x"})
        store.record_run({"automation": "update_sweep", "actor": "delegated:other@x"})
        shown = {run["automation"] for run in client.get("/api/automations/runs").json()["runs"]}
    assert shown == {"removal_sweep"}


def test_the_page_offers_the_time_zones_the_server_accepts(client):
    zones = client.get("/api/automations").json()["time_zones"]
    assert "Europe/Paris" in zones and "UTC" in zones
    assert zones == sorted(zones)
