"""The settings and the device script of a winget application."""

import base64
import json
import re

import pytest

from iafd import wingetapp

CONFIG = {"package_id": "Git.Git", "scope": "machine", "target": "2.47.1"}


def embedded(script: str) -> dict:
    found = re.search(r"\$ConfigBase64 = '([^']*)'", script)
    return json.loads(base64.b64decode(found.group(1)))


def test_the_settings_are_checked_and_completed():
    found = wingetapp.clean_config({**CONFIG, "locale": "fr-FR", "timeout_seconds": 99999})
    assert found == {
        "package_id": "Git.Git",
        "scope": "machine",
        "target": "2.47.1",
        "slug": "git-git",
        "timeout_seconds": 3600,
        "locale": "fr-FR",
    }
    assert wingetapp.clean_config({**CONFIG, "target": ""})["target"] == ""


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"package_id": "../x"}, "error.updates_bad_id"),
        ({"scope": "everyone"}, "error.updates_bad_scope"),
        ({"target": "x" * 100}, "error.updates_bad_target"),
        ({"locale": "fr; calc"}, "error.source_bad_language"),
        ({"locale": "fr, de"}, "error.source_bad_language"),
    ],
)
def test_settings_that_are_not_valid_are_refused(changes, code):
    with pytest.raises(wingetapp.WingetAppError, match=code):
        wingetapp.clean_config({**CONFIG, **changes})


@pytest.mark.parametrize("mode", wingetapp.MODES)
def test_the_script_embeds_its_settings_and_the_shared_functions(mode):
    script = wingetapp.render_script(CONFIG, mode)
    assert "@@" not in script
    assert f"[string]$Mode = '{mode}'" in script
    for function in ("Compare-WingetVersion", "Get-InstalledVersion", "Find-UsableWinget"):
        assert f"function {function}" in script
    assert embedded(script) == wingetapp.clean_config(CONFIG)
    # Windows PowerShell reads a file without BOM in the ANSI code page: ASCII only.
    assert script.isascii()
    assert len(re.findall(r"^\s*\$ConfigBase64\s*=", script, re.MULTILINE)) == 1


def test_a_mode_that_is_not_one_of_the_script_is_refused():
    with pytest.raises(wingetapp.WingetAppError):
        wingetapp.render_script(CONFIG, "Library")


def test_the_file_is_named_after_the_package():
    assert wingetapp.script_file_name(CONFIG) == "Winget-git-git.ps1"


def test_the_application_reads_back_from_intune_alone():
    config = {**CONFIG, "locale": "fr-FR"}
    body = wingetapp.app_body(config, "Git")
    assert body["displayName"] == "winget - Git (Git.Git)"
    assert body["description"].startswith(wingetapp.MARKER)
    assert body["displayVersion"] == "2.47.1"
    assert body["installCommandLine"].endswith('-File "Winget-git-git.ps1" -Mode Install')
    assert body["uninstallCommandLine"].endswith('-File "Winget-git-git.ps1" -Mode Uninstall')
    assert body["installExperience"]["runAsAccount"] == "system"
    assert wingetapp.is_winget_app(body)
    assert wingetapp.config_of(body) == wingetapp.clean_config(config)


def test_an_application_without_valid_settings_is_not_read_back():
    assert wingetapp.config_of({"rules": []}) is None
    rule = {"ruleType": "detection", "scriptContent": "bm90IGEgc2NyaXB0"}
    assert wingetapp.config_of({"rules": [rule]}) is None
    assert not wingetapp.is_winget_app({"description": "Something else"})


def test_the_marker_alone_does_not_make_a_winget_application():
    body = wingetapp.app_body(CONFIG, "Git")
    assert not wingetapp.is_winget_app({**body, "setupFilePath": "setup.exe"})
    assert not wingetapp.is_winget_app({**body, "@odata.type": "#microsoft.graph.winGetApp"})


def test_raising_the_target_keeps_the_requirements_of_the_application():
    requirement = {"ruleType": "requirement", "displayName": "Only on laptops"}
    rules = [requirement, {"ruleType": "detection"}]
    patch = wingetapp.content_patch({**CONFIG, "target": "2.48.0"}, "Git", rules)
    assert patch["rules"][0] == requirement
    assert [rule["ruleType"] for rule in patch["rules"]] == ["requirement", "detection"]
