"""Payloads of detection / remediation scripts, and the ready-made templates."""

import base64
import json
import re

import pytest

from iafd import healthscripts, scripttemplates, winget
from iafd.appmodel import FormError
from iafd.healthscripts import (
    assignments_body,
    clean_form,
    decode,
    device_row,
    schedule_body,
    script_body,
    script_patch,
)

GROUP = "55555555-5555-5555-5555-000000000001"
FILTER = "66666666-6666-6666-6666-000000000001"


def form(**changes):
    return {"name": "Uptime", "detection": "Write-Output 1\nexit 0", **changes}


def test_kind_follows_the_remediation_script():
    encoded = base64.b64encode(b"\xef\xbb\xbfRemove-Item x").decode()
    assert healthscripts.kind({"remediationScriptContent": encoded}) == "remediation"
    assert healthscripts.kind({"remediationScriptContent": ""}) == "detection"
    blank = base64.b64encode(b"  \n").decode()
    assert healthscripts.kind({"remediationScriptContent": blank}) == "detection"
    assert healthscripts.kind({}) == "detection"


def test_decode_drops_the_byte_order_mark_and_survives_bad_content():
    assert decode(base64.b64encode("\ufeffécrit".encode()).decode()) == "écrit"
    assert decode("not base64 !!!") == ""
    assert decode(None) == ""


def test_a_new_script_carries_both_scripts_with_a_byte_order_mark():
    body = script_body(clean_form(form(remediation="Restart-Service x", run_as="user")))
    assert body["displayName"] == "Uptime"
    assert body["runAsAccount"] == "user"
    assert body["runAs32Bit"] is False and body["enforceSignatureCheck"] is False
    assert base64.b64decode(body["detectionScriptContent"]).startswith(b"\xef\xbb\xbf")
    assert decode(body["remediationScriptContent"]) == "Restart-Service x"
    assert body["publisher"] == "IntuneAppFastDeploy"


def test_a_detection_only_script_sends_no_remediation():
    assert script_body(clean_form(form(remediation="  ")))["remediationScriptContent"] == ""


@pytest.mark.parametrize(
    ("changes", "key"),
    [
        ({"name": " "}, "error.script_name"),
        ({"name": "x" * 201}, "error.script_name"),
        ({"detection": ""}, "error.script_detection"),
        ({"detection": "a\x00b"}, "error.script_detection"),
        ({"detection": "x" * (200 * 1024 + 1)}, "error.script_too_large"),
        ({"run_as": "admin"}, "error.script_bad_run_as"),
        ({"description": "x" * 1501}, "error.script_description"),
    ],
)
def test_the_form_is_checked(changes, key):
    with pytest.raises(FormError) as caught:
        clean_form(form(**changes))
    assert str(caught.value) == key


def test_only_true_turns_a_switch_on():
    clean = clean_form(form(run_32bit="true", signature_check=1))
    assert clean["run_32bit"] is False and clean["signature_check"] is False


def test_a_change_sends_only_what_changed():
    current = {
        **script_body(clean_form(form(description="old"))),
        "id": "x",
        "isGlobalScript": False,
    }
    changes = script_patch(current, clean_form(form(description="new")))
    assert changes == {"description": "new"}
    changed = script_patch(current, clean_form(form(description="old", detection="exit 1")))
    assert list(changed) == ["detectionScriptContent"]
    assert script_patch(current, clean_form(form(description="old"))) == {}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            {"type": "hourly", "interval": 4},
            {"@odata.type": "#microsoft.graph.deviceHealthScriptHourlySchedule", "interval": 4},
        ),
        (
            {"type": "daily", "interval": 1, "time": "08:30"},
            {
                "@odata.type": "#microsoft.graph.deviceHealthScriptDailySchedule",
                "interval": 1,
                "time": "08:30:00",
                "useUtc": False,
            },
        ),
        (
            {"type": "once", "interval": 1, "time": "23:59", "date": "2026-12-01", "utc": True},
            {
                "@odata.type": "#microsoft.graph.deviceHealthScriptRunOnceSchedule",
                "interval": 1,
                "time": "23:59:00",
                "useUtc": True,
                "date": "2026-12-01",
            },
        ),
    ],
)
def test_schedules(raw, expected):
    assert schedule_body(raw) == expected


@pytest.mark.parametrize(
    ("raw", "key"),
    [
        ({"type": "weekly"}, "error.script_bad_schedule"),
        ({"type": "hourly", "interval": 0}, "error.script_bad_interval"),
        ({"type": "hourly", "interval": 24}, "error.script_bad_interval"),
        ({"type": "hourly", "interval": "2"}, "error.script_bad_interval"),
        ({"type": "daily", "interval": 1, "time": "8:30"}, "error.script_bad_time"),
        ({"type": "daily", "interval": 1, "time": "24:00"}, "error.script_bad_time"),
        (
            {"type": "once", "interval": 1, "time": "08:00", "date": "01/12/2026"},
            "error.script_bad_date",
        ),
    ],
)
def test_bad_schedules_are_refused(raw, key):
    with pytest.raises(FormError) as caught:
        schedule_body(raw)
    assert str(caught.value) == key


def test_assignments_each_with_its_schedule_and_the_remediation_switch():
    daily = {"type": "daily", "interval": 1, "time": "08:00"}
    body = assignments_body(
        [
            {
                "type": "group",
                "id": GROUP,
                "schedule": daily,
                "filter_id": FILTER,
                "filter_type": "include",
            },
            {"type": "allDevices", "schedule": {"type": "hourly", "interval": 2}},
            {"type": "exclusion", "id": "55555555-5555-5555-5555-000000000002"},
        ],
        remediation=True,
    )
    assert [item["target"]["@odata.type"] for item in body] == [
        "#microsoft.graph.groupAssignmentTarget",
        "#microsoft.graph.allDevicesAssignmentTarget",
        "#microsoft.graph.exclusionGroupAssignmentTarget",
    ]
    assert body[0]["target"]["deviceAndAppManagementAssignmentFilterId"] == FILTER
    assert [item["runRemediationScript"] for item in body] == [True, True, False]
    assert "runSchedule" not in body[2]
    assert (
        assignments_body([{"type": "allUsers", "schedule": daily}], False)[0][
            "runRemediationScript"
        ]
        is False
    )


@pytest.mark.parametrize(
    "targets",
    [
        "all",
        [{"type": "everyone"}],
        [{"type": "group", "id": "x' or 1 eq 1"}],
        [
            {
                "type": "group",
                "id": GROUP,
                "filter_id": FILTER,
                "filter_type": "maybe",
                "schedule": {"type": "hourly", "interval": 1},
            }
        ],
        [{"type": "allDevices", "schedule": {"type": "hourly", "interval": 1}}] * 2,
        [{"type": "allDevices", "schedule": {"type": "hourly", "interval": 1}}] * 51,
    ],
)
def test_bad_targets_are_refused(targets):
    with pytest.raises(FormError):
        assignments_body(targets, False)


def test_reading_an_assignment_back_gives_what_the_form_sends():
    sent = assignments_body(
        [
            {
                "type": "group",
                "id": GROUP,
                "schedule": {
                    "type": "once",
                    "interval": 1,
                    "time": "07:15",
                    "date": "2026-12-24",
                    "utc": True,
                },
            }
        ],
        remediation=False,
    )[0]
    # Graph answers the time with fractions of a second.
    sent["runSchedule"]["time"] = "07:15:00.0000000"
    described = healthscripts.describe_assignment(sent)
    assert described == {
        "type": "group",
        "id": GROUP,
        "filter_id": None,
        "filter_type": None,
        "remediate": False,
        "schedule": {
            "type": "once",
            "interval": 1,
            "time": "07:15",
            "date": "2026-12-24",
            "utc": True,
        },
    }


def test_counts_read_as_null_are_zero_and_missing_counts_are_unknown():
    summary = healthscripts.summarize({"id": "x"}, {"detectionScriptErrorDeviceCount": None})
    assert summary["summary"]["error"] == 0 and summary["summary"]["known"] is True
    assert healthscripts.summarize({"id": "x"}, None)["summary"]["known"] is False


def test_the_remediation_switch_follows_the_script_and_spares_exclusions():
    current = [
        {
            "id": "a",
            "target": {"@odata.type": healthscripts.TARGETS["allDevices"]},
            "runRemediationScript": False,
            "runSchedule": {"interval": 1},
        },
        {
            "id": "b",
            "target": {"@odata.type": healthscripts.TARGETS["exclusion"], "groupId": GROUP},
            "runRemediationScript": False,
        },
    ]
    sent = healthscripts.with_remediation(current, True)
    assert [item["runRemediationScript"] for item in sent] == [True, False]
    assert all("id" not in item for item in sent)
    assert sent[0]["runSchedule"] == {"interval": 1}
    assert current[0]["runRemediationScript"] is False  # the input is left as it was


def test_a_device_row_keeps_every_output_and_reads_the_current_one():
    row = device_row(
        {
            "id": "s1:dev-1",
            "detectionState": "fail",
            "remediationState": "success",
            "preRemediationDetectionScriptOutput": "Temp=3 GB",
            "postRemediationDetectionScriptOutput": "Temp=0.1 GB",
            "remediationScriptError": "",
            "managedDevice": {"id": "dev-1", "deviceName": "PC-1", "userPrincipalName": "a@b"},
        }
    )
    assert row["device"] == "PC-1" and row["device_id"] == "dev-1"
    assert row["output"] == "Temp=0.1 GB" and row["pre_output"] == "Temp=3 GB"
    assert row["fields"] == {"Temp": "0.1 GB"}
    without_device = device_row({"id": "s1:dev-9", "preRemediationDetectionScriptOutput": ""})
    assert without_device["device_id"] == "dev-9" and without_device["device"] == ""
    assert without_device["format"] == "empty"


# --------------------------------------------------------------------------- templates


def embedded(script: str) -> dict:
    match = re.search(r"\$ConfigBase64 = '([A-Za-z0-9+/=]+)'", script)
    return json.loads(base64.b64decode(match.group(1)))


def test_each_template_embeds_its_settings_as_data_only():
    hostile = "x'; Remove-Item C:\\ -Recurse; '"
    script = scripttemplates.render("folder_size", {"paths": [hostile, "C:\\Users"]})
    assert hostile not in script
    assert embedded(script) == {"paths": [hostile, "C:\\Users"]}
    assert "@@CONFIG@@" not in script


def test_templates_settings_are_checked():
    assert embedded(scripttemplates.render("installed_apps", {"names": "Chrome\n\nZoom"})) == {
        "names": ["Chrome", "Zoom"],
        "max_length": scripttemplates.OUTPUT_LIMIT,
    }
    assert embedded(scripttemplates.render("uptime")) == {}
    for template, raw in (
        ("folder_size", {"paths": []}),
        ("folder_size", {"paths": ["x" * 261]}),
        ("installed_apps", {"names": ["a"] * 21}),
        ("installed_apps", {"names": 3}),
        ("nope", {}),
    ):
        with pytest.raises(FormError):
            scripttemplates.render(template, raw)


def test_the_windows_update_model_renders():
    script = scripttemplates.render("windows_update")
    assert len(re.findall(r"^\s*\$ConfigBase64\s*=", script, re.MULTILINE)) == 1
    assert "@@CONFIG@@" not in script
    assert script.isascii()
    assert len(script.encode("utf-8")) <= healthscripts.MAX_SCRIPT_BYTES
    offered = {template["id"]: template for template in scripttemplates.catalogue()}
    assert offered["windows_update"]["params"] == []


def test_the_windows_update_model_embeds_its_marker():
    script = scripttemplates.render("windows_update", {})
    assert winget.embedded_config(script) == {"collector": "windows_update", "v": 1}
    assert scripttemplates.WINDOWS_UPDATE_COLLECTOR == "windows_update"


def test_every_template_targets_windows_powershell_5_1():
    texts = {
        template["file"]: (scripttemplates.FOLDER / template["file"]).read_text(encoding="utf-8")
        for template in scripttemplates.TEMPLATES.values()
    }
    # The collector as it is sent, with the shared winget functions pasted in.
    for scope in winget.SCOPES:
        texts[f"winget_updates ({scope})"] = scripttemplates.render(
            "winget_updates", {"scope": scope}
        )
    for name, text in texts.items():
        for token in ("??", "?.", "&&", "||"):
            assert token not in text, (name, token)
        assert "exit 0" in text


def collector_payload(script: str, run_as: str) -> dict:
    content = base64.b64encode(script.encode("utf-8-sig")).decode()
    return {"id": "s1", "detectionScriptContent": content, "runAsAccount": run_as}


@pytest.mark.parametrize(("scope", "run_as"), [("machine", "system"), ("user", "user")])
def test_the_winget_template_embeds_its_scope(scope, run_as):
    script = scripttemplates.render("winget_updates", {"scope": scope})
    assert embedded(script) == {"collector": "winget_updates", "v": 1, "scope": scope}
    info = winget.collector(collector_payload(script, run_as))
    assert info is not None
    assert (info["scope"], info["misconfigured"], info["outdated"]) == (scope, False, False)


@pytest.mark.parametrize("raw", [{}, {"scope": "all"}, {"scope": "Machine"}, {"scope": 3}, None])
def test_the_winget_template_refuses_another_scope(raw):
    with pytest.raises(FormError) as caught:
        scripttemplates.render("winget_updates", raw)
    assert caught.value.args[0] == "error.template_scope"


def test_the_winget_template_is_not_offered_in_the_scripts_tab():
    offered = [template["id"] for template in scripttemplates.catalogue()]
    assert "winget_updates" not in offered
    assert offered == ["uptime", "installed_apps", "folder_size", "windows_update"]


def test_the_winget_template_carries_the_shared_functions_once():
    script = scripttemplates.render("winget_updates", {"scope": "machine"})
    common = (scripttemplates.COMMON).read_text(encoding="utf-8")
    assert "@@WINGET-COMMON@@" not in script and "@@CONFIG@@" not in script
    assert script.count("function Find-Winget {") == 1
    assert script.count("function Invoke-Collector {") == 1
    assert common.strip() in script
    # The server finds the settings by this one line (winget.embedded_config).
    assert len(re.findall(r"^\s*\$ConfigBase64\s*=", script, re.MULTILINE)) == 1
    # Windows PowerShell reads a file without BOM in the ANSI code page: ASCII only.
    assert script.isascii()
    assert len(script.encode("utf-8")) <= healthscripts.MAX_SCRIPT_BYTES


@pytest.mark.parametrize(
    "body",
    [
        "# @@WINGET-COMMON@@\n# @@WINGET-COMMON@@\n",
        "Write-Output 1 # @@WINGET-COMMON@@\n",
        "# @@WINGET-COMMON@@ and more\n",
    ],
)
def test_a_damaged_include_line_is_refused(tmp_path, monkeypatch, body):
    template = f"$ConfigBase64 = '@@CONFIG@@'\n{body}exit 0\n"
    (tmp_path / "Get-Uptime.ps1").write_bytes(template.replace("\n", "\r\n").encode())
    monkeypatch.setattr(scripttemplates, "FOLDER", tmp_path)
    with pytest.raises(RuntimeError):
        scripttemplates.render("uptime")


def test_the_include_line_may_be_indented(tmp_path, monkeypatch):
    template = "$ConfigBase64 = '@@CONFIG@@'\r\n  # @@WINGET-COMMON@@\r\nexit 0\r\n"
    (tmp_path / "Get-Uptime.ps1").write_bytes(template.encode())
    monkeypatch.setattr(scripttemplates, "FOLDER", tmp_path)
    script = scripttemplates.render("uptime")
    assert "function Compare-WingetVersion {" in script
    assert "@@WINGET-COMMON@@" not in script and script.endswith("exit 0\n")


def test_issues_left_after_the_remediation_are_counted_once():
    summary = healthscripts.summarize(
        {"id": "x"},
        {
            "issueDetectedDeviceCount": 5,
            "issueRemediatedDeviceCount": 4,
            "remediationScriptErrorDeviceCount": 1,
        },
    )["summary"]
    assert (summary["issue"], summary["fixed"], summary["unresolved"]) == (5, 4, 0)
