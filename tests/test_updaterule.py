import base64
import calendar
import json
import re
import time

import pytest

from iafd import updaterule
from iafd.removal import STAMP

CONFIG = {"package_id": "Git.Git", "scope": "user", "target": "2.47.1"}
DAY = 24 * 3600
DEVICES = [{"id": "d1", "name": "PC-1"}, {"id": "d2", "name": "PC-2"}]


def stamp(seconds: float) -> str:
    return time.strftime(STAMP, time.gmtime(seconds))


def embedded(script: str) -> dict:
    match = re.search(r"\$ConfigBase64 = '([A-Za-z0-9+/=]+)'", script)
    return json.loads(base64.b64decode(match.group(1)).decode("utf-8"))


def status(device_id, state, **more):
    return {"deviceId": device_id, "deviceName": device_id.upper(), "installState": state, **more}


@pytest.mark.parametrize("bad", ["a b", "msstore:9N", "..x", "", None, 5])
def test_clean_config_refuses_bad_id(bad):
    with pytest.raises(updaterule.UpdateError) as caught:
        updaterule.clean_config({**CONFIG, "package_id": bad})
    assert str(caught.value) == "error.updates_bad_id"
    assert caught.value.detail == ""


def test_clean_config_refuses_bad_scope_and_target():
    with pytest.raises(updaterule.UpdateError, match="error.updates_bad_scope"):
        updaterule.clean_config({**CONFIG, "scope": "all"})
    for target in ("", "latest", "1.0\n", "é1", "1" * 65, None):
        with pytest.raises(updaterule.UpdateError, match="error.updates_bad_target"):
            updaterule.clean_config({**CONFIG, "target": target})


def test_clean_config_slug_and_timeout_clamp():
    assert updaterule.clean_config(CONFIG)["slug"] == "git-git"
    assert updaterule.clean_config(CONFIG)["timeout_seconds"] == 1800
    assert updaterule.clean_config({**CONFIG, "timeout_seconds": 5})["timeout_seconds"] == 60
    assert updaterule.clean_config({**CONFIG, "timeout_seconds": 99999})["timeout_seconds"] == 3600
    assert updaterule.clean_config({**CONFIG, "timeout_seconds": "x"})["timeout_seconds"] == 1800
    assert updaterule.clean_config({**CONFIG, "timeout_seconds": -3})["timeout_seconds"] == 1800


def test_render_embeds_config_and_common():
    script = updaterule.render_script(CONFIG, "Install")
    assert "@@" not in script
    assert "[string]$Mode = 'Install'" in script
    assert "Compare-WingetVersion" in script
    assert embedded(script) == updaterule.clean_config(CONFIG)
    assert updaterule.script_file_name(CONFIG) == "Update-git-git.ps1"


def test_render_refuses_unknown_mode():
    with pytest.raises(updaterule.UpdateError, match="error.updates_bad_mode"):
        updaterule.render_script(CONFIG, "Library")


def test_app_body_fields():
    body = updaterule.app_body(CONFIG, "Git")
    assert body["displayName"] == "Update - Git.Git (user)"
    assert body["publisher"] == "IntuneAppFastDeploy"
    assert body["displayVersion"] == "2.47.1"
    assert body["installExperience"]["runAsAccount"] == "user"
    assert [code["returnCode"] for code in body["returnCodes"]] == [0, 3010, 1641, 1618]
    assert body["returnCodes"][3]["type"] == "retry"
    assert body["uninstallCommandLine"] == "cmd.exe /c exit 0"
    assert body["installCommandLine"].endswith('-File "Update-git-git.ps1" -Mode Install')
    assert body["setupFilePath"] == "Update-git-git.ps1"
    assert body["fileName"] == "Update-git-git.intunewin"
    machine = updaterule.app_body({**CONFIG, "scope": "machine"}, "")
    assert machine["installExperience"]["runAsAccount"] == "system"


def test_rules_detection_and_requirement():
    rules = {rule["ruleType"]: rule for rule in updaterule.app_body(CONFIG, "")["rules"]}
    assert set(rules) == {"detection", "requirement"}
    assert rules["requirement"]["comparisonValue"] == "present"
    assert rules["requirement"]["runAsAccount"] == "user"
    for mode, rule in (("Detect", rules["detection"]), ("Requirement", rules["requirement"])):
        script = base64.b64decode(rule["scriptContent"]).decode("utf-8-sig")
        assert f"[string]$Mode = '{mode}'" in script
    machine = updaterule.requirement_rule({**CONFIG, "scope": "machine"})
    assert machine["runAsAccount"] == "system"


def test_content_patch_is_description_and_rules_only():
    assert set(updaterule.content_patch(CONFIG, "Git")) == {"description", "rules"}


def test_description_starts_with_marker_and_cleans_name():
    text = updaterule.description(CONFIG, "Gi‮t\nName\x00")
    assert text.startswith(updaterule.MARKER)
    assert "Brings Git.Git to 2.47.1 or later (user scope)." in text
    assert text.endswith("Name reported by the devices: GitName")
    assert "‮" not in text and "\n" not in text
    assert "Name reported" not in updaterule.description(CONFIG, "‮")
    assert len(updaterule.description(CONFIG, "x" * 5000)) <= 1000


def test_description_says_what_the_automatic_end_depends_on():
    # The 30 days are counted by the tool, not by Intune: an administrator must sign in,
    # and the config folder that holds the rule must still be there. Said right after the
    # marker, so that a long reported name never cuts it.
    text = updaterule.description(CONFIG, "x" * 5000)
    rest = text.removeprefix(updaterule.MARKER)
    assert rest.startswith(" The tool ends it when an administrator signs in,")
    assert "config folder still holds the rule." in rest.split("Brings")[0]


def test_names():
    assert updaterule.nickname(CONFIG, "12345678-aaaa") == "iafd-update-git-git-12345678"
    assert updaterule.group_name(CONFIG) == "IntuneAppFastDeploy update - Git.Git (user)"


def test_assignments_required_hidden():
    [assignment] = updaterule.assignments({"id": "g-1"})
    assert assignment["intent"] == "required"
    assert assignment["target"]["groupId"] == "g-1"
    assert assignment["settings"]["notifications"] == "hideAll"


def test_done_needs_every_rule_device():
    assert not updaterule.done([status("d1", "installed")], DEVICES)
    both = [status("d1", "installed"), status("d2", "notApplicable")]
    assert updaterule.done(both, DEVICES)
    assert not updaterule.done([status("d1", "installed"), status("d2", "failed")], DEVICES)
    # A device outside the rule does not count, and an empty rule is never done.
    assert updaterule.done([*both, status("d9", "failed")], DEVICES)
    assert not updaterule.done(both, [])


def test_pending_count():
    # d1 pending, d2 not listed (waiting), d9 outside the rule
    statuses = [status("d1", "pendingInstall"), status("d9", "notInstalled")]
    assert updaterule.pending_count(statuses, DEVICES) == 2
    assert updaterule.pending_count([status("d1", "failed"), status("d2", "weird")], DEVICES) == 2
    both = [status("d1", "installed"), status("d2", "notApplicable")]
    assert updaterule.pending_count(both, DEVICES) == 0
    result = updaterule.status_rows(statuses, DEVICES)
    assert updaterule.pending_count(statuses, DEVICES) == len(result["waiting_for"])


def test_error_code_must_be_an_integer():
    for code in ("0x80070005", True, 1.5, None, 0):
        rows = updaterule.status_rows([status("d1", "failed", errorCode=code)], DEVICES)["rows"]
        assert [row["error"] for row in rows if row["device"] == "D1"] == [""]


def test_timeout_rejects_booleans():
    assert updaterule.clean_config({**CONFIG, "timeout_seconds": True})["timeout_seconds"] == 1800


def test_expired_counts_from_extension():
    now = calendar.timegm(time.gmtime(1_800_000_000))
    created = stamp(now - 31 * DAY)
    assert updaterule.expired({"created_at": created}, now)
    assert not updaterule.expired({"created_at": stamp(now - 29 * DAY)}, now)
    assert updaterule.expired({"created_at": stamp(now - 30 * DAY)}, now)
    extended = {"created_at": created, "extended_at": stamp(now - 5 * DAY)}
    assert not updaterule.expired(extended, now)
    # An extension older than the creation, or a malformed one, changes nothing.
    assert updaterule.expired({"created_at": created, "extended_at": stamp(now - 40 * DAY)}, now)
    assert updaterule.expired({"created_at": created, "extended_at": "yesterday"}, now)
    assert not updaterule.expired({"created_at": "nonsense"}, now)
    assert not updaterule.expired({}, now)


def test_status_rows_waiting_for_unlisted():
    statuses = [
        status("d1", "installed", userPrincipalName="a@x", lastSyncDateTime="2026-11-30T10:00:00Z"),
        status("d9", "failed", errorCode=-2145124322),
    ]
    result = updaterule.status_rows(statuses, DEVICES)
    assert [row["device"] for row in result["rows"]] == ["D1", "PC-2"]
    assert [row["state"] for row in result["rows"]] == ["updated", "waiting"]
    assert result["counts"] == {"updated": 1, "waiting": 1}
    assert result["waiting_for"] == ["PC-2"]
    assert result["rows"][0]["user"] == "a@x"


def test_status_rows_states_errors_and_order():
    statuses = [
        status("d1", "pendingInstall"),
        status("d2", "failed", errorCode=-2145124322),
        status("d3", "notApplicable"),
    ]
    devices = [*DEVICES, {"id": "D3", "name": "PC-3"}]
    result = updaterule.status_rows(statuses, devices)
    assert [row["state"] for row in result["rows"]] == ["failed", "pending", "not_applicable"]
    assert result["rows"][0]["error"] == "0x8024001E"
    assert result["waiting_for"] == ["D2", "D1"]


def test_main_writes_the_script(tmp_path):
    settings, out = tmp_path / "s.json", tmp_path / "out.ps1"
    settings.write_text(json.dumps(CONFIG), encoding="utf-8")
    assert updaterule.main([str(settings), "Detect", str(out)]) == 0
    assert "[string]$Mode = 'Detect'" in out.read_text(encoding="utf-8-sig")
    assert updaterule.main([]) == 2
