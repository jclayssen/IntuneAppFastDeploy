"""Pushing winget updates and following their rules over HTTP, against the fake Intune."""

import time

import pytest
from fastapi.testclient import TestClient

from .demo import build

BASE = "DeviceManagementApps.ReadWrite.All"
INVENTORY = "DeviceManagementManagedDevices.Read.All"
SCRIPTS = "DeviceManagementScripts.Read.All"
NPP = "Notepad++.Notepad++"
CHROME = "Google.Chrome"
PORTAL = "https://intune.microsoft.com/#view/Microsoft_Intune_Apps/SettingsMenu/~/0/appId/"


def make_client(**kwargs):
    test_client = TestClient(build(**kwargs))
    test_client.headers["X-IAFD"] = "1"
    return test_client


@pytest.fixture
def client():
    with make_client() as test_client:
        yield test_client


def wait(client, job):
    for _ in range(200):
        job = client.get(f"/api/jobs/{job['id']}").json()
        if job["state"] in ("done", "error"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def entry(package_id, device_ids, scope="machine"):
    return {"id": package_id, "scope": scope, "device_ids": device_ids}


def refused(client, packages, code, status=400):
    answer = client.post("/api/updates/push", json={"packages": packages})
    assert answer.status_code == status, answer.text
    assert answer.json()["error"]["code"] == code


def push(client, packages):
    answer = client.post("/api/updates/push", json={"packages": packages})
    assert answer.status_code == 200, answer.text
    return wait(client, answer.json())


def listed(client, package_id, scope="machine"):
    found = client.get("/api/updates").json()["packages"]
    return next(p for p in found if p["scope"] == scope and p["id"] == package_id)


def test_push_needs_device_groups():
    with make_client(permissions=[BASE, INVENTORY, SCRIPTS]) as locked:
        assert locked.get("/api/updates").json()["can_push"] is False
        answer = locked.post("/api/updates/push", json={"packages": [entry(NPP, ["dev-2"])]})
    assert answer.status_code == 403
    assert answer.json()["error"]["code"] == "error.permission_missing"


def test_push_refuses_unknown_device(client):
    # PC-DIRECTION-01 (dev-4) reported no Notepad++ update.
    refused(client, [entry(NPP, ["dev-2", "dev-4"])], "error.updates_unknown_device")
    refused(client, [entry("No.Such", ["dev-2"])], "error.updates_unknown_package")
    refused(client, [entry(NPP, [])], "error.updates_bad_devices")
    refused(client, [entry(NPP, ["../x"])], "error.updates_bad_devices")
    refused(client, [entry(NPP, ["dev-2"] * 2001)], "error.updates_too_many_devices")
    refused(client, [entry("a..b", ["dev-2"])], "error.updates_bad_id")
    refused(client, [entry(NPP, ["dev-2"], scope="all")], "error.updates_bad_scope")
    assert client.app.state.intune.groups == {}


def test_push_refuses_21_packages(client):
    refused(client, [entry(f"Some.App{n}", ["dev-2"]) for n in range(21)], "error.updates_too_many")
    refused(client, [], "error.updates_bad_packages")
    refused(client, ["Notepad++"], "error.updates_bad_packages")


def test_duplicate_package_in_one_push_refused(client):
    packages = [entry(NPP, ["dev-2"]), entry(NPP.upper(), ["dev-3"])]
    refused(client, packages, "error.updates_duplicate")
    # The same id in the other scope is another package.
    assert (
        client.post(
            "/api/updates/push",
            json={"packages": [entry(NPP, ["dev-2"]), entry(NPP, ["dev-2"], scope="user")]},
        ).json()["error"]["code"]
        == "error.updates_unknown_package"
    )


def test_push_job_reports_each_package(client):
    intune = client.app.state.intune
    client.get("/api/updates")
    # Gone from Intune since the collectors reported: only its package fails.
    del intune.devices["dev-1"]
    job = push(client, [entry(CHROME, ["DEV-1"]), entry(NPP, ["dev-2", "dev-6", "dev-2"])])
    assert job["state"] == "done", job
    chrome, npp = job["result"]["packages"]
    assert chrome == {
        "id": CHROME,
        "scope": "machine",
        "state": "failed",
        "error": {"code": "error.updates_unknown_device", "detail": ""},
    }
    assert npp["state"] == "done" and npp["missing"] == []
    rule = client.get(f"/api/updates/rules/{npp['rule_id']}").json()["rule"]
    assert rule["target"] == "8.7.4" and rule["name"] == "Notepad++"
    assert sorted(device["id"] for device in rule["devices"]) == ["dev-2", "dev-6"]
    assert intune.apps[npp["rule_id"]]["displayVersion"] == "8.7.4"


def test_list_shows_active_rule_on_package(client):
    assert listed(client, NPP)["rule"] is None
    assert client.get("/api/updates").json()["can_push"] is True
    job = push(client, [entry(NPP, ["dev-3"])])
    rule_id = job["result"]["packages"][0]["rule_id"]
    # The list was read again after the push, and the cached packages were not changed.
    assert listed(client, NPP)["rule"] == rule_id
    assert listed(client, CHROME)["rule"] is None
    assert "rule" not in client.app.state.demo_auth._session.data["updates"]["items"]["packages"][0]
    assert client.get("/api/updates/rules").json()["rules"][0]["id"] == rule_id


def test_rule_page_statuses_and_waiting_for(client):
    intune = client.app.state.intune
    job = push(client, [entry(NPP, ["dev-2", "dev-3", "dev-6"])])
    rule_id = job["result"]["packages"][0]["rule_id"]
    intune.update_results[rule_id] = {"dev-2": "installed", "dev-3": "failed"}
    page = client.get(f"/api/updates/rules/{rule_id}").json()
    assert page["portal_url"] == PORTAL + rule_id
    assert page["results"]["available"] is True
    assert page["results"]["counts"] == {"updated": 1, "failed": 1, "pending": 1}
    assert page["results"]["rows"][0]["state"] == "failed"
    assert page["waiting_for"] == ["PC-COMPTA-03", "PC-IT-01"]
    intune.statuses_not_found = True
    gone = client.get(f"/api/updates/rules/{rule_id}").json()
    assert gone["results"]["available"] is False and gone["results"]["rows"] == []
    missing = client.get("/api/updates/rules/no-such-rule")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "error.updates_rule_not_found"
    assert client.get("/api/updates/rules/a%20b").status_code == 400


def test_finish_moves_to_history(client):
    intune = client.app.state.intune
    job = push(client, [entry(NPP, ["dev-2"])])
    rule_id = job["result"]["packages"][0]["rule_id"]
    assert listed(client, NPP)["rule"] == rule_id
    answer = client.post(f"/api/updates/rules/{rule_id}/finish")
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"ok": True}
    assert rule_id not in intune.apps
    rules = client.get("/api/updates/rules").json()
    assert rules["rules"] == []
    assert rules["ended"][0]["id"] == rule_id and rules["ended"][0]["reason"] == "manual"
    assert rules["ended"][0]["ended_by"] == "admin@example.test"
    assert listed(client, NPP)["rule"] is None
    again = client.post(f"/api/updates/rules/{rule_id}/finish")
    assert again.status_code == 404
    assert again.json()["error"]["code"] == "error.updates_rule_not_found"


def test_finish_of_a_rule_changed_meanwhile_is_refused(client, monkeypatch):
    from iafd import updaterulesweb

    job = push(client, [entry(NPP, ["dev-2"])])
    rule_id = job["result"]["packages"][0]["rule_id"]
    monkeypatch.setattr(updaterulesweb.updatepush, "finish_update", lambda *a, **k: None)
    answer = client.post(f"/api/updates/rules/{rule_id}/finish")
    assert answer.status_code == 409
    assert answer.json()["error"]["code"] == "error.updates_rule_changed"


def test_demo_server_has_update_rules_to_show():
    """The demo (and so the screenshots) shows one active rule and two ended ones."""
    with make_client(update_rules=True) as demo:
        listed = demo.get("/api/updates/rules").json()
        [active] = listed["rules"]
        assert active["package_id"] == CHROME
        assert sorted(entry["reason"] for entry in listed["ended"]) == ["done", "expired"]
        states = {
            row["state"]
            for row in demo.get(f"/api/updates/rules/{active['id']}").json()["results"]["rows"]
        }
        assert states == {"updated", "failed", "not_applicable", "pending", "waiting"}


def _aggregate(scope, reports, stale=()):
    """An aggregate of one package whose devices reported these available versions."""
    key = f"{scope}|git.git"
    devices = [
        {"device_id": device_id, "available": available, "stale": device_id in stale}
        for device_id, available in reports
    ]
    package = {"key": key, "id": "Git.Git", "scope": scope, "name": "Git", "available": "99.0"}
    return {"packages": [package], "devices": {key: devices}}


def test_user_scope_target_is_the_most_common_version_of_the_pushed_devices():
    """A user controls the user-scope report: one inflated version must not set the target."""
    from iafd import updaterulesweb

    reports = [("dev-1", "2.0"), ("dev-2", "2.0"), ("dev-3", "99.0"), ("dev-4", "3.0")]
    items = _aggregate("user", reports)
    [plan] = updaterulesweb._planned(items, [("Git.Git", "user", ["dev-1", "dev-2", "dev-3"])])
    assert plan["target"] == "2.0"
    # A tie goes to the lower version; devices not pushed do not count.
    [plan] = updaterulesweb._planned(items, [("Git.Git", "user", ["dev-1", "dev-4"])])
    assert plan["target"] == "2.0"


def test_user_scope_target_stays_within_what_two_devices_report():
    """One device pushed alone with an inflated version gets what a second device confirms."""
    from iafd import updaterulesweb

    items = _aggregate("user", [("dev-1", "2.0"), ("dev-2", "99999"), ("dev-3", "2.1")])
    [plan] = updaterulesweb._planned(items, [("Git.Git", "user", ["dev-2"])])
    assert plan["target"] == "2.1"
    assert plan["ceiling"] == "2.1"


def test_an_old_report_does_not_back_a_user_scope_version():
    """A device whose report is old (perhaps gone) cannot be the second device."""
    from iafd import updaterulesweb

    reports = [("dev-1", "99999"), ("dev-2", "99999"), ("dev-3", "2.0")]
    items = _aggregate("user", reports, stale={"dev-2"})
    [plan] = updaterulesweb._planned(items, [("Git.Git", "user", ["dev-1"])])
    assert (plan["target"], plan["ceiling"]) == ("2.0", "2.0")


def test_versions_written_differently_count_as_one_in_the_user_scope_vote():
    from iafd import updaterulesweb

    reports = [("dev-1", "2.0"), ("dev-2", "2"), ("dev-3", "1.5")]
    items = _aggregate("user", reports)
    pushed = ["dev-1", "dev-2", "dev-3"]
    # "2.0" and "2" are one version with two votes, not two versions with one each.
    [plan] = updaterulesweb._planned(items, [("Git.Git", "user", pushed)])
    assert plan["target"] == "2.0"


def test_user_scope_target_of_a_lone_report_is_not_corroborated():
    from iafd import updaterulesweb

    items = _aggregate("user", [("dev-1", "99999")])
    [plan] = updaterulesweb._planned(items, [("Git.Git", "user", ["dev-1"])])
    assert plan["target"] == "99999"
    assert plan["ceiling"] == ""


def test_machine_scope_target_is_the_highest_of_the_pushed_devices():
    """What other devices report does not set the version of the ones pushed."""
    from iafd import updaterulesweb

    items = _aggregate("machine", [("dev-1", "2.0"), ("dev-2", "2.0"), ("dev-3", "99.0")])
    [plan] = updaterulesweb._planned(items, [("Git.Git", "machine", ["dev-1", "dev-2"])])
    assert plan["target"] == "2.0"
    # The machine-scope collector runs as SYSTEM: its report is not the user's to forge.
    assert plan["ceiling"] is None
    [plan] = updaterulesweb._planned(items, [("Git.Git", "machine", ["dev-1", "dev-3"])])
    assert plan["target"] == "99.0"


def test_machine_scope_target_leaves_old_reports_out_unless_all_are_old():
    from iafd import updaterulesweb

    reports = [("dev-1", "2.0"), ("dev-2", "3.0"), ("dev-3", "4.0")]
    items = _aggregate("machine", reports, stale={"dev-2", "dev-3"})
    [plan] = updaterulesweb._planned(items, [("Git.Git", "machine", ["dev-1", "dev-2"])])
    assert plan["target"] == "2.0"
    [plan] = updaterulesweb._planned(items, [("Git.Git", "machine", ["dev-2", "dev-3"])])
    assert plan["target"] == "4.0"


def test_the_push_sends_the_planned_target(monkeypatch):
    from iafd import updaterulesweb

    class FakeGraph:
        def managed_devices(self):
            return [{"id": "dev-1", "deviceName": "PC-1", "azureADDeviceId": "aad-1"}]

    class FakeJob:
        work_dir = None
        result = None

        def set_step(self, *_):
            pass

        def set_progress(self, *_):
            pass

    sent = []
    monkeypatch.setattr(
        updaterulesweb.updatepush,
        "push_all",
        lambda graph, rules, items, *rest: sent.extend(items) or [{"state": "done"}],
    )
    items = _aggregate("user", [("dev-1", "2.0")])
    planned = updaterulesweb._planned(items, [("Git.Git", "user", ["dev-1"])])
    updaterulesweb._push(FakeGraph(), None, planned, "admin", FakeJob())
    assert [(item.target, item.ceiling) for item in sent] == [("2.0", "")]
