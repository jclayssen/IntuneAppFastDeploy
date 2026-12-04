import pytest

from iafd import appmodel
from iafd.store import RolloutStore, StoreError


def exe_analysis(version="2.0"):
    return {
        "kind": "exe",
        "file_name": "setup-2.0.exe",
        "version": version,
        "product_name": "App",
        "publisher": "Pub",
        "architecture": "any",
        "install_command": '"setup-2.0.exe" /S',
        "uninstall_command": "",
        "msi": {},
    }


@pytest.mark.parametrize(
    ("counts", "superseded"),
    [
        # Seen on a real tenant: the newer app carries supersededAppCount (what it replaces).
        ({"supersededAppCount": 1, "supersedingAppCount": 0}, False),
        # The older app carries supersedingAppCount (what replaces it).
        ({"supersededAppCount": 0, "supersedingAppCount": 1}, True),
        # In the middle of a chain: replaced, and replacing an older one.
        ({"supersededAppCount": 1, "supersedingAppCount": 1}, True),
        ({}, False),
    ],
)
def test_an_app_is_superseded_when_another_app_supersedes_it(counts, superseded):
    assert appmodel.summarize({"id": "a", **counts})["superseded"] is superseded


def file_rule(operation="version", operator="greaterThanOrEqual", value="1.0"):
    return {
        "@odata.type": appmodel.RULE_FILE,
        "ruleType": "detection",
        "path": "C:\\Program Files\\App",
        "fileOrFolderName": "app.exe",
        "check32BitOn64System": False,
        "operationType": operation,
        "operator": operator,
        "comparisonValue": value,
    }


def test_exe_update_moves_version_detection_to_the_new_version():
    existing = {
        "id": "a",
        "displayName": "App",
        "displayVersion": "1.0",
        "setupFilePath": "setup-1.0.exe",
        "installCommandLine": '"setup-1.0.exe" /S',
        "uninstallCommandLine": '"C:\\Program Files\\App\\uninstall.exe" /S',
        "rules": [file_rule()],
    }
    form = appmodel.propose_form(exe_analysis(), existing)
    assert form["install_command"] == '"setup-2.0.exe" /S'
    assert form["uninstall_command"] == existing["uninstallCommandLine"]
    assert form["detection"]["type"] == "file" and form["detection"]["value"] == "2.0"
    body = appmodel.clone_app_body(existing, form, exe_analysis())
    assert body["rules"] == [file_rule(value="2.0")]
    assert "id" not in body and body["msiInformation"] is None


def test_detection_round_trips_through_the_form_model():
    for rule in (file_rule(), file_rule("exists", "notConfigured", None)):
        assert appmodel.detection_rules(appmodel.detection_model([rule])) == [rule]


def test_complex_detection_is_kept_and_bumped():
    script = {
        "@odata.type": "#microsoft.graph.win32LobAppPowerShellScriptRule",
        "ruleType": "detection",
        "scriptContent": "abc",
    }
    existing = {
        "id": "a",
        "displayName": "App",
        "displayVersion": "1.0",
        "setupFilePath": "setup-1.0.exe",
        "installCommandLine": '"setup-1.0.exe" /S',
        "uninstallCommandLine": "u",
        "rules": [file_rule(), script],
    }
    form = appmodel.propose_form(exe_analysis(), existing)
    assert form["detection"]["type"] == "keep"
    assert "warning.detection_kept" in form["warnings"]
    body = appmodel.clone_app_body(existing, form, exe_analysis())
    assert body["rules"] == [file_rule(value="2.0"), script]


def test_unusual_operator_is_not_silently_rewritten():
    assert appmodel.detection_model([file_rule(operator="equal")])["type"] == "keep"


def test_legacy_detection_rules_are_converted():
    app = {
        "detectionRules": [
            {
                "@odata.type": "#microsoft.graph.win32LobAppFileSystemDetection",
                "path": "C:\\App",
                "fileOrFolderName": "a.exe",
                "check32BitOn64System": False,
                "detectionType": "version",
                "operator": "greaterThanOrEqual",
                "detectionValue": "1.0",
            }
        ]
    }
    model = appmodel.detection_model(appmodel.app_rules(app))
    assert model["type"] == "file" and model["value"] == "1.0"


@pytest.mark.parametrize(
    ("detection", "error"),
    [
        ({"type": "msi", "product_code": "nope"}, "error.bad_product_code"),
        ({"type": "file", "path": "", "name": "a", "operator": "exists"}, "error.detection_file"),
        (
            {"type": "file", "path": "p", "name": "a", "operator": "version_ge", "value": ""},
            "error.detection_value",
        ),
        ({"type": "registry", "key": "", "operator": "exists"}, "error.detection_registry"),
        (
            {"type": "file", "path": "p", "name": "a", "operator": "string_eq", "value": "x"},
            "error.bad_detection",
        ),
    ],
)
def test_invalid_detection_is_refused(detection, error):
    with pytest.raises(appmodel.FormError, match=error):
        appmodel.detection_rules(detection)


def test_new_exe_app_body():
    form = appmodel.propose_form(exe_analysis(), None)
    form.update(
        uninstall_command="u /S",
        detection={
            "type": "registry",
            "key": "HKLM\\Software\\App",
            "value_name": "Version",
            "operator": "version_ge",
            "value": "2.0",
        },
    )
    body = appmodel.new_app_body(form, exe_analysis())
    assert body["applicableArchitectures"] == "x86,x64"
    assert body["description"] == "App"
    assert body["installExperience"]["runAsAccount"] == "system"
    assert body["rules"][0]["operationType"] == "version"


def test_merge_assignments_never_duplicates_a_target():
    group = {
        "intent": "required",
        "id": "1",
        "target": {"@odata.type": "#microsoft.graph.groupAssignmentTarget", "groupId": "G"},
    }
    extra = appmodel.stage_assignments(
        {"intent": "available", "targets": [{"type": "group", "id": "g"}, {"type": "allUsers"}]}
    )
    merged = appmodel.merge_assignments([group], extra)
    assert [item["intent"] for item in merged] == ["required", "required"][:1] + ["available"]
    assert all("id" not in item for item in merged)


def test_store_validates_and_persists(tmp_path):
    store = RolloutStore(tmp_path)
    group = "11111111-1111-1111-1111-111111111111"
    store.set(
        "a",
        "App",
        {
            "intent": "available",
            "targets": [
                {"type": "group", "id": group.upper(), "name": "Pilot"},
                {"type": "group", "id": group},
            ],
        },
        None,
    )
    reloaded = RolloutStore(tmp_path).get("a")
    assert reloaded["pilot"] == {
        "intent": "available",
        "targets": [{"type": "group", "id": group, "name": "Pilot"}],
    }
    with pytest.raises(StoreError):
        store.set("a", "App", {"targets": [{"type": "group", "id": "not-a-guid"}]}, None)
    assert RolloutStore(tmp_path).get("unknown")["prod"]["targets"] == []


@pytest.mark.parametrize(
    ("name", "old", "new", "expected"),
    [
        ("7-Zip 23.01 (x64 edition)", "23.01.00.0", "24.08.00.0", "7-Zip 24.08 (x64 edition)"),
        ("App 1.0", "1.0", "2.0", "App 2.0"),
        ("App", "1.0", "2.0", "App"),
        ("App 11.0.1", "1.0", "2.0", "App 11.0.1"),
        ("Tool 3.2.1", "3.2.1.0", "3.3.0.0", "Tool 3.3.0"),
        ("App 1.0", "", "2.0", "App 1.0"),
    ],
)
def test_rename_for_version(name, old, new, expected):
    assert appmodel.rename_for_version(name, old, new) == expected


def test_new_assignments_use_win32_settings_and_available_ones_follow_supersedence():
    required = appmodel.assignment_for({"type": "allDevices"}, "required")
    assert required["settings"]["@odata.type"] == "#microsoft.graph.win32LobAppAssignmentSettings"
    assert "autoUpdateSettings" not in required["settings"]
    available = appmodel.assignment_for({"type": "group", "id": "g"}, "available")
    assert available["target"]["groupId"] == "g"
    assert available["settings"]["autoUpdateSettings"]["autoUpdateSupersededAppsState"] == "enabled"


def test_clone_drops_read_only_and_script_references():
    existing = {
        "id": "a",
        "displayName": "App",
        "displayVersion": "1.0",
        "size": 5,
        "committedContentVersion": "3",
        "isAssigned": True,
        "publishingState": "published",
        "activeInstallScript": {"targetId": "s"},
        "detectionRules": [],
        "notes": "n",
        "setupFilePath": "setup-1.0.exe",
        "installCommandLine": '"setup-1.0.exe" /S',
        "uninstallCommandLine": "u",
        "rules": [file_rule()],
    }
    form = appmodel.propose_form(exe_analysis(), existing)
    body = appmodel.clone_app_body(existing, form, exe_analysis())
    assert not set(body) & appmodel.READ_ONLY
    assert body["notes"] == "n"


def test_unwritable_config_folder_is_reported_not_crashed(tmp_path, monkeypatch):
    blocker = tmp_path / "config"
    blocker.write_text("a file where the folder should be")
    assert RolloutStore(blocker).writable() is False

    store = RolloutStore(tmp_path / "ok")
    assert store.writable() is True

    def denied(*_):
        raise PermissionError("read-only")

    monkeypatch.setattr("iafd.store.os.replace", denied)
    with pytest.raises(StoreError, match="error.config_not_writable"):
        store.set("a", "App", None, None)


# --------------------------------------------------------------------------- install context


def updatable_app(**extra):
    return {
        "id": "a",
        "displayName": "App 1.0",
        "displayVersion": "1.0",
        "publisher": "Pub",
        "description": "Desc",
        "setupFilePath": "setup-1.0.exe",
        "installCommandLine": '"setup-1.0.exe" /S',
        "uninstallCommandLine": '"C:\\Program Files\\App\\uninstall.exe" /S',
        "rules": [file_rule()],
        **extra,
    }


def new_exe_form(**extra):
    form = appmodel.propose_form(exe_analysis(), None)
    form.update(
        publisher="Pub",
        uninstall_command="uninstall.exe /S",
        detection={
            "type": "file",
            "path": "C:\\App",
            "name": "app.exe",
            "operator": "version_ge",
            "value": "2.0",
        },
    )
    form.update(extra)
    return form


@pytest.mark.parametrize("run_as", ["system", "user"])
def test_new_app_sends_the_install_context(run_as):
    body = appmodel.new_app_body(new_exe_form(run_as=run_as), exe_analysis())
    assert body["installExperience"]["runAsAccount"] == run_as


def test_new_app_installs_as_system_when_nothing_is_chosen():
    form = new_exe_form()
    del form["run_as"]
    body = appmodel.new_app_body(form, exe_analysis())
    assert body["installExperience"] == {
        "runAsAccount": "system",
        "deviceRestartBehavior": "basedOnReturnCode",
    }


def test_unknown_install_context_is_refused():
    with pytest.raises(appmodel.FormError, match="error.bad_run_as"):
        appmodel.new_app_body(new_exe_form(run_as="administrator"), exe_analysis())
    existing = updatable_app()
    form = appmodel.propose_form(exe_analysis(), existing)
    form["run_as"] = "root"
    with pytest.raises(appmodel.FormError, match="error.bad_run_as"):
        appmodel.clone_app_body(existing, form, exe_analysis())
    with pytest.raises(appmodel.FormError, match="error.bad_run_as"):
        appmodel.inplace_patch(existing, form, exe_analysis(), "1")


def test_update_form_shows_the_install_context_of_the_current_app():
    user_app = updatable_app(
        installExperience={"runAsAccount": "user", "deviceRestartBehavior": "suppress"}
    )
    assert appmodel.propose_form(exe_analysis(), user_app)["run_as"] == "user"
    # An app whose install experience Graph does not return installs as system.
    assert appmodel.propose_form(exe_analysis(), updatable_app())["run_as"] == "system"


def test_update_keeps_the_install_context_unless_it_is_changed():
    experience = {
        "runAsAccount": "user",
        "deviceRestartBehavior": "suppress",
        "maxRunTimeInMinutes": 90,
    }
    existing = updatable_app(installExperience=experience)
    form = appmodel.propose_form(exe_analysis(), existing)

    # Untouched: the copy carries the same object, the in-place update does not send it.
    clone = appmodel.clone_app_body(existing, form, exe_analysis())
    assert clone["installExperience"] == experience
    assert "installExperience" not in appmodel.inplace_patch(existing, form, exe_analysis(), "1")
    # A form that says nothing about it changes nothing either.
    silent = {key: value for key, value in form.items() if key != "run_as"}
    clone = appmodel.clone_app_body(existing, silent, exe_analysis())
    assert clone["installExperience"] == experience
    assert "installExperience" not in appmodel.inplace_patch(existing, silent, exe_analysis(), "1")

    # Changed: only the account moves, the rest of the object is kept.
    form["run_as"] = "system"
    wanted = {**experience, "runAsAccount": "system"}
    assert appmodel.clone_app_body(existing, form, exe_analysis())["installExperience"] == wanted
    patch = appmodel.inplace_patch(existing, form, exe_analysis(), "1")
    assert patch["installExperience"] == wanted
    assert existing["installExperience"] == experience  # the app read from Intune is not modified


def test_install_context_of_an_app():
    assert appmodel.run_as_of(updatable_app()) == "system"
    assert appmodel.run_as_of(updatable_app(installExperience={"runAsAccount": "user"})) == "user"


# --------------------------------------------------------------------------- notifications


def test_stage_assignments_carry_the_notification_setting():
    stage = {"intent": "required", "targets": [{"type": "allDevices"}]}
    assert appmodel.stage_assignments(stage)[0]["settings"]["notifications"] == "showAll"
    for value in ("showAll", "showReboot", "hideAll"):
        settings = appmodel.stage_assignments(stage, value)[0]["settings"]
        assert settings["notifications"] == value
        assert settings["@odata.type"] == "#microsoft.graph.win32LobAppAssignmentSettings"


def test_assignment_description_tells_the_notification_setting():
    built = appmodel.assignment_for({"type": "allUsers"}, "required", "hideAll")
    assert appmodel.describe_assignment(built)["notifications"] == "hideAll"
    # Assignments made elsewhere may have no settings at all.
    bare = {"intent": "required", "target": built["target"], "settings": None}
    assert appmodel.describe_assignment(bare)["notifications"] is None


def test_store_keeps_the_notification_setting(tmp_path):
    store = RolloutStore(tmp_path)
    assert store.get("app-1")["notifications"] == "showAll"
    store.set("app-1", "App", None, None, "showReboot")
    assert store.get("app-1")["notifications"] == "showReboot"
    # Saving the groups without saying anything about notifications keeps the setting.
    store.set("app-1", "App", None, None)
    assert store.get("app-1")["notifications"] == "showReboot"
    # It follows the application to its next version, like the groups.
    store.move("app-1", "app-2", "App 2")
    assert store.get("app-2")["notifications"] == "showReboot"
    assert store.get("app-1")["notifications"] == "showAll"
    with pytest.raises(StoreError, match="error.bad_notifications"):
        store.set("app-2", "App", None, None, "silent")
    assert store.get("app-2")["notifications"] == "showReboot"


# --------------------------------------------------------------------------- advanced settings

ADVANCED_DEFAULTS = {
    "disk_space_mb": None,
    "memory_mb": None,
    "processors": None,
    "cpu_speed_mhz": None,
    "windows_release": "1607",
    "restart_behavior": "basedOnReturnCode",
    "max_run_time": None,
    "allow_uninstall": False,
}
ADVANCED_PROPERTIES = (
    "minimumFreeDiskSpaceInMB",
    "minimumMemoryInMB",
    "minimumNumberOfProcessors",
    "minimumCpuSpeedInMHz",
    "allowAvailableUninstall",
)


def tuned_app(**extra):
    """An existing app on which someone set every advanced setting."""
    return updatable_app(
        minimumFreeDiskSpaceInMB=500,
        minimumMemoryInMB=4096,
        minimumNumberOfProcessors=2,
        minimumCpuSpeedInMHz=1800,
        minimumSupportedWindowsRelease="21H1",
        allowAvailableUninstall=True,
        installExperience={
            "runAsAccount": "user",
            "deviceRestartBehavior": "suppress",
            "maxRunTimeInMinutes": 90,
        },
        **extra,
    )


def test_new_app_form_proposes_the_defaults_of_the_tool():
    assert appmodel.propose_form(exe_analysis(), None)["advanced"] == ADVANCED_DEFAULTS


def test_new_app_is_unchanged_when_the_advanced_section_is_left_alone():
    form = new_exe_form()
    assert form["advanced"] == ADVANCED_DEFAULTS
    untouched = appmodel.new_app_body(form, exe_analysis())
    without = appmodel.new_app_body(
        {key: value for key, value in form.items() if key != "advanced"}, exe_analysis()
    )
    assert untouched == without
    assert untouched["minimumSupportedWindowsRelease"] == "1607"
    assert untouched["installExperience"] == {
        "runAsAccount": "system",
        "deviceRestartBehavior": "basedOnReturnCode",
    }
    for prop in ADVANCED_PROPERTIES:
        assert prop not in untouched, prop


def test_new_app_carries_the_advanced_settings():
    form = new_exe_form(
        advanced={
            "disk_space_mb": "500",  # as typed in a text field
            "memory_mb": 4096,
            "processors": 2,
            "cpu_speed_mhz": " 1800 ",
            "windows_release": "Windows11_23H2",
            "restart_behavior": "suppress",
            "max_run_time": 120,
            "allow_uninstall": True,
        }
    )
    body = appmodel.new_app_body(form, exe_analysis())
    assert body["minimumFreeDiskSpaceInMB"] == 500
    assert body["minimumMemoryInMB"] == 4096
    assert body["minimumNumberOfProcessors"] == 2
    assert body["minimumCpuSpeedInMHz"] == 1800
    assert body["minimumSupportedWindowsRelease"] == "Windows11_23H2"
    assert body["allowAvailableUninstall"] is True
    assert body["installExperience"] == {
        "runAsAccount": "system",
        "deviceRestartBehavior": "suppress",
        "maxRunTimeInMinutes": 120,
    }


def test_only_the_filled_advanced_fields_are_sent():
    form = new_exe_form(advanced={"memory_mb": "2048", "disk_space_mb": ""})
    body = appmodel.new_app_body(form, exe_analysis())
    assert body["minimumMemoryInMB"] == 2048
    assert "minimumFreeDiskSpaceInMB" not in body
    assert body["minimumSupportedWindowsRelease"] == "1607"


@pytest.mark.parametrize(
    ("advanced", "error", "detail"),
    [
        ({"disk_space_mb": -5}, "error.advanced_number", "minimumFreeDiskSpaceInMB"),
        ({"disk_space_mb": 0}, "error.advanced_number", "minimumFreeDiskSpaceInMB"),
        ({"memory_mb": "many"}, "error.advanced_number", "minimumMemoryInMB"),
        ({"memory_mb": "-1"}, "error.advanced_number", "minimumMemoryInMB"),
        ({"processors": 1.5}, "error.advanced_number", "minimumNumberOfProcessors"),
        ({"processors": True}, "error.advanced_number", "minimumNumberOfProcessors"),
        ({"cpu_speed_mhz": [1800]}, "error.advanced_number", "minimumCpuSpeedInMHz"),
        ({"cpu_speed_mhz": 2**31}, "error.advanced_number", "minimumCpuSpeedInMHz"),
        ({"memory_mb": "9" * 5000}, "error.advanced_number", "minimumMemoryInMB"),
        ({"max_run_time": 0}, "error.advanced_number", "maxRunTimeInMinutes"),
        ({"max_run_time": 1441}, "error.advanced_number", "maxRunTimeInMinutes"),
        ({"restart_behavior": "never"}, "error.bad_restart_behavior", ""),
        ({"restart_behavior": ["force"]}, "error.bad_restart_behavior", ""),
        ({"windows_release": "Windows12"}, "error.bad_windows_release", ""),
        ({"windows_release": 1607}, "error.bad_windows_release", ""),
        ({"allow_uninstall": "yes"}, "error.bad_advanced", ""),
        ("everything", "error.bad_advanced", ""),
    ],
)
def test_invalid_advanced_settings_are_refused_on_the_server(advanced, error, detail):
    existing = tuned_app()
    update = {**appmodel.propose_form(exe_analysis(), existing), "advanced": advanced}
    attempts = (
        lambda: appmodel.new_app_body(new_exe_form(advanced=advanced), exe_analysis()),
        lambda: appmodel.clone_app_body(existing, update, exe_analysis()),
        lambda: appmodel.inplace_patch(existing, update, exe_analysis(), "1"),
    )
    for attempt in attempts:
        with pytest.raises(appmodel.FormError, match=error) as caught:
            attempt()
        assert caught.value.detail == detail


def test_update_form_is_filled_with_the_settings_read_from_intune():
    assert appmodel.propose_form(exe_analysis(), tuned_app())["advanced"] == {
        "disk_space_mb": 500,
        "memory_mb": 4096,
        "processors": 2,
        "cpu_speed_mhz": 1800,
        "windows_release": "21H1",
        "restart_behavior": "suppress",
        "max_run_time": 90,
        "allow_uninstall": True,
    }
    # An app that says nothing: empty fields, and no Windows release is proposed for it.
    assert appmodel.propose_form(exe_analysis(), updatable_app())["advanced"] == {
        **ADVANCED_DEFAULTS,
        "windows_release": "",
    }


def test_update_left_alone_keeps_every_advanced_setting():
    existing = tuned_app()
    form = appmodel.propose_form(exe_analysis(), existing)
    silent = {key: value for key, value in form.items() if key != "advanced"}

    clone = appmodel.clone_app_body(existing, form, exe_analysis())
    assert clone == appmodel.clone_app_body(existing, silent, exe_analysis())
    assert clone["minimumFreeDiskSpaceInMB"] == 500 and clone["minimumMemoryInMB"] == 4096
    assert clone["minimumSupportedWindowsRelease"] == "21H1"
    assert clone["allowAvailableUninstall"] is True
    assert clone["installExperience"] == existing["installExperience"]

    # The in-place update sends none of these settings: Intune keeps what it has.
    patch = appmodel.inplace_patch(existing, form, exe_analysis(), "1")
    assert patch == appmodel.inplace_patch(existing, silent, exe_analysis(), "1")
    assert "installExperience" not in patch
    assert "minimumSupportedWindowsRelease" not in patch
    for prop in ADVANCED_PROPERTIES:
        assert prop not in patch, prop


def test_update_changes_only_the_advanced_settings_that_were_modified():
    existing = tuned_app()
    form = appmodel.propose_form(exe_analysis(), existing)
    form["advanced"].update(memory_mb="8192", restart_behavior="force", disk_space_mb="")

    patch = appmodel.inplace_patch(existing, form, exe_analysis(), "1")
    assert patch["minimumMemoryInMB"] == 8192
    assert patch["minimumFreeDiskSpaceInMB"] is None  # emptied: the requirement is removed
    assert patch["installExperience"] == {
        "runAsAccount": "user",
        "deviceRestartBehavior": "force",
        "maxRunTimeInMinutes": 90,
    }
    for prop in ("minimumNumberOfProcessors", "minimumCpuSpeedInMHz", "allowAvailableUninstall"):
        assert prop not in patch, prop
    assert "minimumSupportedWindowsRelease" not in patch

    clone = appmodel.clone_app_body(existing, form, exe_analysis())
    assert clone["minimumMemoryInMB"] == 8192 and clone["minimumFreeDiskSpaceInMB"] is None
    assert clone["minimumNumberOfProcessors"] == 2 and clone["minimumCpuSpeedInMHz"] == 1800
    assert clone["installExperience"]["deviceRestartBehavior"] == "force"
    assert clone["installExperience"]["runAsAccount"] == "user"
    assert existing["minimumMemoryInMB"] == 4096  # the app read from Intune is not modified
    assert existing["installExperience"]["deviceRestartBehavior"] == "suppress"


def test_update_can_switch_the_other_advanced_settings():
    existing = tuned_app()
    form = appmodel.propose_form(exe_analysis(), existing)
    form["advanced"].update(
        windows_release="Windows11_22H2", allow_uninstall=False, max_run_time="30"
    )
    patch = appmodel.inplace_patch(existing, form, exe_analysis(), "1")
    assert patch["minimumSupportedWindowsRelease"] == "Windows11_22H2"
    assert patch["allowAvailableUninstall"] is False
    assert patch["installExperience"]["maxRunTimeInMinutes"] == 30


def test_emptied_install_time_goes_back_to_the_default_of_intune():
    existing = tuned_app()
    form = appmodel.propose_form(exe_analysis(), existing)
    form["advanced"]["max_run_time"] = ""
    patch = appmodel.inplace_patch(existing, form, exe_analysis(), "1")
    assert patch["installExperience"]["maxRunTimeInMinutes"] == 60
    # Nothing to send when the app is already at the default, or never said anything.
    for experience in (
        {"runAsAccount": "system", "maxRunTimeInMinutes": 60},
        {"runAsAccount": "system", "maxRunTimeInMinutes": 0},
        None,
    ):
        usual = updatable_app(installExperience=experience)
        form = appmodel.propose_form(exe_analysis(), usual)
        form["advanced"]["max_run_time"] = ""
        assert "installExperience" not in appmodel.inplace_patch(usual, form, exe_analysis(), "1")


def test_a_windows_release_the_tool_does_not_know_is_kept_but_cannot_be_chosen():
    existing = {**tuned_app(), "minimumSupportedWindowsRelease": "Windows11_99H9"}
    form = appmodel.propose_form(exe_analysis(), existing)
    assert form["advanced"]["windows_release"] == "Windows11_99H9"
    clone = appmodel.clone_app_body(existing, form, exe_analysis())
    assert clone["minimumSupportedWindowsRelease"] == "Windows11_99H9"
    assert "minimumSupportedWindowsRelease" not in appmodel.inplace_patch(
        existing, form, exe_analysis(), "1"
    )
    form["advanced"]["windows_release"] = "Windows11_98H8"
    with pytest.raises(appmodel.FormError, match="error.bad_windows_release"):
        appmodel.clone_app_body(existing, form, exe_analysis())


# ----------------------------------------------------- advanced settings changed on their own


def test_advanced_patch_only_carries_what_changed():
    existing = tuned_app()
    advanced = appmodel.advanced_model(existing)
    advanced.update(memory_mb="8192", restart_behavior="force")
    assert appmodel.advanced_patch(existing, {"advanced": advanced}) == {
        "@odata.type": appmodel.WIN32,
        "minimumMemoryInMB": 8192,
        # Graph replaces the whole object: the account and the run time are copied.
        "installExperience": {
            "runAsAccount": "user",
            "deviceRestartBehavior": "force",
            "maxRunTimeInMinutes": 90,
        },
    }


def test_advanced_patch_is_empty_when_nothing_changed():
    existing = tuned_app()
    assert (
        appmodel.advanced_patch(existing, {"advanced": appmodel.advanced_model(existing)}) is None
    )
    # The form sends its numbers as text.
    as_typed = {
        key: "" if value is None else str(value) if type(value) is int else value
        for key, value in appmodel.advanced_model(existing).items()
    }
    assert appmodel.advanced_patch(existing, {"advanced": as_typed}) is None


def test_advanced_patch_removes_a_requirement_that_was_emptied():
    existing = tuned_app()
    advanced = {**appmodel.advanced_model(existing), "disk_space_mb": "", "max_run_time": ""}
    assert appmodel.advanced_patch(existing, {"advanced": advanced}) == {
        "@odata.type": appmodel.WIN32,
        "minimumFreeDiskSpaceInMB": None,
        "installExperience": {
            "runAsAccount": "user",
            "deviceRestartBehavior": "suppress",
            "maxRunTimeInMinutes": 60,
        },
    }


def test_advanced_patch_only_names_advanced_settings_and_ignores_the_install_account():
    existing = tuned_app()
    advanced = {**appmodel.advanced_model(existing), "processors": 8, "allow_uninstall": False}
    patch = appmodel.advanced_patch(existing, {"advanced": advanced, "run_as": "system"})
    assert set(patch) == {"@odata.type", "minimumNumberOfProcessors", "allowAvailableUninstall"}


@pytest.mark.parametrize(
    "form", [{}, {"advanced": None}, {"advanced": "everything"}, {"advanced": []}]
)
def test_advanced_patch_needs_the_settings(form):
    with pytest.raises(appmodel.FormError, match="error.bad_advanced"):
        appmodel.advanced_patch(tuned_app(), form)


def test_advanced_patch_refuses_what_the_review_screen_refuses():
    with pytest.raises(appmodel.FormError, match="error.advanced_number") as caught:
        appmodel.advanced_patch(tuned_app(), {"advanced": {"memory_mb": "many"}})
    assert caught.value.detail == "minimumMemoryInMB"
    with pytest.raises(appmodel.FormError, match="error.bad_windows_release"):
        appmodel.advanced_patch(tuned_app(), {"advanced": {"windows_release": "Windows12"}})


@pytest.mark.parametrize("experience", [None, {}, {"deviceRestartBehavior": "allow"}])
def test_advanced_patch_always_sends_a_whole_install_experience(experience):
    """Graph replaces the object: the account is said even when the app did not carry it."""
    existing = updatable_app(installExperience=experience)
    advanced = {**appmodel.advanced_model(existing), "restart_behavior": "force"}
    assert appmodel.advanced_patch(existing, {"advanced": advanced}) == {
        "@odata.type": appmodel.WIN32,
        "installExperience": {"runAsAccount": "system", "deviceRestartBehavior": "force"},
    }


def test_advanced_patch_keeps_extra_members_of_the_install_experience():
    existing = tuned_app()
    existing["installExperience"]["somethingNew"] = "kept"
    advanced = {**appmodel.advanced_model(existing), "max_run_time": "120"}
    patch = appmodel.advanced_patch(existing, {"advanced": advanced})
    assert patch["installExperience"] == {
        "runAsAccount": "user",
        "deviceRestartBehavior": "suppress",
        "maxRunTimeInMinutes": 120,
        "somethingNew": "kept",
    }


def test_advanced_patch_keeps_a_windows_release_the_tool_does_not_know():
    existing = {**tuned_app(), "minimumSupportedWindowsRelease": "Windows11_26H1"}
    advanced = {**appmodel.advanced_model(existing), "memory_mb": "8192"}
    assert appmodel.advanced_patch(existing, {"advanced": advanced}) == {
        "@odata.type": appmodel.WIN32,
        "minimumMemoryInMB": 8192,
    }


def test_advanced_patch_refuses_an_uninstall_choice_that_is_not_yes_or_no():
    with pytest.raises(appmodel.FormError, match="error.bad_advanced"):
        appmodel.advanced_patch(tuned_app(), {"advanced": {"allow_uninstall": "yes"}})


def _a(target: dict, intent: str = "required") -> dict:
    return appmodel.assignment_for(target, intent, "showAll")


def test_sync_assignments_adds_removes_changes_and_keeps_removals():
    group = {"type": "group", "id": "11111111-1111-1111-1111-111111111111"}
    current = [
        _a({"type": "allDevices"}),
        _a({"type": "allUsers"}, "available"),
        *appmodel.uninstall_assignments(
            [{"type": "group", "id": "99999999-9999-9999-9999-999999999999"}]
        ),
    ]
    wanted = [_a({"type": "allUsers"}), _a(group)]

    plan = appmodel.sync_assignments(current, wanted)

    keys = lambda items: [appmodel.target_key(i["target"]) for i in items]  # noqa: E731
    assert keys(plan["added"]) == [group["id"]]
    assert [i["target"]["@odata.type"] for i in plan["removed"]] == [
        "#microsoft.graph.allDevicesAssignmentTarget"
    ]
    assert [i["intent"] for i in plan["changed"]] == ["required"]
    assert sorted(i["intent"] for i in plan["result"]) == ["required", "required", "uninstall"]


def test_sync_assignments_with_nothing_different_changes_nothing():
    current = [_a({"type": "allDevices"})]
    plan = appmodel.sync_assignments(current, [_a({"type": "allDevices"})])
    assert plan["added"] == plan["removed"] == plan["changed"] == []


def test_keeping_exclusions_sends_back_the_groups_left_out():
    exclusion = {
        "id": "x",
        "intent": "uninstall",
        "target": {"@odata.type": appmodel.EXCLUSION_TARGET, "groupId": "g-out"},
        "settings": None,
    }
    other = {
        "intent": "uninstall",
        "target": {"@odata.type": "#microsoft.graph.groupAssignmentTarget", "groupId": "g-old"},
    }
    kept = appmodel.exclusions([exclusion, other])
    assert kept == [appmodel.clean_assignment(exclusion)]
    wanted = appmodel.uninstall_assignments([{"type": "allDevices"}])
    assert appmodel.keeping_exclusions(wanted, kept) == [*wanted, *kept]
    retargeted = appmodel.uninstall_assignments([{"type": "group", "id": "g-out"}])
    assert appmodel.keeping_exclusions(retargeted, kept) == retargeted


# --------------------------------------------------------------------------- missing fields


def fields_of(missing: list[dict]) -> list[str]:
    return [item["field"] for item in missing]


def test_a_proposed_exe_form_lists_everything_it_still_lacks_at_once():
    form = appmodel.propose_form(exe_analysis(), None)
    form["publisher"] = ""
    missing = appmodel.missing_fields(form, exe_analysis())
    assert fields_of(missing) == ["publisher", "uninstall_command", "detection"]
    assert missing[0] == {
        "field": "publisher",
        "code": "error.publisher_required",
        "detail": "",
    }


def test_a_complete_form_lacks_nothing():
    assert appmodel.missing_fields(new_exe_form(), exe_analysis()) == []


def test_an_empty_form_lacks_every_required_field():
    missing = appmodel.missing_fields({}, exe_analysis())
    assert fields_of(missing) == [
        "display_name",
        "publisher",
        "install_command",
        "uninstall_command",
        "detection",
    ]


def test_wrong_settings_are_listed_with_their_field():
    form = new_exe_form(run_as="admin", advanced={"max_run_time": "ten"})
    missing = appmodel.missing_fields(form, exe_analysis())
    assert fields_of(missing) == ["run_as", "advanced"]
    assert missing[1]["code"] == "error.advanced_number"
    assert missing[1]["detail"] == "maxRunTimeInMinutes"


def test_an_update_takes_the_publisher_of_the_current_app():
    form = appmodel.propose_form(exe_analysis(), updatable_app())
    form["publisher"] = ""
    assert appmodel.missing_fields(form, exe_analysis(), updatable_app()) == []


@pytest.mark.parametrize(
    "form",
    [
        {},
        {"display_name": "App"},
        new_exe_form(),
        new_exe_form(publisher=""),
        new_exe_form(install_command=" "),
        new_exe_form(detection={"type": "file"}),
        new_exe_form(detection={"type": "keep"}),
        new_exe_form(run_as="nobody"),
        new_exe_form(advanced="loud"),
    ],
)
def test_nothing_missing_means_the_body_can_be_built(form):
    """The list and the body builder agree: an empty list is a form Intune gets."""
    missing = appmodel.missing_fields(form, exe_analysis())
    try:
        appmodel.new_app_body(form, exe_analysis())
    except appmodel.FormError as exc:
        assert missing, f"{exc} not listed"
        assert str(exc) in [item["code"] for item in missing]
    else:
        assert missing == []


def test_a_wrong_replacement_is_listed_once_under_its_own_field():
    form = new_exe_form(replace={"enabled": True, "mode": "bogus"})
    missing = appmodel.missing_fields(form, exe_analysis())
    assert [(item["field"], item["code"]) for item in missing] == [
        ("replace", "error.replace_bad_mode")
    ]


@pytest.mark.parametrize(
    ("changes", "field", "code"),
    [
        ({"detection": "x"}, "detection", "error.bad_detection"),
        ({"replace": "x"}, "replace", "error.replace_bad_mode"),
        ({"architecture": ["x64"]}, "architecture", "error.bad_form"),
    ],
)
def test_a_value_of_the_wrong_type_is_listed_not_raised(changes, field, code):
    missing = appmodel.missing_fields(new_exe_form(**changes), exe_analysis())
    assert (field, code) in [(item["field"], item["code"]) for item in missing]
