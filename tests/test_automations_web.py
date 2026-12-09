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


# --------------------------------------------------------------------------- app-only


@pytest.fixture
def app_client():
    with make_client(app_only=True) as test_client:
        yield test_client


def test_without_an_identity_the_page_says_the_tool_never_acts_alone(client):
    page = client.get("/api/automations").json()
    assert page["app_only"]["state"] == "not_configured"
    assert page["app_only"]["paused"] is False
    row = rows(client)["win32_apps"]
    assert row["execution"] == "delegated"
    assert row["app_capable"] is True
    assert rows(client)["removal_sweep"]["app_capable"] is False


def test_an_automation_cannot_be_switched_to_an_identity_that_is_not_set(client):
    answer = client.put("/api/automations/win32_apps", json={"execution": "app"})
    assert answer.status_code == 409
    assert error_of(answer) == "error.app_only_not_configured"
    assert rows(client)["win32_apps"]["execution"] == "delegated"


def test_an_automation_is_switched_to_the_tool_and_back(app_client):
    answer = app_client.put("/api/automations/win32_apps", json={"execution": "app"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["automation"]["execution"] == "app"
    record = app_client.app.state.automations.store.record("win32_apps")
    assert record["execution_by"] == "admin@example.test"

    back = app_client.put("/api/automations/win32_apps", json={"execution": "delegated"})
    assert back.json()["automation"]["execution"] == "delegated"


def test_a_sweep_that_deletes_can_never_be_switched_to_the_tool(app_client):
    answer = app_client.put("/api/automations/removal_sweep", json={"execution": "app"})
    assert answer.status_code == 400
    assert error_of(answer) == "error.app_only_not_allowed"
    assert rows(app_client)["removal_sweep"]["execution"] == "delegated"


@pytest.mark.parametrize(
    "body", [{"execution": "root"}, {"execution": "app", "enabled": True}, {"execution": 1}]
)
def test_a_bad_execution_is_refused(app_client, body):
    answer = app_client.put("/api/automations/win32_apps", json=body)
    assert answer.status_code == 400
    assert rows(app_client)["win32_apps"]["execution"] == "delegated"


def test_switching_to_the_tool_needs_an_intune_role(app_client):
    app_client.app.state.intune.no_intune_role = True
    answer = app_client.put("/api/automations/win32_apps", json={"execution": "app"})
    assert answer.status_code == 403
    assert error_of(answer) == "error.intune_role_required"


def test_the_tool_is_paused_and_resumed_from_the_page(app_client):
    answer = app_client.put("/api/automations/app-only", json={"paused": True})
    assert answer.status_code == 200, answer.text
    assert answer.json()["app_only"]["paused"] is True
    assert answer.json()["app_only"]["by"] == "admin@example.test"
    page = app_client.get("/api/automations").json()
    assert page["app_only"]["paused"] is True

    resumed = app_client.put("/api/automations/app-only", json={"paused": False})
    assert resumed.json()["app_only"]["paused"] is False


@pytest.mark.parametrize("body", [{"paused": "yes"}, {}, {"paused": True, "x": 1}])
def test_a_bad_pause_is_refused(app_client, body):
    answer = app_client.put("/api/automations/app-only", json=body)
    assert answer.status_code == 400


def test_pausing_needs_an_intune_role(app_client):
    app_client.app.state.intune.no_intune_role = True
    answer = app_client.put("/api/automations/app-only", json={"paused": True})
    assert answer.status_code == 403


def test_the_timer_publishes_as_the_tool_and_deletes_nothing(app_client):
    app = app_client.app
    app.state.scheduler.close()  # the test runs the pass, not the timer's thread
    app.state.automations.store.set_execution("winget_apps", "app", "a", "now")
    check = app.state.automations.get("winget_apps").check
    check.start = lambda work: work()
    # A day after the check the sign-in of the test client started.
    check.clock = lambda: time.time() + 2 * 24 * 3600

    app.state.automations.daily_pass(time.time())

    run = next(
        run
        for run in app.state.automations.store.runs()
        if run["automation"] == "winget_apps" and run["trigger"] == "timer"
    )
    assert run["actor"] == "app:winget_apps"
    assert run["trigger"] == "timer"
    assert run["result"] == "done"
    assert not [call for call in app.state.intune.calls if call[0] == "DELETE"]


def test_a_graph_of_the_tool_refuses_deletes(app_client):
    from iafd.auth import Session
    from iafd.graph import GraphError

    session = app_client.app.state.app_identity.session("win32_apps")
    graph = app_client.app.state.make_graph(session)
    with pytest.raises(GraphError) as raised:
        graph.delete_app("app-1")
    assert raised.value.code == "app_only_no_delete"
    assert isinstance(session, Session)


def test_a_pause_stops_a_run_of_the_tool_between_two_requests(app_client):
    from iafd.apponly import AppOnlyError

    session = app_client.app.state.app_identity.session("win32_apps")
    graph = app_client.app.state.make_graph(session)
    graph.request("GET", "/deviceAppManagement/mobileApps")
    app_client.put("/api/automations/app-only", json={"paused": True})

    with pytest.raises(AppOnlyError) as raised:
        graph.request("GET", "/deviceAppManagement/mobileApps")
    assert raised.value.code == "error.app_only_paused"


def test_the_state_of_the_identity_is_told_only_after_the_role_is_proven(client):
    client.app.state.intune.no_intune_role = True
    answer = client.put("/api/automations/win32_apps", json={"execution": "app"})
    assert answer.status_code == 403
    assert error_of(answer) == "error.intune_role_required"


def test_without_a_role_the_page_tells_only_the_state_of_the_identity(app_client):
    app_client.app.state.intune.no_intune_role = True
    page = app_client.get("/api/automations").json()
    assert page["app_only"] == {"state": "ready", "paused": False, "limited": True}


def test_with_a_role_the_page_tells_the_registration_and_certificate(app_client):
    app_only = app_client.get("/api/automations").json()["app_only"]
    assert app_only["client_id"]
    assert app_only["not_after"]
    assert "limited" not in app_only


def test_a_pause_during_a_run_of_the_tool_ends_it_unfinished_without_an_alert(app_client):
    app = app_client.app
    app.state.scheduler.close()
    store = app.state.automations.store
    store.set_execution("winget_apps", "app", "a", "now")
    store.set_app_only_paused(False, "a", "now")
    check = app.state.automations.get("winget_apps").check
    check.start = lambda work: work()
    check.clock = lambda: time.time() + 2 * 24 * 3600
    real = check.make_graph

    def paused_after_start(session):
        store.set_app_only_paused(True, "b", "now")  # pressed once the run has started
        return real(session)

    check.make_graph = paused_after_start
    sent = []
    app.state.notifier.emit = lambda alert: sent.append(alert) or {}

    app.state.automations.daily_pass(time.time())

    run = next(
        run
        for run in store.runs()
        if run["automation"] == "winget_apps" and run["trigger"] == "timer"
    )
    assert run["result"] == "incomplete"
    assert [alert for alert in sent if alert.event == "failed"] == []
