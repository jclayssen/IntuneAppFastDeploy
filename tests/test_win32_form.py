"""The form of a new version, filled from the installer, the source and what a person set."""

from iafd import win32form

CODE = "{23170F69-40C1-2702-2409-000001000000}"


def exe(version: str = "8.7.0") -> dict:
    return {
        "kind": "exe",
        "file_name": f"npp.{version}.Installer.x64.exe",
        "version": version,
        "publisher": "Notepad++ Team",
        "install_command": "",
        "uninstall_command": "",
        "architecture": "x64",
    }


def msi(version: str = "24.09") -> dict:
    return {
        "kind": "msi",
        "file_name": f"7z{version}-x64.msi",
        "version": version,
        "publisher": "Igor Pavlov",
        "install_command": f'msiexec /i "7z{version}-x64.msi" /qn',
        "uninstall_command": f"msiexec /x {CODE} /qn",
        "architecture": "x64",
        "msi": {"product_code": CODE, "package_type": "perMachine"},
    }


EXE_HINTS = {
    "switches": {"silent": "/S"},
    "scope": "machine",
    "architecture": "x64",
    "arp": [{"product_code": "Notepad++", "version": "8.7.0"}],
}


def test_a_new_exe_is_filled_from_the_manifest():
    form = win32form.build(exe(), None, EXE_HINTS, {})
    assert form["install_command"] == '"npp.8.7.0.Installer.x64.exe" /S'
    assert form["run_as"] == "system"
    assert form["detection"] == {
        "type": "registry",
        "key": r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Notepad++",
        "value_name": "DisplayVersion",
        "operator": "version_ge",
        "value": "8.7.0",
        "check32": False,
    }
    assert form["mode"] == "new" and form["rollout"] == "pilot"
    # The manifest gives no uninstall command for this EXE: only that is missing.
    assert win32form.missing(form, exe(), None) == ["uninstall_command"]


def test_the_user_scope_and_an_x86_installer_change_the_hive_and_the_view():
    hints = {**EXE_HINTS, "scope": "user", "architecture": "x86"}
    form = win32form.build(exe(), None, hints, {})
    assert form["run_as"] == "user"
    assert form["detection"]["key"].startswith("HKEY_CURRENT_USER\\")
    assert form["detection"]["check32"] is True


def test_an_uninstall_entry_that_is_a_path_is_not_used():
    hints = {**EXE_HINTS, "arp": [{"product_code": r"..\..\Run", "version": "1"}]}
    form = win32form.build(exe(), None, hints, {})
    assert form["detection"]["type"] == "file"


def test_a_new_msi_needs_nothing_more():
    form = win32form.build(msi(), None, {"product_code": CODE, "scope": "machine"}, {})
    assert form["detection"] == {"type": "msi", "product_code": CODE}
    assert win32form.missing(form, msi(), None) == []


def test_what_a_person_set_is_kept_and_its_detection_moves_to_the_version():
    overrides = {
        "uninstall_command": '"%ProgramFiles%\\Notepad++\\uninstall.exe" /S',
        "detection": {
            "type": "file",
            "path": "%ProgramFiles%\\Notepad++",
            "name": "notepad++.exe",
            "operator": "version_ge",
            "value": "8.6.0",
            "check32": False,
        },
    }
    form = win32form.build(exe("8.7.1"), None, EXE_HINTS, overrides)
    assert form["uninstall_command"].endswith('uninstall.exe" /S')
    assert form["detection"]["value"] == "8.7.1"
    assert win32form.missing(form, exe("8.7.1"), None) == []


def test_an_update_follows_the_application_in_intune_not_the_manifest():
    existing = {
        "id": "app-3",
        "displayName": "Notepad++ 8.6.0",
        "publisher": "Notepad++ Team",
        "displayVersion": "8.6.0",
        "setupFilePath": "npp.8.6.0.Installer.x64.exe",
        "installCommandLine": '"npp.8.6.0.Installer.x64.exe" /S /NCRC',
        "uninstallCommandLine": '"%ProgramFiles%\\Notepad++\\uninstall.exe" /S',
        "installExperience": {"runAsAccount": "system"},
        "rules": [],
    }
    form = win32form.build(exe(), existing, {**EXE_HINTS, "scope": "user"}, {})
    assert form["install_command"] == '"npp.8.7.0.Installer.x64.exe" /S /NCRC'
    assert form["mode"] == "supersede"
    assert form["run_as"] == "system"  # the application's, not the manifest's scope


def test_a_switch_a_shell_would_read_is_not_used():
    hints = {**EXE_HINTS, "switches": {"silent": "/S & calc.exe"}}
    form = win32form.build(exe(), None, hints, {})
    assert form["install_command"] == ""
    assert "install_command" in win32form.missing(form, exe(), None)


def test_a_string_detection_set_by_a_person_moves_to_the_version():
    overrides = {
        "detection": {
            "type": "registry",
            "key": r"HKEY_LOCAL_MACHINE\SOFTWARE\Notepad++",
            "value_name": "Version",
            "operator": "string_eq",
            "value": "8.6.0",
            "check32": False,
        }
    }
    form = win32form.build(exe("8.7.1"), None, EXE_HINTS, overrides)
    assert form["detection"]["value"] == "8.7.1"
