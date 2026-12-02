"""The Scripts section over HTTP, against the fake Intune."""

import base64

import pytest
from fastapi.testclient import TestClient

from .demo import build

GROUP = "55555555-5555-5555-5555-000000000001"
DAILY = {"type": "daily", "interval": 1, "time": "08:00"}


@pytest.fixture
def client():
    with TestClient(build()) as test_client:
        test_client.headers["X-IAFD"] = "1"
        yield test_client


def script_id(client, name):
    scripts = client.get("/api/scripts").json()["scripts"]
    return next(item["id"] for item in scripts if item["name"] == name)


def test_the_list_splits_detections_from_remediations_with_their_counts(client):
    scripts = client.get("/api/scripts").json()["scripts"]
    kinds = {item["name"]: item["kind"] for item in scripts}
    assert kinds["Uptime des postes"] == "detection"
    assert kinds["Nettoyage du dossier Temp"] == "remediation"
    uptime = next(item for item in scripts if item["name"] == "Uptime des postes")
    assert uptime["summary"]["ok"] == 6
    assert uptime["summary"]["pending"] == 1 and uptime["summary"]["error"] == 1
    office = next(item for item in scripts if item["publisher"] == "Microsoft")
    assert office["read_only"] is True


def test_the_list_is_kept_a_few_minutes(client):
    intune = client.app.state.intune
    client.get("/api/scripts")
    calls = len(intune.calls)
    client.get("/api/scripts")
    assert len(intune.calls) == calls
    client.get("/api/scripts?refresh=true")
    assert len(intune.calls) > calls


def test_the_detail_shows_both_scripts_and_the_schedule(client):
    detail = client.get(f"/api/scripts/{script_id(client, 'Uptime des postes')}").json()
    assert "Get-UptimeReport" in detail["script"]["detection_script"]
    assert detail["assignments"] == [
        {
            "type": "allDevices",
            "id": None,
            "filter_id": None,
            "filter_type": None,
            "remediate": False,
            "schedule": {"type": "daily", "interval": 1, "time": "08:00", "date": "", "utc": False},
            "name": "",
        }
    ]


def test_results_are_split_into_columns_and_sorted_by_value(client):
    found = client.get(
        f"/api/scripts/{script_id(client, 'Uptime des postes')}/results",
        params={"sort": "f:UptimeDays", "desc": "true"},
    ).json()
    assert found["columns"][:3] == ["UptimeDays", "LastBoot", "FastStartup"]
    days = [row["fields"].get("UptimeDays") for row in found["items"]]
    assert days[:3] == ["41.7", "27.0", "12.4"]
    assert days[-1] is None  # devices without an answer come last
    assert found["counts"] == {"success": 6, "pending": 1, "scriptError": 1}
    error = next(row for row in found["items"] if row["detection"] == "scriptError")
    assert error["detection_error"] == "Get-CimInstance : Access denied"
    assert error["device"]  # the name of the device comes with the state


def test_the_whole_output_is_returned_never_cut(client):
    found = client.get(f"/api/scripts/{script_id(client, 'Version du BIOS')}/results").json()
    assert all(len(row["output"]) > 200 for row in found["items"])
    assert all(row["format"] == "text" for row in found["items"])


def test_a_list_output_can_be_shown_one_row_per_program(client):
    sid = script_id(client, "Applications installées")
    devices = client.get(f"/api/scripts/{sid}/results").json()
    assert devices["has_items"] is True and devices["total"] == 8
    programs = client.get(
        f"/api/scripts/{sid}/results", params={"view": "items", "q": "chrome"}
    ).json()
    assert programs["total"] == 7
    assert {row["fields"]["Name"] for row in programs["items"]} == {"Google Chrome"}
    assert programs["columns"] == ["Name", "Version"]


def test_remediations_keep_before_after_and_errors(client):
    found = client.get(
        f"/api/scripts/{script_id(client, 'Nettoyage du dossier Temp')}/results",
        params={"q": "setup.log"},
    ).json()
    (row,) = found["items"]
    assert row["pre_output"] == "Temp=3.2 GB; Seuil=2 GB"
    assert row["post_output"] == "Temp=3.1 GB; Seuil=2 GB"
    assert row["fields"] == {"Temp": "3.1 GB", "Seuil": "2 GB"}
    assert "being used" in row["remediation_error"]


def test_without_the_device_names_the_results_still_come(client):
    client.app.state.intune.refuse_device_expand = True
    found = client.get(f"/api/scripts/{script_id(client, 'Version du BIOS')}/results").json()
    assert found["total"] == 8
    assert {row["device"] for row in found["items"]} == {""}
    assert all(row["device_id"].startswith("dev-") for row in found["items"])


def test_the_csv_export_is_safe_to_open_in_a_spreadsheet(client):
    intune = client.app.state.intune
    sid = script_id(client, "Version du BIOS")
    intune.health_states[sid][0]["preRemediationDetectionScriptOutput"] = "=HYPERLINK(1)"
    client.get(f"/api/scripts/{sid}/results?refresh=true")
    answer = client.get(f"/api/scripts/{sid}/results.csv", params={"sep": ";"})
    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("text/csv")
    assert "attachment" in answer.headers["content-disposition"]
    text = answer.content.decode("utf-8")
    assert text.startswith("\ufeffdevice;user;device_id")
    assert "'=HYPERLINK(1)" in text
    assert ";=HYPERLINK" not in text


def test_column_names_written_by_a_device_cannot_be_formulas_either(client):
    intune = client.app.state.intune
    sid = script_id(client, "Version du BIOS")
    intune.health_states[sid][0]["preRemediationDetectionScriptOutput"] = '{"@SUM(1+1)":1}'
    client.get(f"/api/scripts/{sid}/results?refresh=true")
    header = client.get(f"/api/scripts/{sid}/results.csv").content.decode("utf-8").splitlines()[0]
    assert ",'@SUM(1+1)," in header


def test_the_csv_export_has_one_column_per_field(client):
    sid = script_id(client, "Espace disque - dossiers")
    text = client.get(f"/api/scripts/{sid}/results.csv").content.decode("utf-8")
    header = text.splitlines()[0]
    assert "C:\\Users" in header and "C:\\Windows\\Temp" in header


def test_create_a_detection_from_a_template_and_assign_it(client):
    intune = client.app.state.intune
    rendered = client.post(
        "/api/scripts/templates/folder_size", json={"paths": ["C:\\Users"]}
    ).json()["script"]
    created = client.post(
        "/api/scripts",
        json={
            "script": {"name": "Taille de C:\\Users", "detection": rendered},
            "targets": [{"type": "group", "id": GROUP, "schedule": DAILY}],
        },
    )
    assert created.status_code == 200, created.text
    new_id = created.json()["id"]
    script = intune.health_scripts[new_id]
    assert base64.b64decode(script["detectionScriptContent"]).decode("utf-8-sig") == rendered
    assert script["remediationScriptContent"] == ""
    (assignment,) = intune.health_assignments[new_id]
    assert assignment["runRemediationScript"] is False
    # The list shows the new script without waiting for the cache to expire.
    assert "Taille de C:\\Users" in [
        s["name"] for s in client.get("/api/scripts").json()["scripts"]
    ]


def test_a_bad_form_asks_nothing_of_intune(client):
    intune = client.app.state.intune
    calls = len(intune.calls)
    answer = client.post(
        "/api/scripts",
        json={"script": {"name": "x", "detection": "exit 0"}, "targets": [{"type": "nope"}]},
    )
    assert answer.status_code == 400
    assert answer.json()["error"]["code"] == "error.script_bad_targets"
    assert len(intune.calls) == calls


@pytest.mark.parametrize("script", ["exit 0", ["exit 0"], 1])
def test_a_script_that_is_not_an_object_is_refused_as_a_bad_form(client, script):
    intune = client.app.state.intune
    calls = len(intune.calls)
    answer = client.post("/api/scripts", json={"script": script})
    assert answer.status_code == 400
    assert answer.json()["error"]["code"] == "error.script_bad_form"
    assert len(intune.calls) == calls


def test_change_a_script_sends_only_what_changed(client):
    intune = client.app.state.intune
    sid = script_id(client, "Version du BIOS")
    detail = client.get(f"/api/scripts/{sid}").json()["script"]
    answer = client.patch(
        f"/api/scripts/{sid}",
        json={
            "name": detail["name"],
            "description": "Firmware",
            "publisher": detail["publisher"],
            "detection": detail["detection_script"],
            "remediation": "",
            "run_as": "system",
        },
    )
    assert answer.json() == {"changed": ["description"], "realigned": 0}
    assert intune.health_scripts[sid]["description"] == "Firmware"


def test_adding_a_remediation_turns_it_on_in_every_assignment(client):
    intune = client.app.state.intune
    sid = script_id(client, "Uptime des postes")
    detail = client.get(f"/api/scripts/{sid}").json()["script"]
    form = {
        "name": detail["name"],
        "description": detail["description"],
        "publisher": detail["publisher"],
        "detection": detail["detection_script"],
        "run_as": "system",
    }
    answer = client.patch(f"/api/scripts/{sid}", json={**form, "remediation": "Restart-Computer"})
    assert answer.json() == {"changed": ["remediationScriptContent"], "realigned": 1}
    (assignment,) = intune.health_assignments[sid]
    assert assignment["runRemediationScript"] is True
    assert assignment["runSchedule"]["time"].startswith("08:00")
    kinds = {item["name"]: item["kind"] for item in client.get("/api/scripts").json()["scripts"]}
    assert kinds["Uptime des postes"] == "remediation"
    # And back: without a remediation script, no assignment asks to run one.
    assert (
        client.patch(f"/api/scripts/{sid}", json={**form, "remediation": ""}).json()["realigned"]
        == 1
    )
    assert intune.health_assignments[sid][0]["runRemediationScript"] is False


def test_a_refused_assignment_still_returns_the_new_script(client):
    intune = client.app.state.intune
    intune.refuse_health_assign = True
    answer = client.post(
        "/api/scripts",
        json={
            "script": {"name": "Half made", "detection": "exit 0"},
            "targets": [{"type": "allDevices", "schedule": DAILY}],
        },
    )
    assert answer.status_code == 200
    result = answer.json()
    assert result["id"] in intune.health_scripts
    # What Graph answered stays in the server log: the browser only learns it was refused.
    assert result == {"id": result["id"], "assigned": False}


def test_kinds_are_read_from_each_script_when_the_list_leaves_the_content_out(client):
    client.app.state.intune.list_without_content = True
    kinds = {item["name"]: item["kind"] for item in client.get("/api/scripts").json()["scripts"]}
    assert kinds["Nettoyage du dossier Temp"] == "remediation"
    assert kinds["Uptime des postes"] == "detection"


def test_counts_that_cannot_be_read_are_not_shown_as_zero(client):
    client.app.state.intune.refuse_summaries = True
    scripts = client.get("/api/scripts").json()["scripts"]
    assert scripts and all(item["summary"]["known"] is False for item in scripts)


def test_microsoft_scripts_cannot_be_changed(client):
    intune = client.app.state.intune
    sid = script_id(client, "Restart stopped Office C2R svc")
    for method, path, body in (
        ("PATCH", f"/api/scripts/{sid}", {"name": "x", "detection": "exit 0"}),
        ("PUT", f"/api/scripts/{sid}/assignments", {"targets": []}),
        ("POST", f"/api/scripts/{sid}/delete", {"confirm": "Restart stopped Office C2R svc"}),
    ):
        answer = client.request(method, path, json=body)
        assert answer.status_code == 400, (method, path)
        assert answer.json()["error"]["code"] == "error.script_read_only"
    assert sid in intune.health_scripts


def test_replace_the_assignments_of_a_remediation(client):
    intune = client.app.state.intune
    sid = script_id(client, "Nettoyage du dossier Temp")
    answer = client.put(
        f"/api/scripts/{sid}/assignments",
        json={"targets": [{"type": "allDevices", "schedule": {"type": "hourly", "interval": 6}}]},
    )
    assert answer.json() == {"assigned": 1}
    assert intune.health_assignments[sid][0]["runRemediationScript"] is True


def test_delete_needs_the_name_typed_on_the_server_too(client):
    intune = client.app.state.intune
    sid = script_id(client, "Version du BIOS")
    for typed in ("", "version du bios", "Version"):
        answer = client.post(f"/api/scripts/{sid}/delete", json={"confirm": typed})
        assert answer.json()["error"]["code"] == "error.script_confirm"
    assert sid in intune.health_scripts
    assert client.post(f"/api/scripts/{sid}/delete", json={"confirm": "Version du BIOS"}).json()
    assert sid not in intune.health_scripts


def test_identifiers_are_checked_before_reaching_graph(client):
    calls = len(client.app.state.intune.calls)
    for path in ("/api/scripts/..", "/api/scripts/a%20b/results", "/api/scripts/x'y/results.csv"):
        assert client.get(path).status_code in (400, 404), path
    assert len(client.app.state.intune.calls) == calls
