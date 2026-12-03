"""Removal rules: protected list, Intune payloads and the whole flow on the fake tenant."""

import base64
import io
import json
import logging
import re
import time
import zipfile

import pytest
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from fastapi.testclient import TestClient

from iafd import appmodel, protected, publish, removal
from iafd.config import BASE_PERMISSION, FEATURE_PERMISSIONS, missing_permissions
from iafd.graph import Graph, GraphError
from iafd.store import HISTORY_LIMIT, RemovalStore

from .demo import BASE, build
from .fake_intune import FakeIntune

(INVENTORY_PERMISSION,) = FEATURE_PERMISSIONS["device_inventory"]

GROUP = "33333333-3333-3333-3333-333333333333"


@pytest.fixture
def client():
    with TestClient(build()) as test_client:
        test_client.headers["X-IAFD"] = "1"
        yield test_client


def wait(client, job):
    for _ in range(200):
        job = client.get(f"/api/jobs/{job['id']}").json()
        if job["state"] in ("done", "error"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


# --------------------------------------------------------------------------- protected list


@pytest.mark.parametrize(
    "name",
    [
        "Microsoft Intune Management Extension",
        "Company Portal",
        "Microsoft.CompanyPortal",
        "Microsoft Defender for Endpoint",
        "Microsoft Edge WebView2 Runtime",
        "Microsoft Visual C++ 2015-2022 Redistributable (x64) - 14.40.33810",
        "Microsoft .NET Runtime - 8.0.6 (x64)",
        "Microsoft 365 Apps for enterprise - fr-fr",
        "Intel(R) Graphics Driver",
        "Realtek Audio Driver",
        "Microsoft.WindowsStore",
        # Store packages that are parts of Windows: Start, taskbar, settings, printing
        "MicrosoftWindows.Client.CBS",
        "MicrosoftWindows.Client.Core",
        "Windows.PrintDialog",
        "windows.immersivecontrolpanel",
    ],
)
def test_essential_software_is_protected(name):
    assert protected.is_protected(name)


@pytest.mark.parametrize(
    "name",
    [
        "7-Zip 19.00 (x64 edition)",
        "Java 8 Update 201 (64-bit)",
        "WinRAR 5.91 (64-bit)",
        "Driver Booster 11",
        "Microsoft.BingWeather",
        "TeamViewer",
        "Zoom Workplace",
    ],
)
def test_ordinary_software_is_not_protected(name):
    assert not protected.is_protected(name)


def test_administrators_can_protect_more(tmp_path):
    (tmp_path / "protected.txt").write_text(
        "# our line-of-business tools\nContoso ERP\nre:^contoso .* agent$\nre:([broken\n", "utf-8"
    )
    extra = protected.load_extra(tmp_path)
    assert protected.blocked(
        ["contoso erp", "Contoso Backup Agent", "Contoso ERP Viewer"], extra
    ) == ["contoso erp", "Contoso Backup Agent"]
    assert protected.load_extra(tmp_path / "missing") == []


# The hardware-driver entry as it was first written (searched anywhere in the name): its
# anchored form must protect at least every name this one protected.
UNANCHORED_DRIVERS = re.compile(
    r"(intel|nvidia|amd|realtek|qualcomm|synaptics|mediatek|broadcom)\b.*"
    r"(driver|pilote|chipset|graphics|audio|bluetooth|wireless|wi-fi|management engine|serial io)",
    re.IGNORECASE,
)
VENDORS = ["Intel(R)", "NVIDIA", "amd", "Realtek", "Qualcomm", "Synaptics", "MediaTek", "Broadcom"]
PARTS = ["Driver", "pilote", "Chipset", "Graphics", "Audio", "Bluetooth", "Wireless", "Wi-Fi"]
PARTS += ["Management Engine", "Serial IO"]


def driver_names():
    """Names that put a vendor and a part in many places, some broken on purpose."""
    fillers = ["", " ", "HP ", "Dell ", " - ", "x", "Intelx ", "\n", "AMD Software "]
    for vendor in VENDORS:
        for part in PARTS:
            for before in fillers:
                for between in fillers:
                    yield f"{before}{vendor}{between}{part}"
                    yield f"{before}{vendor}{between}{part} 1.0"
                    yield f"{before}{part}{between}{vendor}"
                    yield f"{vendor}{before}{vendor.lower()}{between}{part}"


def test_the_anchored_driver_entry_protects_every_name_the_first_one_did():
    names = list(driver_names())
    once = [name for name in names if UNANCHORED_DRIVERS.search(name)]
    assert len(once) > 1000
    assert [name for name in once if not protected.is_protected(name)] == []


@pytest.mark.parametrize(
    "name",
    [
        "Intel(R) Management Engine Interface",
        "Intel(R) Serial IO Driver",
        "HP Realtek Audio Driver",
        "NVIDIA Graphics Driver 551.23",
        "AMD Chipset Software",
        "Qualcomm Atheros Wireless",
        "Pilote Bluetooth Intel",
        "Contoso Intel tools, Intel Wi-Fi Driver",
    ],
)
def test_drivers_named_in_many_ways_stay_protected(name):
    if UNANCHORED_DRIVERS.search(name):
        assert protected.is_protected(name)


def test_the_driver_entry_takes_linear_time_on_names_a_device_could_report():
    """The first form went back over the rest of the name at every vendor word."""
    worst = ("amd " * 75)[: protected.MAX_NAME]
    started = time.perf_counter()
    for _ in range(200):
        assert not protected.is_protected(worst)
    assert (time.perf_counter() - started) / 200 < 0.0005


def test_the_list_of_the_administrator_is_read_again_only_when_it_changes(tmp_path, monkeypatch):
    path = tmp_path / "protected.txt"
    path.write_text("Contoso ERP\n", "utf-8")
    reads = []
    original = type(path).read_text

    def counting(self, *args, **kwargs):
        reads.append(self)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(type(path), "read_text", counting)
    first = protected.load_extra(tmp_path)
    second = protected.load_extra(tmp_path)
    assert len(reads) == 1 and protected.blocked(["contoso erp"], second) == ["contoso erp"]
    second.clear()  # a caller changing its copy changes nothing for the next one
    assert protected.load_extra(tmp_path) == first

    path.write_text("Contoso ERP\nContoso Agent\n", "utf-8")
    third = protected.load_extra(tmp_path)
    assert len(reads) == 2 and protected.blocked(["Contoso Agent"], third) == ["Contoso Agent"]
    path.unlink()
    assert protected.load_extra(tmp_path) == []


def refusing_reads(monkeypatch, path, refusals):
    """Make the next ``refusals`` reads of ``path`` fail, as while an editor saves it."""
    original = type(path).read_text
    left = [refusals]

    def read_text(self, *args, **kwargs):
        if self == path and left[0] > 0:
            left[0] -= 1
            raise PermissionError("in use by another process")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(type(path), "read_text", read_text)


def test_a_list_that_cannot_be_read_keeps_the_last_one_and_is_read_again(tmp_path, monkeypatch):
    """A failed read must not shrink the protection to the built-in list for a while."""
    path = tmp_path / "protected.txt"
    path.write_text("Contoso ERP\n", "utf-8")
    assert protected.blocked(["Contoso ERP"], protected.load_extra(tmp_path)) == ["Contoso ERP"]

    path.write_text("Contoso ERP\nContoso Agent\n", "utf-8")
    refusing_reads(monkeypatch, path, 1)
    during = protected.load_extra(tmp_path)
    after = protected.load_extra(tmp_path)

    assert protected.blocked(["Contoso ERP"], during) == ["Contoso ERP"]
    assert protected.blocked(["Contoso ERP", "Contoso Agent"], after) == [
        "Contoso ERP",
        "Contoso Agent",
    ]


def test_a_first_read_that_fails_is_not_kept(tmp_path, monkeypatch):
    path = tmp_path / "protected.txt"
    path.write_text("Contoso ERP\n", "utf-8")
    refusing_reads(monkeypatch, path, 1)

    assert protected.load_extra(tmp_path) == []
    assert protected.blocked(["Contoso ERP"], protected.load_extra(tmp_path)) == ["Contoso ERP"]


def test_the_list_is_read_again_after_ten_seconds_even_unchanged(tmp_path, monkeypatch):
    """A same-size edit on a folder whose file times are coarse changes no stamp."""
    path = tmp_path / "protected.txt"
    path.write_text("Contoso ERP\n", "utf-8")
    clock = [1000.0]
    monkeypatch.setattr(protected.time, "monotonic", lambda: clock[0])
    protected.load_extra(tmp_path)
    reads = []
    original = type(path).read_text
    monkeypatch.setattr(
        type(path), "read_text", lambda self, *a, **k: reads.append(1) or original(self, *a, **k)
    )

    clock[0] += 9
    protected.load_extra(tmp_path)
    assert reads == []
    clock[0] += 2
    protected.load_extra(tmp_path)
    assert reads == [1]


# --------------------------------------------------------------------------- pure functions


def test_matching_installs_follows_the_version_rule():
    groups = [
        {
            "name": "Notepad++ (64-bit x64)",
            "versions": [{"version": "8.6", "devices": 2}, {"version": "7.9.5", "devices": 1}],
        },
        {"name": "Notepad++ Plugin", "versions": [{"version": "1.0", "devices": 9}]},
    ]
    below = removal.clean_config(
        {"names": ["notepad++ (64-bit x64)"], "versions": {"mode": "below", "value": "8.0"}}
    )
    assert removal.matching_installs(groups, below) == [
        {"name": "Notepad++ (64-bit x64)", "version": "7.9.5", "devices": 1}
    ]
    everything = removal.clean_config({"names": ["Notepad++ (64-bit x64)"]})
    assert sum(row["devices"] for row in removal.matching_installs(groups, everything)) == 3
    assert not removal.version_wanted({"mode": "below", "value": "8.0"}, "unknown")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("8.0.2010.9", (8, 0, 2010, 9)),
        ("  23.01", (23, 1, 0, 0)),
        ("1.2 beta", (1, 2, 0, 0)),
        ("1.2.3.4.5", (1, 2, 3, 4)),
        ("7", (7, 0, 0, 0)),
        ("1..2", (1, 0, 0, 0)),
        ("1.x", (1, 0, 0, 0)),
        ("beta", None),
        ("v1.0", None),
        ("", None),
        ("9" * 5000, None),
    ],
)
def test_version_key_reads_leading_numbers_only(text, expected):
    assert removal.version_key(text) == expected


def test_removal_application_only_knows_how_to_uninstall():
    body = removal.app_body({"names": ["Zoom Workplace"], "kind": "user"}, False)
    assert body["displayName"] == "Removal - Zoom Workplace"
    assert body["installCommandLine"] == "cmd.exe /c exit 0"
    assert body["uninstallCommandLine"].endswith(
        '-File "Remove-zoom-workplace.ps1" -Mode Uninstall'
    )
    assert body["setupFilePath"] == "Remove-zoom-workplace.ps1"
    assert body["installExperience"]["runAsAccount"] == "user"
    rule = body["rules"][0]
    assert rule["ruleType"] == "detection" and rule["runAs32Bit"] is False
    script = base64.b64decode(rule["scriptContent"])
    assert script.startswith(b"\xef\xbb\xbf")
    assert "[string]$Mode = 'Detect'" in script.decode("utf-8-sig")
    vlc = removal.app_body({"names": ["VLC"]}, True)
    assert vlc["installExperience"]["runAsAccount"] == "system"


def test_uninstall_replaces_what_a_target_had_and_can_be_withdrawn():
    devices = {"@odata.type": "#microsoft.graph.allDevicesAssignmentTarget"}
    group = {"@odata.type": "#microsoft.graph.groupAssignmentTarget", "groupId": GROUP}
    current = [
        {"id": "1", "intent": "required", "target": devices},
        {"id": "2", "intent": "available", "target": group},
    ]
    switched = appmodel.with_uninstall(current, [{"type": "group", "id": GROUP}])
    assert [(a["intent"], appmodel.target_key(a["target"])) for a in switched] == [
        ("required", "#microsoft.graph.alldevicesassignmenttarget"),
        ("uninstall", GROUP),
    ]
    assert switched[1]["settings"]["notifications"] == "hideAll"
    withdrawn = appmodel.with_uninstall(switched, [])
    assert [a["intent"] for a in withdrawn] == ["required"]


def test_status_rows_put_failures_first_and_count():
    result = removal.status_rows(
        [
            {"deviceName": "B", "installState": "notInstalled"},
            {"deviceName": "A", "installState": "installed"},
            {"deviceName": "C", "installState": "uninstallFailed", "errorCode": -2016345060},
            {"deviceName": "D", "installState": "somethingNew"},
        ]
    )
    assert [row["device"] for row in result["rows"]] == ["C", "A", "B", "D"]
    assert result["rows"][0]["error"] == "0x87D1041C"
    assert result["counts"] == {"failed": 1, "pending": 1, "removed": 1, "unknown": 1}


# --------------------------------------------------------------------------- the whole flow


def test_preview_counts_devices_and_flags_protected_software(client):
    preview = client.post(
        "/api/removals/preview", json={"config": {"names": ["google chrome"]}}
    ).json()
    assert preview["installs"] == 7 and preview["confirm"] == "google chrome"
    assert preview["protected"] == []
    flagged = client.post(
        "/api/removals/preview", json={"config": {"names": ["Microsoft Edge WebView2 Runtime"]}}
    ).json()
    assert flagged["protected"] == ["Microsoft Edge WebView2 Runtime"]


def test_the_preview_asks_to_type_no_name_when_one_is_protected(client):
    """The publication will be refused: the protected name is not offered as the answer."""
    preview = client.post(
        "/api/removals/preview",
        json={"config": {"names": ["Microsoft Edge WebView2 Runtime", "google chrome"]}},
    ).json()
    assert preview["protected"] == ["Microsoft Edge WebView2 Runtime"]
    assert preview["confirm"] == ""


@pytest.mark.parametrize("permanent", ["false", "true", 1, 0, [], {}])
def test_the_duration_of_a_rule_must_be_a_real_yes_or_no(client, permanent):
    """bool("false") is True: a text would make a permanent rule."""
    intune = client.app.state.intune
    before = len(intune.apps)
    name = "Java 8 Update 201 (64-bit)"
    answer = client.post(
        "/api/removals",
        json={"config": {"names": [name]}, "confirm": name, "permanent": permanent},
    )
    assert answer.status_code == 400
    assert answer.json()["error"]["code"] == "error.removal_bad_duration"
    assert len(intune.apps) == before


def test_guardrails_are_enforced_by_the_server(client):
    intune = client.app.state.intune
    before = len(intune.apps)
    protected_one = client.post(
        "/api/removals",
        json={"config": {"names": ["Microsoft Defender"]}, "confirm": "Microsoft Defender"},
    )
    assert protected_one.status_code == 400
    assert protected_one.json()["error"] == {
        "code": "error.removal_protected",
        "detail": "Microsoft Defender",
    }
    unconfirmed = client.post(
        "/api/removals",
        json={"config": {"names": ["Java 8 Update 201 (64-bit)"]}, "confirm": "java"},
    )
    assert unconfirmed.json()["error"]["code"] == "error.removal_confirm"
    bad_target = client.post(
        "/api/removals",
        json={
            "config": {"names": ["TeamViewer"]},
            "confirm": "TeamViewer",
            "targets": [{"type": "group", "id": "everyone"}],
        },
    )
    assert bad_target.json()["error"]["code"] == "error.bad_group_id"
    assert len(intune.apps) == before and client.get("/api/removals").json()["rules"] == []


def test_removal_from_creation_to_the_end(client):
    intune = client.app.state.intune
    name = "Java 8 Update 201 (64-bit)"
    job = wait(
        client,
        client.post(
            "/api/removals",
            json={
                "config": {"names": [name]},
                "confirm": name,
                "permanent": True,
                "targets": [{"type": "allDevices"}],
            },
        ).json(),
    )
    assert job["state"] == "done", job
    assert job["steps"] == [
        "step.package",
        "step.create",
        "step.upload",
        "step.commit",
        "step.assign",
    ]
    rule_id = job["result"]["removal"]["id"]

    # In Intune: one application, uninstall intent only, the script as content.
    app = intune.apps[rule_id]
    assert app["displayName"] == "Removal - " + name and app["committedContentVersion"] == "1"
    assert [a["intent"] for a in intune.assignments[rule_id]] == ["uninstall"]
    script = base64.b64decode(app["rules"][0]["scriptContent"]).decode("utf-8-sig")
    embedded = json.loads(base64.b64decode(re.search(r"ConfigBase64 = '([^']+)'", script).group(1)))
    assert embedded["names"] == [name]

    # Locally: the rule is in config/removals.json, with who created it.
    stored = json.loads((client.app.state.settings.config_dir / "removals.json").read_text("utf-8"))
    assert stored["rules"][rule_id]["created_by"] == "admin@example.test"
    assert stored["rules"][rule_id]["permanent"] is True

    # Before the devices check in: two devices pending.
    detail = client.get(f"/api/removals/{rule_id}").json()
    assert detail["results"]["counts"] == {"pending": 2} and detail["remaining"] == 2
    assert detail["portal_url"].endswith(rule_id)

    # After they check in: removed everywhere, nothing left in the inventory.
    intune.sync()
    client.get("/api/inventory/apps", params={"refresh": "true"})
    detail = client.get(f"/api/removals/{rule_id}").json()
    assert detail["results"]["counts"] == {"removed": 2} and detail["remaining"] == 0
    assert sorted(row["device"] for row in detail["results"]["rows"]) == [
        "PC-COMPTA-02",
        "PC-COMPTA-03",
    ]

    # Narrow the targets, then end the rule: its Intune application disappears.
    narrowed = client.put(
        f"/api/removals/{rule_id}/targets", json={"targets": [{"type": "group", "id": GROUP}]}
    ).json()
    assert narrowed["rule"]["targets"] == [{"type": "group", "id": GROUP, "name": ""}]
    assert intune.assignments[rule_id][0]["target"]["groupId"] == GROUP
    assert client.post(f"/api/removals/{rule_id}/finish").json() == {"ok": True}
    assert rule_id not in intune.apps and client.get("/api/removals").json()["rules"] == []
    assert client.get(f"/api/removals/{rule_id}").status_code == 404


def test_a_program_without_silent_uninstall_fails_until_a_command_is_given(client):
    intune = client.app.state.intune
    name = "WinRAR 5.91 (64-bit)"
    job = wait(
        client,
        client.post(
            "/api/removals",
            json={
                "config": {"names": [name]},
                "confirm": name,
                "targets": [{"type": "allDevices"}],
            },
        ).json(),
    )
    rule_id = job["result"]["removal"]["id"]
    intune.sync()
    detail = client.get(f"/api/removals/{rule_id}").json()
    assert detail["results"]["counts"] == {"failed": 2}
    assert detail["results"]["rows"][0]["error"].startswith("0x")

    updated = wait(
        client,
        client.put(
            f"/api/removals/{rule_id}",
            json={"config": {"names": [name], "command": "{UninstallString} /S"}, "confirm": name},
        ).json(),
    )
    assert updated["state"] == "done", updated
    assert intune.apps[rule_id]["committedContentVersion"] == "1"
    assert client.get(f"/api/removals/{rule_id}").json()["rule"]["config"]["command"] == (
        "{UninstallString} /S"
    )
    intune.sync()
    assert client.get(f"/api/removals/{rule_id}").json()["results"]["counts"] == {"removed": 2}


def test_results_degrade_gracefully_when_intune_refuses_the_report(client):
    name = "TeamViewer"
    job = wait(
        client,
        client.post("/api/removals", json={"config": {"names": [name]}, "confirm": name}).json(),
    )
    client.app.state.intune.fail_statuses = True
    detail = client.get(f"/api/removals/{job['result']['removal']['id']}").json()
    assert detail["results"]["available"] is False and "report" in detail["results"]["detail"]
    assert detail["remaining"] == 2


def test_an_intune_app_can_be_removed_from_a_group_and_the_removal_withdrawn(client):
    intune = client.app.state.intune
    name = intune.apps["app-2"]["displayName"]
    detail = client.post(
        "/api/apps/app-2/uninstall",
        json={"targets": [{"type": "group", "id": GROUP}], "confirm": name},
    ).json()
    intents = sorted(item["intent"] for item in detail["assignments"])
    assert intents == ["required", "uninstall"]
    assert len(intune.assignments["app-2"]) == 2
    withdrawn = client.post("/api/apps/app-2/uninstall", json={"targets": []}).json()
    assert [item["intent"] for item in withdrawn["assignments"]] == ["required"]


def test_removals_need_the_permission_of_the_inventory():
    with TestClient(build(permissions=[BASE_PERMISSION])) as locked:
        locked.headers["X-IAFD"] = "1"
        for refused in (locked.get("/api/removals"), locked.post("/api/removals", json={})):
            assert refused.status_code == 403
            assert refused.json()["error"]["code"] == "error.permission_missing"


# --------------------------------------------------------------------------- older versions


def exe_analysis():
    return {
        "kind": "exe",
        "file_name": "setup-2.0.exe",
        "version": "2.0",
        "product_name": "App",
        "publisher": "Pub",
        "architecture": "any",
        "install_command": '"setup-2.0.exe" /S',
        "uninstall_command": "",
        "msi": {},
    }


def replace_form(**replace):
    form = appmodel.propose_form(exe_analysis(), None)
    form.update(
        uninstall_command="u /S",
        detection={
            "type": "file",
            "path": "C:\\App",
            "name": "app.exe",
            "operator": "version_ge",
            "value": "2.0",
        },
    )
    form["replace"] = {"enabled": True, "names": ["Old App"], **replace}
    return form


def test_upgrade_only_where_an_older_version_is_present():
    body = appmodel.new_app_body(replace_form(), exe_analysis())
    assert body["installCommandLine"] == '"setup-2.0.exe" /S'  # the installer does the upgrade
    assert body["setupFilePath"] == "setup-2.0.exe"
    requirement = [rule for rule in body["rules"] if rule["ruleType"] == "requirement"]
    assert len(requirement) == 1 and requirement[0]["comparisonValue"] == "present"
    script = base64.b64decode(requirement[0]["scriptContent"]).decode("utf-8-sig")
    assert "[string]$Mode = 'Requirement'" in script
    embedded = json.loads(base64.b64decode(re.search(r"ConfigBase64 = '([^']+)'", script).group(1)))
    # Older than the version being published, unless another limit is given.
    assert embedded["versions"] == {"mode": "below", "value": "2.0"}
    custom = appmodel.new_app_body(replace_form(below="1.5"), exe_analysis())
    script = base64.b64decode(custom["rules"][-1]["scriptContent"]).decode("utf-8-sig")
    assert (
        json.loads(base64.b64decode(re.search(r"ConfigBase64 = '([^']+)'", script).group(1)))[
            "versions"
        ]["value"]
        == "1.5"
    )


def test_remove_first_wraps_the_install_command():
    body = appmodel.new_app_body(replace_form(mode="reinstall"), exe_analysis())
    assert body["setupFilePath"] == "Replace-old-app.ps1"
    assert body["installCommandLine"].endswith('-File "Replace-old-app.ps1"')
    wrapper = removal.render_replace_script(
        removal.clean_replace({"enabled": True, "names": ["Old App"], "mode": "reinstall"}, "2.0")[
            "config"
        ],
        '"setup-2.0.exe" /S',
    )
    payload = json.loads(base64.b64decode(re.search(r"ConfigBase64 = '([^']+)'", wrapper).group(1)))
    assert payload == {
        "remove_script": "Remove-old-app.ps1",
        "install_command": '"setup-2.0.exe" /S',
    }
    assert "setup-2.0.exe" not in wrapper  # typed text never becomes code


def test_replace_is_optional_and_validated():
    form = replace_form()
    form["replace"]["enabled"] = False
    assert all(
        r["ruleType"] == "detection" for r in appmodel.new_app_body(form, exe_analysis())["rules"]
    )
    with pytest.raises(removal.RemovalError, match="error.removal_no_name"):
        appmodel.new_app_body(replace_form(names=[]), exe_analysis())
    with pytest.raises(removal.RemovalError, match="error.replace_bad_mode"):
        appmodel.new_app_body(replace_form(mode="magic"), exe_analysis())
    with pytest.raises(removal.RemovalError, match="error.removal_bad_versions"):
        appmodel.new_app_body(replace_form(below="soon"), exe_analysis())


def test_a_new_version_renews_the_requirement_instead_of_stacking_it():
    first = appmodel.new_app_body(replace_form(), exe_analysis())
    existing = {**first, "id": "a", "displayVersion": "2.0"}
    analysis = {**exe_analysis(), "version": "3.0", "file_name": "setup-3.0.exe"}
    form = appmodel.propose_form(analysis, existing)
    form["replace"] = {"enabled": True, "names": ["Old App"]}
    renewed = appmodel.clone_app_body(existing, form, analysis)
    requirement = [rule for rule in renewed["rules"] if rule["ruleType"] == "requirement"]
    assert len(requirement) == 1
    script = base64.b64decode(requirement[0]["scriptContent"]).decode("utf-8-sig")
    assert (
        json.loads(base64.b64decode(re.search(r"ConfigBase64 = '([^']+)'", script).group(1)))[
            "versions"
        ]["value"]
        == "3.0"
    )
    # Without the option, the rule added by the tool is dropped rather than left stale.
    form["replace"] = {"enabled": False}
    assert all(
        r["ruleType"] == "detection"
        for r in appmodel.clone_app_body(existing, form, analysis)["rules"]
    )


def test_publishing_with_remove_first_ships_the_three_files(client, tmp_path):

    upload = client.post(
        "/api/analyze/upload", files={"file": ("setup-2.0.exe", b"MZ" + b"\x00" * 300)}, data={}
    )
    job = wait_ready(client, upload.json())
    form = job["result"]["form"]
    form.update(
        mode="new",
        publisher="Pub",
        uninstall_command="u /S",
        rollout="none",
        detection={
            "type": "file",
            "path": "C:\\App",
            "name": "app.exe",
            "operator": "version_ge",
            "value": "2.0",
        },
        replace={
            "enabled": True,
            "names": ["WinRAR 5.91 (64-bit)"],
            "mode": "reinstall",
            "below": "7.0",
            "command": "{UninstallString} /S",
        },
    )
    protected_first = {**form, "replace": {**form["replace"], "names": ["Microsoft Defender"]}}
    refused = client.post(f"/api/jobs/{job['id']}/publish", json=protected_first)
    assert refused.json()["error"]["code"] == "error.removal_protected"

    done = wait(client, client.post(f"/api/jobs/{job['id']}/publish", json=form).json())
    assert done["state"] == "done", done
    intune = client.app.state.intune
    app = intune.apps[done["result"]["outcome"]["app_id"]]
    assert app["setupFilePath"] == "Replace-winrar-5-91-64-bit.ps1"
    assert [rule["ruleType"] for rule in app["rules"]] == ["detection", "requirement"]

    # What was uploaded decrypts to the installer plus the two scripts.
    info = intune.encryption
    blob = intune.committed_blob
    decryptor = Cipher(
        algorithms.AES(base64.b64decode(info["encryptionKey"])),
        modes.CBC(base64.b64decode(info["initializationVector"])),
    ).decryptor()
    unpadder = padding.PKCS7(128).unpadder()
    plain = (
        unpadder.update(decryptor.update(blob[48:]) + decryptor.finalize()) + unpadder.finalize()
    )
    with zipfile.ZipFile(io.BytesIO(plain)) as archive:
        assert sorted(archive.namelist()) == [
            "Remove-winrar-5-91-64-bit.ps1",
            "Replace-winrar-5-91-64-bit.ps1",
            "setup-2.0.exe",
        ]
        remove = archive.read("Remove-winrar-5-91-64-bit.ps1").decode("utf-8-sig")
    assert "[string]$Mode = 'Uninstall'" in remove


def wait_ready(client, job):
    for _ in range(200):
        job = client.get(f"/api/jobs/{job['id']}").json()
        if job["state"] in ("ready", "error"):
            return job
        time.sleep(0.05)
    raise AssertionError("analysis did not finish")


def test_a_package_can_hold_several_files(tmp_path):
    from iafd import intunewin

    main, extra = tmp_path / "Replace-x.ps1", tmp_path / "setup.exe"
    main.write_text("wrapper", "utf-8")
    extra.write_bytes(b"MZ" + b"\x01" * 2000)
    package = intunewin.build_package(main, tmp_path / "pkg", [extra])
    assert package.setup_file == "Replace-x.ps1"
    out = intunewin.extract_intunewin(
        intunewin.write_intunewin(package, tmp_path / "x.intunewin"), tmp_path / "out"
    )
    assert sorted(p.name for p in out.iterdir()) == ["Replace-x.ps1", "setup.exe"]
    assert (out / "setup.exe").read_bytes() == extra.read_bytes()
    with pytest.raises(ValueError):
        intunewin.build_package(main, tmp_path / "pkg2", [tmp_path / "REPLACE-X.PS1"])
    assert zipfile.is_zipfile(tmp_path / "x.intunewin")


# --------------------------------------------------------------------------- devices one by one


def device_id(client, name):
    devices = client.get("/api/inventory/devices", params={"q": name}).json()["items"]
    return devices[0]["id"]


def test_devices_picked_one_by_one_go_into_a_group_of_the_rule(client):
    intune = client.app.state.intune
    assert client.get("/api/me").json()["features"]["device_groups"]["available"] is True
    name = "Google Chrome"
    job = wait(
        client,
        client.post("/api/removals", json={"config": {"names": [name]}, "confirm": name}).json(),
    )
    rule_id = job["result"]["removal"]["id"]

    candidates = client.get(f"/api/removals/{rule_id}/devices").json()["devices"]
    assert len(candidates) == 7 and not any(device["chosen"] for device in candidates)
    assert candidates[0]["version"] == "131.0.6778.86"
    by_name = {device["name"]: device["id"] for device in candidates}

    assert (
        client.post(f"/api/removals/{rule_id}/devices", json={"device_ids": []}).json()["error"][
            "code"
        ]
        == "error.removal_no_device"
    )
    # A device that does not have the software cannot be slipped in.
    outsider = device_id(client, "PC-ATELIER-04")
    assert (
        client.post(f"/api/removals/{rule_id}/devices", json={"device_ids": [outsider]}).json()[
            "error"
        ]["code"]
        == "error.removal_unknown_device"
    )
    assert intune.groups == {}

    picked = client.post(
        f"/api/removals/{rule_id}/devices",
        json={"device_ids": [by_name["PC-IT-01"], by_name["PC-IT-02"]]},
    ).json()
    assert picked["missing"] == []
    group_id = picked["rule"]["device_group"]["id"]
    assert intune.groups[group_id]["name"] == "IntuneAppFastDeploy removal - Google Chrome"
    assert len(intune.groups[group_id]["members"]) == 2
    assert [a["target"]["groupId"] for a in intune.assignments[rule_id]] == [group_id]

    # Only the two picked devices lose the software.
    intune.sync()
    chrome = ("Google Chrome", "131.0.6778.86", "Google LLC")
    still = sorted(
        intune.devices[d]["deviceName"] for d, s in intune.installed.items() if chrome in s
    )
    assert len(still) == 5 and "PC-IT-01" not in still and "PC-IT-02" not in still

    # Picking again adds to the same group and never duplicates a member.
    more = client.post(
        f"/api/removals/{rule_id}/devices", json={"device_ids": [by_name["PC-COMPTA-02"]]}
    ).json()
    assert more["rule"]["device_group"]["id"] == group_id and len(intune.groups) == 1
    assert len(intune.groups[group_id]["members"]) == 3
    assert (
        sum(d["chosen"] for d in client.get(f"/api/removals/{rule_id}/devices").json()["devices"])
        == 1
    )  # the two first ones no longer have the software

    # Ending the rule deletes the group it created.
    client.post(f"/api/removals/{rule_id}/finish")
    assert intune.groups == {} and rule_id not in intune.apps


def test_a_device_without_an_entra_object_is_reported_not_guessed(client):
    intune = client.app.state.intune
    name = "Zoom Workplace"
    job = wait(
        client,
        client.post("/api/removals", json={"config": {"names": [name]}, "confirm": name}).json(),
    )
    rule_id = job["result"]["removal"]["id"]
    candidates = {
        d["name"]: d["id"] for d in client.get(f"/api/removals/{rule_id}/devices").json()["devices"]
    }
    intune.unregistered.add(candidates["LAPTOP-RH-07"])
    picked = client.post(
        f"/api/removals/{rule_id}/devices",
        json={"device_ids": [candidates["LAPTOP-RH-07"], candidates["PC-IT-01"]]},
    ).json()
    assert picked["missing"] == ["LAPTOP-RH-07"]
    assert [d["name"] for d in picked["rule"]["device_group"]["devices"]] == ["PC-IT-01"]


def test_device_groups_need_their_own_permissions(client):
    from iafd.graph import Graph

    assert missing_permissions("device_groups", [BASE_PERMISSION]) == [
        INVENTORY_PERMISSION,
        "Group.ReadWrite.All",
        "Device.Read.All",
    ]
    with TestClient(build(permissions=[BASE_PERMISSION, INVENTORY_PERMISSION])) as without:
        without.headers["X-IAFD"] = "1"
        refused = without.get("/api/removals/x/devices")
        assert refused.status_code == 403
        assert refused.json()["error"]["detail"] == "Group.ReadWrite.All, Device.Read.All"
    # Text that is not an identifier never reaches a directory filter.
    graph = Graph(lambda: "t", "https://graph.test/beta")
    assert graph.entra_device_object_id("x' or deviceId ne '") is None
    graph.close()


def test_devices_can_be_picked_when_the_removal_is_created(client):
    intune = client.app.state.intune
    name = "Google Chrome"
    config = {"names": [name]}
    candidates = client.post("/api/removals/devices", json={"config": config}).json()["devices"]
    assert len(candidates) == 7 and not any(device["chosen"] for device in candidates)
    by_name = {device["name"]: device["id"] for device in candidates}

    body = {"config": config, "confirm": name, "device_ids": [by_name["PC-IT-01"]]}
    job = wait(client, client.post("/api/removals", json=body).json())
    assert job["state"] == "done", job
    assert job["result"]["missing"] == []
    rule_id = job["result"]["removal"]["id"]
    group_id = client.get(f"/api/removals/{rule_id}").json()["rule"]["device_group"]["id"]
    assert intune.groups[group_id]["name"] == "IntuneAppFastDeploy removal - Google Chrome"
    assert [a["target"]["groupId"] for a in intune.assignments[rule_id]] == [group_id]

    client.post(f"/api/removals/{rule_id}/finish")
    assert intune.groups == {}


def test_a_new_tenant_is_not_asked_for_the_devices_of_each_version(client):
    # Intune has no software list yet: it is built from the devices, which are then known.
    intune = client.app.state.intune
    intune.detected_list_empty = True
    # The first inventory request of this session.
    answer = client.post(
        "/api/removals/devices", json={"config": {"names": ["Java 8 Update 201 (64-bit)"]}}
    )
    assert answer.status_code == 200, answer.json()
    names = sorted(device["name"] for device in answer.json()["devices"])
    assert names == ["PC-COMPTA-02", "PC-COMPTA-03"]
    assert not [
        path for _, path in intune.calls if path.startswith("/deviceManagement/detectedApps/")
    ]


def test_a_device_without_the_software_cannot_be_picked_at_creation(client):
    intune = client.app.state.intune
    name = "Google Chrome"
    outsider = device_id(client, "PC-ATELIER-04")
    body = {"config": {"names": [name]}, "confirm": name, "device_ids": [outsider]}
    job = wait(client, client.post("/api/removals", json=body).json())
    assert job["state"] == "error"
    assert job["error"]["code"] == "error.removal_unknown_device"
    assert intune.groups == {}


def test_picking_devices_at_creation_needs_the_group_permissions():
    with TestClient(build(permissions=[BASE_PERMISSION, INVENTORY_PERMISSION])) as locked:
        locked.headers["X-IAFD"] = "1"
        body = {
            "config": {"names": ["Google Chrome"]},
            "confirm": "Google Chrome",
            "device_ids": ["d1"],
        }
        assert locked.post("/api/removals", json=body).status_code == 403


# --------------------------------------------------------------------------- history of ended rules


def create_rule(client, name="Java 8 Update 201 (64-bit)", device_ids=None, targets=None):
    body = {"config": {"names": [name]}, "confirm": name}
    if device_ids:
        body["device_ids"] = device_ids
    if targets:
        body["targets"] = targets
    job = wait(client, client.post("/api/removals", json=body).json())
    assert job["state"] == "done", job
    return job["result"]["removal"]["id"]


def test_ending_a_rule_by_hand_is_kept_in_the_history(client):
    name = "Java 8 Update 201 (64-bit)"
    rule_id = create_rule(client, name)
    assert client.post(f"/api/removals/{rule_id}/finish").json() == {"ok": True}
    listed = client.get("/api/removals").json()
    assert listed["rules"] == []
    entry = listed["ended"][0]
    assert entry["id"] == rule_id and entry["names"] == [name]
    assert entry["automatic"] is False and entry["ended_by"] == "admin@example.test"
    assert entry["ended_at"].endswith("Z") and entry["group_left"] == ""
    assert entry["app_already_gone"] is False


def test_a_group_that_cannot_be_deleted_does_not_keep_the_rule(client):
    intune = client.app.state.intune
    candidates = client.post(
        "/api/removals/devices", json={"config": {"names": ["Google Chrome"]}}
    ).json()["devices"]
    rule_id = create_rule(client, "Google Chrome", [candidates[0]["id"]])
    rule = client.get(f"/api/removals/{rule_id}").json()["rule"]
    intune.refuse_group_delete = True
    assert client.post(f"/api/removals/{rule_id}/finish").json() == {"ok": True}
    assert rule_id not in intune.apps
    ended = client.get("/api/removals").json()["ended"]
    assert ended[0]["group_left"] == rule["device_group"]["name"]
    assert client.get(f"/api/removals/{rule_id}").status_code == 404


def test_an_application_that_cannot_be_deleted_keeps_the_rule(client):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    intune.refuse_app_delete = True
    assert client.post(f"/api/removals/{rule_id}/finish").status_code >= 400
    listed = client.get("/api/removals").json()
    assert [rule["id"] for rule in listed["rules"]] == [rule_id] and listed["ended"] == []


def test_a_refused_deletion_puts_the_assignments_back(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, targets=[{"type": "allDevices"}, {"type": "group", "id": GROUP}])
    before = list(intune.assignments[rule_id])
    assert len(before) == 2
    intune.refuse_app_delete = True
    assert client.post(f"/api/removals/{rule_id}/finish").status_code >= 400
    # Unassigned before the refused deletion, then assigned again as the rule says.
    assert intune.assignments[rule_id] == before and intune.apps[rule_id]["isAssigned"] is True


class RefusingGraph:
    """Unassigning works; deleting the application is refused, and so is assigning it again."""

    def __init__(self) -> None:
        self.assigned: list[list[dict]] = []

    def assignments(self, app_id: str) -> list[dict]:
        return []

    def assign(self, app_id: str, assignments: list[dict]) -> None:
        self.assigned.append(assignments)
        if assignments:
            raise GraphError(503, "ServiceUnavailable", "try later")

    def delete_app(self, app_id: str) -> None:
        raise GraphError(403, "Forbidden", "scope tags")


def test_assignments_that_cannot_be_put_back_are_logged(tmp_path, caplog):
    store = RemovalStore(tmp_path)
    rule = store.save({**stored_rule("r1"), "targets": [{"type": "allDevices"}]})
    graph = RefusingGraph()
    with pytest.raises(GraphError) as caught:
        publish.finish_removal(graph, store, rule, "x", False)
    assert caught.value.status == 403  # the error that matters, not the second one
    assert graph.assigned == [[], appmodel.uninstall_assignments(rule["targets"])]
    [warning] = [
        record
        for record in caplog.records
        if record.name == "iafd.removals" and record.levelno == logging.WARNING
    ]
    assert "r1" in warning.getMessage() and "HTTP 503" in warning.getMessage()
    assert store.get("r1") == rule and store.ended() == []


def test_an_application_deleted_in_the_portal_ends_the_rule_and_says_so(client):
    intune = client.app.state.intune
    rule_id = create_rule(client)
    del intune.apps[rule_id]
    assert client.post(f"/api/removals/{rule_id}/finish").json() == {"ok": True}
    assert client.get("/api/removals").json()["ended"][0]["app_already_gone"] is True


def stored_rule(rule_id):
    return {"id": rule_id, "label": rule_id, "app_id": rule_id, "config": {"names": ["x"]}}


def test_ending_a_rule_already_ended_writes_nothing_more(tmp_path):
    store = RemovalStore(tmp_path)
    rule = store.save(stored_rule("r1"))
    graph = Graph(
        lambda: "test-token", BASE, transport=FakeIntune().transport(), sleep=lambda _: None
    )
    assert publish.finish_removal(graph, store, rule, "x", True)["id"] == "r1"
    assert publish.finish_removal(graph, store, rule, "x", True) is None
    assert len(store.ended()) == 1
    graph.close()


def test_the_history_is_newest_first_and_capped(tmp_path):
    store = RemovalStore(tmp_path)
    for number in range(HISTORY_LIMIT + 5):
        rule_id = f"r{number}"
        store.save(stored_rule(rule_id))
        assert store.end(rule_id, {"id": rule_id})
    ended = store.ended()
    assert len(ended) == HISTORY_LIMIT == 200
    assert ended[0]["id"] == f"r{HISTORY_LIMIT + 4}"


def test_a_removals_file_without_history_still_reads(tmp_path):
    (tmp_path / "removals.json").write_text('{"rules": {}}', encoding="utf-8")
    assert RemovalStore(tmp_path).ended() == []
    assert RemovalStore(tmp_path / "missing").ended() == []


@pytest.mark.parametrize(
    ("states", "with_software", "expected"),
    [
        (["notInstalled", "notInstalled"], set(), True),
        (["notInstalled", "notApplicable"], set(), True),
        ([], set(), False),
        (["notInstalled", "installed"], set(), False),  # pending
        (["notInstalled", "uninstallFailed"], set(), False),
        (["notInstalled", "somethingNew"], set(), False),  # unknown
        (["notInstalled"], {"dev-0"}, False),  # a listed device still has it
        (["notInstalled"], {"elsewhere"}, True),  # software outside the targets
    ],
)
def test_a_rule_is_finished_only_when_its_listed_devices_are(states, with_software, expected):
    statuses = [{"deviceId": f"dev-{n}", "installState": s} for n, s in enumerate(states)]
    assert removal.finished_on_devices(statuses, with_software) is expected


def test_a_status_without_device_id_is_not_finished():
    assert removal.finished_on_devices([{"installState": "notInstalled"}], set()) is False
    assert (
        removal.finished_on_devices([{"deviceId": "", "installState": "notInstalled"}], set())
        is False
    )


def test_device_ids_are_compared_whatever_their_case():
    # Two Graph resources may not write the same identifier in the same case.
    status = {"deviceId": "ABCD-0001", "installState": "notInstalled"}
    assert removal.finished_on_devices([status], {"abcd-0001"}) is False
    assert (
        removal.finished_on_devices([{**status, "deviceId": "abcd-0001"}], {"ABCD-0001"}) is False
    )


def _created(seconds_ago: float, now: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - seconds_ago))


@pytest.mark.parametrize(
    ("rule", "hours", "expected"),
    [
        ({"permanent": False}, 25, True),
        ({"permanent": False}, 23, False),
        ({"permanent": True}, 25, False),
        ({"permanent": False, "mechanism": "remediation"}, 25, False),
    ],
)
def test_only_one_off_rules_a_day_old_can_end_by_themselves(rule, hours, expected):
    now = time.time()
    rule = {**rule, "created_at": _created(hours * 3600, now)}
    assert removal.auto_end_eligible(rule, now) is expected


@pytest.mark.parametrize("created_at", [None, "", "yesterday", "2026-13-40T99:00:00Z"])
def test_a_rule_with_a_bad_creation_date_is_not_eligible(created_at):
    rule = {"permanent": False, "created_at": created_at}
    assert removal.auto_end_eligible(rule, time.time()) is False


def test_a_rule_without_a_permanent_flag_is_not_eligible():
    now = time.time()
    assert removal.auto_end_eligible({"created_at": _created(25 * 3600, now)}, now) is False


@pytest.mark.parametrize(
    ("created_hours", "changed_hours", "expected"),
    [
        (72, 23, False),  # changed less than a day ago
        (72, 25, True),
        (23, 72, False),  # the later of the two counts
        (72, None, True),
    ],
)
def test_the_day_counts_from_the_last_change(created_hours, changed_hours, expected):
    now = time.time()
    rule = {"permanent": False, "created_at": _created(created_hours * 3600, now)}
    if changed_hours is not None:
        rule["changed_at"] = _created(changed_hours * 3600, now)
    assert removal.auto_end_eligible(rule, now) is expected


@pytest.mark.parametrize("changed_at", [None, "", "yesterday", "2026-13-40T99:00:00Z", 5])
def test_a_bad_change_date_is_ignored(changed_at):
    now = time.time()
    rule = {"permanent": False, "created_at": _created(25 * 3600, now), "changed_at": changed_at}
    assert removal.auto_end_eligible(rule, now) is True


def test_a_good_change_date_does_not_make_up_for_a_bad_creation_date():
    now = time.time()
    rule = {"permanent": False, "created_at": "yesterday", "changed_at": _created(72 * 3600, now)}
    assert removal.auto_end_eligible(rule, now) is False


@pytest.mark.parametrize("change", ["targets", "settings", "devices"])
def test_changing_a_rule_records_when(client, change):
    name = "Google Chrome"
    rule_id = create_rule(client, name)
    assert "changed_at" not in client.get(f"/api/removals/{rule_id}").json()["rule"]
    if change == "targets":
        body = {"targets": [{"type": "allDevices"}]}
        assert client.put(f"/api/removals/{rule_id}/targets", json=body).status_code == 200
    elif change == "settings":
        body = {"config": {"names": [name], "timeout_seconds": 900}, "confirm": name}
        assert wait(client, client.put(f"/api/removals/{rule_id}", json=body).json())["state"] == (
            "done"
        )
    else:
        device = client.get(f"/api/removals/{rule_id}/devices").json()["devices"][0]["id"]
        body = {"device_ids": [device]}
        assert client.post(f"/api/removals/{rule_id}/devices", json=body).status_code == 200
    rule = client.get(f"/api/removals/{rule_id}").json()["rule"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", rule["changed_at"])
    assert rule["changed_at"] >= rule["created_at"]


def test_devices_added_to_the_group_count_as_a_change_even_if_the_assignment_fails(
    client, monkeypatch
):
    rule_id = create_rule(client, "Google Chrome")
    device = client.get(f"/api/removals/{rule_id}/devices").json()["devices"][0]["id"]

    def refused(*_args):
        raise GraphError(503, "ServiceUnavailable", "try later")

    monkeypatch.setattr(publish, "retarget_removal", refused)
    body = {"device_ids": [device]}
    assert client.post(f"/api/removals/{rule_id}/devices", json=body).status_code >= 400
    rule = client.get(f"/api/removals/{rule_id}").json()["rule"]
    assert [item["id"] for item in rule["device_group"]["devices"]] == [device]
    assert rule["changed_at"] >= rule["created_at"]


def test_a_rule_changed_meanwhile_is_answered_as_a_conflict(client, monkeypatch):
    rule_id = create_rule(client, "Google Chrome")

    def changed(*_args, **_kwargs):
        raise removal.RemovalError(publish.RULE_CHANGED)

    monkeypatch.setattr(publish, "retarget_removal", changed)
    body = {"targets": [{"type": "allDevices"}]}
    answer = client.put(f"/api/removals/{rule_id}/targets", json=body)
    assert answer.status_code == 409
    assert answer.json()["error"]["code"] == "error.removal_rule_changed"


def test_a_rule_whose_software_became_protected_is_not_aimed_anywhere_new(client):
    """Protected after the rule was made: its targets and devices can no longer change."""
    intune = client.app.state.intune
    name = "Google Chrome"
    rule_id = create_rule(client, name)
    device = client.get(f"/api/removals/{rule_id}/devices").json()["devices"][0]["id"]
    before = list(intune.assignments[rule_id])
    (client.app.state.settings.config_dir / "protected.txt").write_text(name + "\n", "utf-8")

    retargeted = client.put(
        f"/api/removals/{rule_id}/targets", json={"targets": [{"type": "allDevices"}]}
    )
    picked = client.post(f"/api/removals/{rule_id}/devices", json={"device_ids": [device]})

    for refused in (retargeted, picked):
        assert refused.status_code == 400
        assert refused.json()["error"] == {"code": "error.removal_protected", "detail": name}
    assert intune.assignments[rule_id] == before and intune.groups == {}
    assert "changed_at" not in client.get(f"/api/removals/{rule_id}").json()["rule"]
    # Ending it stays possible.
    assert client.post(f"/api/removals/{rule_id}/finish").json() == {"ok": True}


@pytest.mark.parametrize("had_group", [False, True])
def test_a_rule_ended_while_devices_are_added_is_not_brought_back(client, monkeypatch, had_group):
    """Ended from another page (or by the daily check) meanwhile: its copy is not saved."""
    from iafd import devicegroups
    from iafd.store import RemovalStore

    intune = client.app.state.intune
    rule_id = create_rule(client, "Google Chrome")
    devices = client.get(f"/api/removals/{rule_id}/devices").json()["devices"]
    if had_group:
        body = {"device_ids": [devices[0]["id"]]}
        assert client.post(f"/api/removals/{rule_id}/devices", json=body).status_code == 200
    groups_before = set(intune.groups)
    other_page = RemovalStore(client.app.state.settings.config_dir)
    add_devices = devicegroups.add_devices

    def ended_meanwhile(*args, **kwargs):
        added = add_devices(*args, **kwargs)
        other_page.end(rule_id, {"id": rule_id, "label": "Google Chrome"})
        return added

    monkeypatch.setattr(devicegroups, "add_devices", ended_meanwhile)
    body = {"device_ids": [devices[1]["id"]]}

    refused = client.post(f"/api/removals/{rule_id}/devices", json=body)

    assert refused.json()["error"]["code"] == "error.removal_not_found"
    assert client.get("/api/removals").json()["rules"] == []
    # A group made for it a moment ago goes; one it already had is left to its ending.
    assert set(intune.groups) == groups_before


def test_ending_a_rule_that_has_a_device_group_needs_the_group_permissions(client):
    """Its group is deleted with it: only by someone allowed to (as for update rules)."""
    intune = client.app.state.intune
    rule_id = create_rule(client, "Google Chrome")
    device = client.get(f"/api/removals/{rule_id}/devices").json()["devices"][0]["id"]
    body = {"device_ids": [device]}
    assert client.post(f"/api/removals/{rule_id}/devices", json=body).status_code == 200
    plain = create_rule(client, "Zoom Workplace")
    session = client.app.state.demo_auth.session(None)
    session.permissions = frozenset([BASE_PERMISSION, INVENTORY_PERMISSION])

    refused = client.post(f"/api/removals/{rule_id}/finish")

    assert refused.status_code == 403
    assert refused.json()["error"] == {
        "code": "error.permission_missing",
        "detail": "Group.ReadWrite.All, Device.Read.All",
    }
    assert rule_id in intune.apps and len(intune.groups) == 1
    assert {rule["id"] for rule in client.get("/api/removals").json()["rules"]} == {rule_id, plain}
    # A rule without a device group ends as before.
    assert client.post(f"/api/removals/{plain}/finish").json() == {"ok": True}


def test_the_typed_confirmation_counts_every_name_of_the_rule(client):
    """Typing the first name alone would also confirm the names after it, unseen."""
    intune = client.app.state.intune
    names = ["Java 8 Update 201 (64-bit)", "Java 8 Update 201", "Java 8"]
    config = {"names": names}
    preview = client.post("/api/removals/preview", json={"config": config}).json()
    assert preview["confirm"] == "Java 8 Update 201 (64-bit) +2"
    single = client.post("/api/removals/preview", json={"config": {"names": names[:1]}}).json()
    assert single["confirm"] == names[0]  # one name: typed as it always was
    before = len(intune.apps)

    for typed in (names[0], "Java 8 Update 201 (64-bit) +1", "Java 8 Update 201 (64-bit) +3"):
        refused = client.post("/api/removals", json={"config": config, "confirm": typed})
        assert refused.json()["error"]["code"] == "error.removal_confirm", typed
    assert len(intune.apps) == before

    body = {"config": config, "confirm": "java 8 update 201 (64-bit) +2"}
    job = wait(client, client.post("/api/removals", json=body).json())
    assert job["state"] == "done", job
    rule_id = job["result"]["removal"]["id"]

    # Changing a rule asks the same.
    changed = {"config": {"names": names[:2]}, "confirm": names[0]}
    refused = client.put(f"/api/removals/{rule_id}", json=changed)
    assert refused.json()["error"]["code"] == "error.removal_confirm"
    changed["confirm"] = names[0] + " +1"
    assert wait(client, client.put(f"/api/removals/{rule_id}", json=changed).json())["state"] == (
        "done"
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "Accounting laptops"),
        ("description", "Laptops of the accounting team"),
        ("groupTypes", ["DynamicMembership"]),
    ],
)
def test_a_device_group_changed_into_another_group_is_left_when_the_rule_ends(
    client, caplog, field, value
):
    """Renamed or reused in Entra ID since: it is no longer the tool's to delete."""
    caplog.set_level(logging.WARNING, logger="iafd.removals")
    intune = client.app.state.intune
    rule_id = create_rule(client, "Google Chrome")
    device = client.get(f"/api/removals/{rule_id}/devices").json()["devices"][0]["id"]
    picked = client.post(f"/api/removals/{rule_id}/devices", json={"device_ids": [device]})
    group = picked.json()["rule"]["device_group"]
    intune.groups[group["id"]][field] = value

    assert client.post(f"/api/removals/{rule_id}/finish").json() == {"ok": True}

    assert rule_id not in intune.apps and group["id"] in intune.groups
    entry = client.get("/api/removals").json()["ended"][0]
    assert entry["id"] == rule_id and entry["group_left"] == group["name"]
    assert f"group {group['id']} of the ended removal rule {rule_id} is no longer" in caplog.text


def test_a_device_group_already_deleted_in_entra_is_not_reported_left(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, "Google Chrome")
    device = client.get(f"/api/removals/{rule_id}/devices").json()["devices"][0]["id"]
    client.post(f"/api/removals/{rule_id}/devices", json={"device_ids": [device]})
    intune.groups.clear()

    assert client.post(f"/api/removals/{rule_id}/finish").json() == {"ok": True}

    assert client.get("/api/removals").json()["ended"][0]["group_left"] == ""


def test_ending_an_on_demand_rule_asks_no_group_permission(client):
    """Left by an older version: ending it deletes nothing in Intune or Entra ID."""
    from iafd.store import RemovalStore

    rule_id = "aaaaaaaa-0000-0000-0000-000000000001"
    group = {"id": "44444444-4444-4444-4444-000000000099", "name": "Old group", "devices": []}
    RemovalStore(client.app.state.settings.config_dir).save(
        {
            "id": rule_id,
            "app_id": rule_id,
            "label": "Java 8",
            "mechanism": "remediation",
            "config": {"names": ["Java 8"]},
            "targets": [],
            "device_group": group,
        }
    )
    session = client.app.state.demo_auth.session(None)
    session.permissions = frozenset([BASE_PERMISSION, INVENTORY_PERMISSION])

    assert client.post(f"/api/removals/{rule_id}/finish").json() == {"ok": True}

    assert client.get("/api/removals").json()["ended"][0]["id"] == rule_id


# --------------------------------------------------------------------------- seen on a real tenant

LEFT_OUT = "44444444-4444-4444-4444-444444444444"


def left_out(intune, app_id, group_id=LEFT_OUT):
    """An exclusion added in the portal: the group is left out of the rule."""
    intune.assignments[app_id].append(
        {
            "id": "portal",
            "@odata.type": "#microsoft.graph.mobileAppAssignment",
            "intent": "uninstall",
            "target": {"@odata.type": appmodel.EXCLUSION_TARGET, "groupId": group_id},
            "settings": None,
        }
    )


def excluded_groups(intune, app_id):
    return [
        item["target"]["groupId"]
        for item in intune.assignments[app_id]
        if item["target"]["@odata.type"] == appmodel.EXCLUSION_TARGET
    ]


def test_new_targets_keep_the_groups_left_out_in_the_portal(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, targets=[{"type": "allDevices"}])
    left_out(intune, rule_id)
    answer = client.put(
        f"/api/removals/{rule_id}/targets", json={"targets": [{"type": "group", "id": GROUP}]}
    )
    assert answer.status_code == 200
    assert excluded_groups(intune, rule_id) == [LEFT_OUT]
    targeted = [item for item in intune.assignments[rule_id] if item["intent"] == "uninstall"]
    assert {item["target"].get("groupId") for item in targeted} == {GROUP, LEFT_OUT}


def test_a_group_now_targeted_is_no_longer_left_out(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, targets=[{"type": "allDevices"}])
    left_out(intune, rule_id, GROUP)
    client.put(
        f"/api/removals/{rule_id}/targets", json={"targets": [{"type": "group", "id": GROUP}]}
    )
    assert excluded_groups(intune, rule_id) == []
    [assignment] = intune.assignments[rule_id]
    assert assignment["target"]["groupId"] == GROUP


def test_a_refused_deletion_puts_the_groups_left_out_back_too(client):
    intune = client.app.state.intune
    rule_id = create_rule(client, targets=[{"type": "allDevices"}])
    left_out(intune, rule_id)
    intune.refuse_app_delete = True
    assert client.post(f"/api/removals/{rule_id}/finish").status_code != 200
    assert excluded_groups(intune, rule_id) == [LEFT_OUT]
    assert [rule["id"] for rule in client.get("/api/removals").json()["rules"]] == [rule_id]


def test_a_rule_outside_the_administrators_scope_tags_is_not_ended(client):
    """Intune answers 404 for an application whose scope tags the role does not cover:
    that is not a deleted application, and the rule keeps its application and group."""
    intune = client.app.state.intune
    rule_id = create_rule(client, targets=[{"type": "allDevices"}])
    intune.out_of_scope.add(rule_id)
    assert client.post(f"/api/removals/{rule_id}/finish").status_code != 200
    assert rule_id in intune.apps
    body = client.get("/api/removals").json()
    assert [rule["id"] for rule in body["rules"]] == [rule_id] and body["ended"] == []


def test_only_the_wording_of_a_missing_application_means_gone():
    from iafd.graph import app_not_found

    def answer(text, status=404):
        return GraphError(status, "ResourceNotFound", json.dumps({"Message": text}))

    assert app_not_found(answer("App with id 'x' not found. - Operation ID: 0"))
    assert not app_not_found(
        answer("Resource does not contain a tag allowed by the current role. - Operation ID")
    )
    assert not app_not_found(answer("something else"))
    assert not app_not_found(answer("App with id 'x' not found.", status=400))
    assert not app_not_found(ValueError("not found"))
