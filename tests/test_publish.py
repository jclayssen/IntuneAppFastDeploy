import os

import pytest

from iafd import appmodel, intunewin, publish
from iafd.graph import Graph, GraphError
from iafd.store import RolloutStore, StoreError

from .fake_intune import BASE, FakeIntune

GROUP_PILOT = "11111111-1111-1111-1111-111111111111"
GROUP_PROD = "22222222-2222-2222-2222-222222222222"
GROUP_OTHER = "44444444-4444-4444-4444-444444444444"
OLD_CODE = "{AAAAAAAA-0000-0000-0000-000000000001}"
NEW_CODE = "{AAAAAAAA-0000-0000-0000-000000000002}"


@pytest.fixture
def intune():
    return FakeIntune()


@pytest.fixture
def graph(intune):
    client = Graph(lambda: "test-token", BASE, transport=intune.transport(), sleep=lambda _: None)
    yield client
    client.close()


@pytest.fixture
def store(tmp_path):
    return RolloutStore(tmp_path / "config")


@pytest.fixture
def package(tmp_path):
    setup = tmp_path / "app-2.0.msi"
    setup.write_bytes(os.urandom(50_000))
    return intunewin.build_package(setup, tmp_path / "pkg")


def msi_analysis(version="2.0", code=NEW_CODE):
    return {
        "kind": "msi",
        "file_name": "app-2.0.msi",
        "version": version,
        "product_name": "App",
        "publisher": "Pub",
        "architecture": "x64",
        "install_command": 'msiexec /i "app-2.0.msi" /qn /norestart',
        "uninstall_command": f'msiexec /x "{code}" /qn /norestart',
        "msi": {"product_code": code, "upgrade_code": "", "package_type": "perMachine"},
    }


def existing_app(intune, version="1.0", code=OLD_CODE, **extra):
    return intune.add_app(
        displayName=f"App {version}",
        displayVersion=version,
        setupFilePath=f"app-{version}.msi",
        fileName=f"app-{version}.intunewin",
        installCommandLine=f'msiexec /i "app-{version}.msi" /qn /norestart',
        uninstallCommandLine=f'msiexec /x "{code}" /qn /norestart',
        notes="written by a colleague",
        rules=[
            {
                "@odata.type": appmodel.RULE_PRODUCT,
                "ruleType": "detection",
                "productCode": code,
                "productVersionOperator": "notConfigured",
                "productVersion": None,
            },
            {
                "@odata.type": appmodel.RULE_REGISTRY,
                "ruleType": "requirement",
                "keyPath": "HKLM\\X",
                "valueName": None,
                "operationType": "exists",
                "operator": "notConfigured",
                "comparisonValue": None,
                "check32BitOn64System": False,
            },
        ],
        **extra,
    )


def steps():
    seen = []
    return seen, seen.append, lambda done, total: None


def test_new_app_is_created_uploaded_and_assigned_to_the_pilot(intune, graph, store, package):
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, None)
    form.update(
        rollout="pilot",
        pilot={"intent": "required", "targets": [{"type": "group", "id": GROUP_PILOT}]},
        prod={"intent": "required", "targets": [{"type": "allDevices"}]},
    )
    seen, step, progress = steps()
    outcome = publish.publish_new(graph, store, package, analysis, form, step, progress)
    app = intune.apps[outcome["app_id"]]
    assert app["committedContentVersion"] == "1"
    assert app["setupFilePath"] == "app-2.0.msi"
    assert app["fileName"] == "app-2.0.intunewin"
    assert app["msiInformation"]["productCode"] == NEW_CODE
    assert app["rules"][0]["productCode"] == NEW_CODE
    assert intune.committed_blob == package.encrypted_path.read_bytes()
    targets = [a["target"].get("groupId") for a in intune.assignments[app["id"]]]
    assert targets == [GROUP_PILOT]
    assert seen == ["step.create", "step.upload", "step.commit", "step.assign"]
    assert store.get(app["id"])["prod"]["targets"] == [{"type": "allDevices"}]


def test_failed_upload_leaves_no_half_created_app(intune, graph, store, package):
    intune.fail_commit = True
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, None)
    seen, step, progress = steps()
    with pytest.raises(GraphError):
        publish.publish_new(graph, store, package, analysis, form, step, progress)
    assert intune.apps == {}


def test_supersede_clones_the_app_and_goes_to_pilot_first(intune, graph, store, package):
    current = existing_app(intune)
    intune.assignments[current["id"]] = [
        {
            "id": "x",
            "intent": "required",
            "source": "direct",
            "settings": None,
            "target": {
                "@odata.type": "#microsoft.graph.groupAssignmentTarget",
                "groupId": GROUP_PROD,
            },
        }
    ]
    store.set(
        current["id"],
        "App",
        {"intent": "required", "targets": [{"type": "group", "id": GROUP_PILOT}]},
        None,
    )
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    assert form["display_name"] == "App 2.0"
    assert form["install_command"] == 'msiexec /i "app-2.0.msi" /qn /norestart'
    assert NEW_CODE in form["uninstall_command"] and OLD_CODE not in form["uninstall_command"]
    assert form["detection"] == {"type": "msi", "product_code": NEW_CODE}
    form.update(mode="supersede", rollout="pilot")
    seen, step, progress = steps()
    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress
    )
    new = intune.apps[outcome["app_id"]]
    assert new["id"] != current["id"] and current["id"] in intune.apps
    assert new["notes"] == "written by a colleague"
    assert new["displayVersion"] == "2.0"
    kinds = sorted(rule["ruleType"] for rule in new["rules"])
    assert kinds == ["detection", "requirement"]
    assert intune.relationships[new["id"]] == [
        {
            "@odata.type": appmodel.SUPERSEDENCE,
            "targetId": current["id"],
            "supersedenceType": "update",
        }
    ]
    assert [a["target"]["groupId"] for a in intune.assignments[new["id"]]] == [GROUP_PILOT]
    assert outcome["removed"] == []
    # The pilot/production groups follow the application to its new version.
    assert store.get(new["id"])["pilot"]["targets"][0]["id"] == GROUP_PILOT
    assert store.get(current["id"])["pilot"]["targets"] == []

    # "Go to production": without configured groups, reuse the previous version's.
    publish.promote(graph, store, new["id"])
    groups = sorted(a["target"]["groupId"] for a in intune.assignments[new["id"]])
    assert groups == [GROUP_PILOT, GROUP_PROD]


def test_third_version_removes_the_oldest_and_keeps_two(intune, graph, store, package):
    oldest = existing_app(intune, "0.9", "{AAAAAAAA-0000-0000-0000-000000000000}")
    dependency = intune.add_app(displayName="Runtime")
    current = existing_app(intune)
    intune.relationships[current["id"]] = [
        {
            "@odata.type": appmodel.SUPERSEDENCE,
            "targetId": oldest["id"],
            "supersedenceType": "update",
        },
        {
            "@odata.type": "#microsoft.graph.mobileAppDependency",
            "targetId": dependency["id"],
            "dependencyType": "autoInstall",
        },
    ]
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="prod", cleanup_old=True)
    seen, step, progress = steps()
    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress, reviewed={oldest["id"]}
    )
    assert oldest["id"] not in intune.apps
    assert [item["id"] for item in outcome["removed"]] == [oldest["id"]]
    assert set(intune.apps) == {dependency["id"], current["id"], outcome["app_id"]}
    # The current version keeps its dependency and loses only the old supersedence.
    assert intune.relationships[current["id"]] == [
        {
            "@odata.type": "#microsoft.graph.mobileAppDependency",
            "targetId": dependency["id"],
            "dependencyType": "autoInstall",
        }
    ]
    new_links = {item["@odata.type"] for item in intune.relationships[outcome["app_id"]]}
    assert new_links == {appmodel.SUPERSEDENCE, "#microsoft.graph.mobileAppDependency"}
    assert "step.cleanup" in seen


def test_the_oldest_version_drops_its_own_dependency_before_it_is_deleted(
    intune, graph, store, package
):
    """Intune deletes no app that still has links: the oldest one kept its dependency."""
    dependency = intune.add_app(displayName="Runtime")
    depends = {
        "@odata.type": "#microsoft.graph.mobileAppDependency",
        "targetId": dependency["id"],
        "dependencyType": "autoInstall",
    }
    oldest = existing_app(intune, "0.9", "{AAAAAAAA-0000-0000-0000-000000000000}")
    intune.relationships[oldest["id"]] = [depends]
    current = existing_app(intune)
    intune.relationships[current["id"]] = [
        {
            "@odata.type": appmodel.SUPERSEDENCE,
            "targetId": oldest["id"],
            "supersedenceType": "update",
        },
        depends,
    ]
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="none", cleanup_old=True)
    seen, step, progress = steps()

    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress, reviewed={oldest["id"]}
    )

    assert outcome["cleanup_failed"] == []
    assert [item["id"] for item in outcome["removed"]] == [oldest["id"]]
    assert oldest["id"] not in intune.apps
    assert dependency["id"] in intune.apps


def test_cleanup_can_be_declined(intune, graph, store, package):
    oldest = existing_app(intune, "0.9", "{AAAAAAAA-0000-0000-0000-000000000000}")
    current = existing_app(intune)
    intune.relationships[current["id"]] = [
        {
            "@odata.type": appmodel.SUPERSEDENCE,
            "targetId": oldest["id"],
            "supersedenceType": "update",
        }
    ]
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="none", cleanup_old=False)
    seen, step, progress = steps()
    publish.publish_supersede(graph, store, package, analysis, form, current, step, progress)
    assert oldest["id"] in intune.apps


def test_inplace_update_keeps_the_same_app_and_assignments(intune, graph, package):
    current = existing_app(intune)
    intune.assignments[current["id"]] = [
        {
            "id": "x",
            "intent": "required",
            "target": {"@odata.type": "#microsoft.graph.allDevicesAssignmentTarget"},
        }
    ]
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    seen, step, progress = steps()
    outcome = publish.publish_inplace(graph, package, analysis, form, current, step, progress)
    assert outcome["app_id"] == current["id"] and len(intune.apps) == 1
    app = intune.apps[current["id"]]
    assert app["committedContentVersion"] == "1"
    assert app["displayVersion"] == "2.0" and app["setupFilePath"] == "app-2.0.msi"
    assert len(intune.assignments[current["id"]]) == 1
    assert ("POST", f"/{current['id']}/assign") not in intune.calls


def test_incomplete_form_is_refused_before_anything_is_sent(intune, graph, store, package):
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, None)
    form["uninstall_command"] = ""
    seen, step, progress = steps()
    with pytest.raises(appmodel.FormError):
        publish.publish_new(graph, store, package, analysis, form, step, progress)
    assert intune.calls == []


# --------------------------------------------------------------------------- install context


def user_context():
    return {"runAsAccount": "user", "deviceRestartBehavior": "suppress", "maxRunTimeInMinutes": 90}


def test_new_app_is_created_in_the_chosen_install_context(intune, graph, store, package):
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, None)
    form["run_as"] = "user"
    seen, step, progress = steps()
    outcome = publish.publish_new(graph, store, package, analysis, form, step, progress)
    assert intune.apps[outcome["app_id"]]["installExperience"]["runAsAccount"] == "user"


def test_supersede_keeps_the_install_context_of_the_current_app(intune, graph, store, package):
    current = existing_app(intune, installExperience=user_context())
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    assert form["run_as"] == "user"
    form.update(mode="supersede", rollout="none")
    seen, step, progress = steps()
    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress
    )
    assert intune.apps[outcome["app_id"]]["installExperience"] == user_context()


def test_supersede_can_change_the_install_context(intune, graph, store, package):
    current = existing_app(intune, installExperience=user_context())
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="none", run_as="system")
    seen, step, progress = steps()
    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress
    )
    assert intune.apps[outcome["app_id"]]["installExperience"] == {
        **user_context(),
        "runAsAccount": "system",
    }
    assert intune.apps[current["id"]]["installExperience"] == user_context()


def test_inplace_update_leaves_the_install_context_alone(intune, graph, package):
    current = existing_app(intune, installExperience=user_context())
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    seen, step, progress = steps()
    publish.publish_inplace(graph, package, analysis, form, current, step, progress)
    assert intune.patches and all("installExperience" not in patch for patch in intune.patches)
    assert intune.apps[current["id"]]["installExperience"] == user_context()


def test_inplace_update_can_change_the_install_context(intune, graph, package):
    current = existing_app(intune, installExperience=user_context())
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form["run_as"] = "system"
    seen, step, progress = steps()
    publish.publish_inplace(graph, package, analysis, form, current, step, progress)
    assert intune.apps[current["id"]]["installExperience"] == {
        **user_context(),
        "runAsAccount": "system",
    }


# --------------------------------------------------------------------------- notifications


def notifications_of(intune, app_id):
    return {
        appmodel.target_key(item["target"]): (item.get("settings") or {}).get("notifications")
        for item in intune.assignments[app_id]
    }


def pilot_and_prod():
    return {
        "pilot": {"intent": "required", "targets": [{"type": "group", "id": GROUP_PILOT}]},
        "prod": {"intent": "required", "targets": [{"type": "group", "id": GROUP_PROD}]},
    }


def test_notifications_are_shown_by_default(intune, graph, store, package):
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, None)
    form.update(rollout="prod", **pilot_and_prod())
    seen, step, progress = steps()
    outcome = publish.publish_new(graph, store, package, analysis, form, step, progress)
    assert notifications_of(intune, outcome["app_id"]) == {
        GROUP_PILOT: "showAll",
        GROUP_PROD: "showAll",
    }
    assert store.get(outcome["app_id"])["notifications"] == "showAll"


def test_new_app_assignments_use_the_chosen_notifications(intune, graph, store, package):
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, None)
    form.update(rollout="pilot", notifications="hideAll", **pilot_and_prod())
    seen, step, progress = steps()
    outcome = publish.publish_new(graph, store, package, analysis, form, step, progress)
    app_id = outcome["app_id"]
    assert notifications_of(intune, app_id) == {GROUP_PILOT: "hideAll"}
    assert store.get(app_id)["notifications"] == "hideAll"

    # Going to production adds the production groups with the same setting.
    publish.promote(graph, store, app_id)
    assert notifications_of(intune, app_id) == {GROUP_PILOT: "hideAll", GROUP_PROD: "hideAll"}


def test_notifications_follow_the_app_to_its_next_version(intune, graph, store, package):
    current = existing_app(intune)
    store.set(current["id"], "App", **pilot_and_prod(), notifications="showReboot")
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="pilot")
    seen, step, progress = steps()
    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress
    )
    new_id = outcome["app_id"]
    assert notifications_of(intune, new_id) == {GROUP_PILOT: "showReboot"}
    assert store.get(new_id)["notifications"] == "showReboot"
    publish.promote(graph, store, new_id)
    assert notifications_of(intune, new_id) == {
        GROUP_PILOT: "showReboot",
        GROUP_PROD: "showReboot",
    }


def test_supersede_can_change_the_notifications(intune, graph, store, package):
    current = existing_app(intune)
    store.set(current["id"], "App", **pilot_and_prod(), notifications="showReboot")
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="prod", notifications="hideAll")
    seen, step, progress = steps()
    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress
    )
    new_id = outcome["app_id"]
    assert notifications_of(intune, new_id) == {GROUP_PILOT: "hideAll", GROUP_PROD: "hideAll"}
    assert store.get(new_id)["notifications"] == "hideAll"


def test_supersede_remembers_notifications_for_an_app_without_groups(intune, graph, store, package):
    current = existing_app(intune)
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="none", notifications="hideAll")
    seen, step, progress = steps()
    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress
    )
    assert store.get(outcome["app_id"])["notifications"] == "hideAll"


def test_assignments_copied_from_the_previous_version_keep_their_own_settings(
    intune, graph, store, package
):
    # No production group configured: the assignments of the previous version are
    # reused as they are, whatever someone set on them in the Intune portal.
    current = existing_app(intune)
    copied = appmodel.assignment_for({"type": "group", "id": GROUP_PROD}, "required", "showReboot")
    intune.assignments[current["id"]] = [{"id": "x", **copied}]
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="prod", notifications="hideAll")
    seen, step, progress = steps()
    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress
    )
    assert notifications_of(intune, outcome["app_id"]) == {GROUP_PROD: "showReboot"}


@pytest.mark.parametrize("mode", ["new", "supersede"])
def test_unknown_notifications_are_refused_before_anything_is_sent(
    intune, graph, store, package, mode
):
    analysis = msi_analysis()
    current = existing_app(intune) if mode == "supersede" else None
    form = appmodel.propose_form(analysis, current)
    form.update(rollout="none", notifications="quiet")
    seen, step, progress = steps()
    with pytest.raises(StoreError, match="error.bad_notifications"):
        if current:
            publish.publish_supersede(
                graph, store, package, analysis, form, current, step, progress
            )
        else:
            publish.publish_new(graph, store, package, analysis, form, step, progress)
    assert intune.calls == []


def test_badly_formed_group_is_refused_before_the_app_is_created(intune, graph, store, package):
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, None)
    form.update(rollout="pilot", pilot={"targets": [{"type": "group", "id": "nope"}]})
    seen, step, progress = steps()
    with pytest.raises(StoreError, match="error.bad_group_id"):
        publish.publish_new(graph, store, package, analysis, form, step, progress)
    assert intune.calls == []


# --------------------------------------------------------------------------- advanced settings


def tuned(intune):
    """An app on which someone set every advanced setting, in the portal or with the tool."""
    return existing_app(
        intune,
        minimumFreeDiskSpaceInMB=500,
        minimumMemoryInMB=4096,
        minimumNumberOfProcessors=2,
        minimumCpuSpeedInMHz=1800,
        minimumSupportedWindowsRelease="21H1",
        allowAvailableUninstall=True,
        installExperience=user_context(),
    )


TUNED = {
    "minimumFreeDiskSpaceInMB": 500,
    "minimumMemoryInMB": 4096,
    "minimumNumberOfProcessors": 2,
    "minimumCpuSpeedInMHz": 1800,
    "minimumSupportedWindowsRelease": "21H1",
    "allowAvailableUninstall": True,
    "installExperience": user_context(),
}


def settings_of(app):
    return {key: app.get(key) for key in TUNED}


def test_new_app_without_advanced_settings_is_created_as_before(intune, graph, store, package):
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, None)
    seen, step, progress = steps()
    outcome = publish.publish_new(graph, store, package, analysis, form, step, progress)
    assert settings_of(intune.apps[outcome["app_id"]]) == {
        "minimumFreeDiskSpaceInMB": None,
        "minimumMemoryInMB": None,
        "minimumNumberOfProcessors": None,
        "minimumCpuSpeedInMHz": None,
        "minimumSupportedWindowsRelease": "1607",
        "allowAvailableUninstall": None,
        "installExperience": {
            "runAsAccount": "system",
            "deviceRestartBehavior": "basedOnReturnCode",
        },
    }


def test_new_app_is_created_with_its_advanced_settings(intune, graph, store, package):
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, None)
    form["advanced"].update(
        disk_space_mb="500",
        memory_mb="4096",
        processors="2",
        cpu_speed_mhz="1800",
        windows_release="21H1",
        restart_behavior="suppress",
        max_run_time="90",
        allow_uninstall=True,
    )
    form["run_as"] = "user"
    seen, step, progress = steps()
    outcome = publish.publish_new(graph, store, package, analysis, form, step, progress)
    assert settings_of(intune.apps[outcome["app_id"]]) == TUNED


def test_supersede_carries_the_advanced_settings_to_the_new_version(intune, graph, store, package):
    current = tuned(intune)
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="none")
    seen, step, progress = steps()
    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress
    )
    assert settings_of(intune.apps[outcome["app_id"]]) == TUNED


def test_supersede_applies_the_modified_advanced_settings_to_the_new_version_only(
    intune, graph, store, package
):
    current = tuned(intune)
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="none")
    form["advanced"].update(memory_mb="8192", processors="", restart_behavior="force")
    seen, step, progress = steps()
    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress
    )
    assert settings_of(intune.apps[outcome["app_id"]]) == {
        **TUNED,
        "minimumMemoryInMB": 8192,
        "minimumNumberOfProcessors": None,
        "installExperience": {**user_context(), "deviceRestartBehavior": "force"},
    }
    assert settings_of(intune.apps[current["id"]]) == TUNED


def test_inplace_update_sends_no_advanced_setting_when_none_was_modified(intune, graph, package):
    current = tuned(intune)
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    seen, step, progress = steps()
    publish.publish_inplace(graph, package, analysis, form, current, step, progress)
    assert intune.patches and all(not set(TUNED) & set(patch) for patch in intune.patches)
    assert settings_of(intune.apps[current["id"]]) == TUNED


def test_inplace_update_applies_the_modified_advanced_settings(intune, graph, package):
    current = tuned(intune)
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form["advanced"].update(disk_space_mb="2000", allow_uninstall=False, max_run_time="45")
    seen, step, progress = steps()
    publish.publish_inplace(graph, package, analysis, form, current, step, progress)
    assert settings_of(intune.apps[current["id"]]) == {
        **TUNED,
        "minimumFreeDiskSpaceInMB": 2000,
        "allowAvailableUninstall": False,
        "installExperience": {**user_context(), "maxRunTimeInMinutes": 45},
    }
    sent = set().union(*intune.patches) & set(TUNED)
    assert sent == {"minimumFreeDiskSpaceInMB", "allowAvailableUninstall", "installExperience"}


@pytest.mark.parametrize("mode", ["new", "supersede", "inplace"])
def test_invalid_advanced_setting_is_refused_before_anything_is_sent(
    intune, graph, store, package, mode
):
    analysis = msi_analysis()
    current = None if mode == "new" else tuned(intune)
    form = appmodel.propose_form(analysis, current)
    form["advanced"]["memory_mb"] = "-4"
    seen, step, progress = steps()
    with pytest.raises(appmodel.FormError, match="error.advanced_number"):
        if mode == "new":
            publish.publish_new(graph, store, package, analysis, form, step, progress)
        elif mode == "supersede":
            publish.publish_supersede(
                graph, store, package, analysis, form, current, step, progress
            )
        else:
            publish.publish_inplace(graph, package, analysis, form, current, step, progress)
    assert intune.calls == []


def test_apply_assigns_the_saved_pilot_first(intune, graph, store):
    app = existing_app(intune)
    store.set(app["id"], "App", **pilot_and_prod(), notifications="hideAll")
    assert intune.assignments[app["id"]] == []

    publish.apply_groups(graph, store, app["id"])

    # Pilot phase: production waits for Go to production.
    assert notifications_of(intune, app["id"]) == {GROUP_PILOT: "hideAll"}
    publish.promote(graph, store, app["id"])
    assert notifications_of(intune, app["id"]) == {GROUP_PILOT: "hideAll", GROUP_PROD: "hideAll"}


def install(target: dict, intent: str = "required") -> dict:
    return appmodel.assignment_for(target, intent, "showAll")


def test_apply_makes_intune_match_the_saved_groups(intune, graph, store):
    app = existing_app(intune)
    graph.assign(
        app["id"],
        [
            install({"type": "group", "id": GROUP_PILOT}),
            install({"type": "group", "id": GROUP_PROD}),
            install({"type": "allUsers"}, "available"),
            *appmodel.uninstall_assignments([{"type": "group", "id": GROUP_OTHER}]),
        ],
    )
    # Production is dropped, the pilot becomes "available".
    store.set(
        app["id"],
        "App",
        {"intent": "available", "targets": [{"type": "group", "id": GROUP_PILOT}]},
        None,
    )

    publish.apply_groups(graph, store, app["id"])

    now = {appmodel.target_key(a["target"]): a["intent"] for a in intune.assignments[app["id"]]}
    assert now == {GROUP_PILOT: "available", GROUP_OTHER: "uninstall"}  # removals are kept


def test_apply_with_every_group_removed_clears_the_install_assignments(intune, graph, store):
    app = existing_app(intune)
    graph.assign(app["id"], [install({"type": "allDevices"})])
    store.set(app["id"], "App", None, None)

    publish.apply_groups(graph, store, app["id"])

    assert intune.assignments[app["id"]] == []


def test_apply_keeps_what_the_previous_version_had_when_production_is_empty(intune, graph, store):
    old = existing_app(intune, "0.9")
    graph.assign(old["id"], [install({"type": "allDevices"})])
    app = existing_app(intune)
    intune.relationships[app["id"]] = [
        {"@odata.type": appmodel.SUPERSEDENCE, "targetId": old["id"], "targetType": "child"}
    ]
    graph.assign(app["id"], [install({"type": "allDevices"})])
    store.set(app["id"], "App", None, None)
    intune.calls.clear()

    with pytest.raises(appmodel.FormError, match="error.nothing_to_apply"):
        publish.apply_groups(graph, store, app["id"])
    assert [call for call in intune.calls if call[0] != "GET"] == []


def test_apply_on_an_app_the_tool_does_not_manage_sends_nothing(intune, graph, store):
    app = existing_app(intune)
    graph.assign(app["id"], [install({"type": "allDevices"})])
    intune.calls.clear()

    with pytest.raises(appmodel.FormError, match="error.nothing_to_apply"):
        publish.apply_groups(graph, store, app["id"])
    assert len(intune.assignments[app["id"]]) == 1


# ------------------------------------------- a failure once the application is in Intune


def test_a_new_app_whose_assignment_fails_is_published_with_the_step_left_to_do(
    intune, graph, store, package
):
    """Raising here would send the job back to the review: a second click made a second app."""
    intune.fail_assign = True
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, None)
    form.update(
        rollout="pilot",
        pilot={"intent": "required", "targets": [{"type": "group", "id": GROUP_PILOT}]},
    )
    seen, step, progress = steps()

    outcome = publish.publish_new(graph, store, package, analysis, form, step, progress)

    assert list(intune.apps) == [outcome["app_id"]]
    assert intune.apps[outcome["app_id"]]["committedContentVersion"] == "1"
    assert outcome["unfinished"]["step"] == "step.assign"
    assert outcome["unfinished"]["code"] == "error.graph"
    # The groups are saved: Apply to Intune on its page finishes the job.
    assert store.has(outcome["app_id"])


def test_a_new_app_whose_groups_cannot_be_saved_is_published_with_the_step_left_to_do(
    intune, graph, store, package, monkeypatch
):
    def refuse(*args, **kwargs):
        raise StoreError("error.config_not_writable")

    monkeypatch.setattr(store, "set", refuse)
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, None)
    seen, step, progress = steps()

    outcome = publish.publish_new(graph, store, package, analysis, form, step, progress)

    assert outcome["app_id"] in intune.apps
    assert outcome["unfinished"]["step"] == "step.groups"
    assert outcome["unfinished"]["code"] == "error.config_not_writable"


def test_a_new_version_whose_assignment_fails_keeps_the_older_ones_and_says_so(
    intune, graph, store, package
):
    oldest = existing_app(intune, "0.9", "{AAAAAAAA-0000-0000-0000-000000000000}")
    current = existing_app(intune)
    intune.relationships[current["id"]] = [
        {
            "@odata.type": appmodel.SUPERSEDENCE,
            "targetId": oldest["id"],
            "supersedenceType": "update",
        }
    ]
    store.set(current["id"], "App", {"targets": [{"type": "allDevices"}]}, None)
    intune.fail_assign = True
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="pilot", cleanup_old=True)
    seen, step, progress = steps()

    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress, reviewed={oldest["id"]}
    )

    new_id = outcome["app_id"]
    assert outcome["unfinished"]["step"] == "step.assign"
    # It supersedes the current version, the groups followed it, nothing was deleted.
    assert intune.relationships[new_id][-1]["targetId"] == current["id"]
    assert store.has(new_id) and not store.has(current["id"])
    assert oldest["id"] in intune.apps and outcome["removed"] == []


# ------------------------------------------- cleaning up the oldest version


def test_an_old_version_another_app_needs_is_kept_with_its_supersedence(
    intune, graph, store, package
):
    oldest = existing_app(intune, "0.9", "{AAAAAAAA-0000-0000-0000-000000000000}")
    current = existing_app(intune)
    link = {
        "@odata.type": appmodel.SUPERSEDENCE,
        "targetId": oldest["id"],
        "supersedenceType": "update",
    }
    intune.relationships[current["id"]] = [link]
    other = intune.add_app(displayName="Plugin")
    intune.relationships[other["id"]] = [
        {
            "@odata.type": "#microsoft.graph.mobileAppDependency",
            "targetId": oldest["id"],
            "dependencyType": "autoInstall",
        }
    ]
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="none", cleanup_old=True)
    seen, step, progress = steps()

    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress, reviewed={oldest["id"]}
    )

    assert oldest["id"] in intune.apps
    assert [item["id"] for item in outcome["cleanup_failed"]] == [oldest["id"]]
    # The application that needs it is named.
    assert outcome["cleanup_failed"][0]["error"] == "error.app_needed_by"
    assert outcome["cleanup_failed"][0]["detail"] == "Plugin"
    assert outcome["removed"] == []
    # Not deleted, still superseded by the version it was: its link is not lost.
    assert intune.relationships[current["id"]] == [link]


def test_an_old_version_whose_identifier_is_not_one_is_left_alone(intune, graph, store, package):
    """An identifier read from Graph goes back into a Graph URL only once checked."""
    intune.apps["bad id"] = {**existing_app(intune, "0.8"), "id": "bad id"}
    intune.relationships["bad id"] = []
    current = existing_app(intune)
    intune.relationships[current["id"]] = [
        {"@odata.type": appmodel.SUPERSEDENCE, "targetId": "bad id", "supersedenceType": "update"}
    ]
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="none", cleanup_old=True)
    seen, step, progress = steps()

    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress, reviewed={"bad id"}
    )

    assert "bad id" in intune.apps
    assert [item["id"] for item in outcome["cleanup_failed"]] == ["bad id"]
    assert not any("bad id" in path for _, path in intune.calls)


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        ("removal", "error.app_is_removal"),
        ("update", "error.app_is_update"),
        ("stored removal", "error.app_is_removal"),
        ("stored update", "error.app_is_update"),
    ],
)
def test_an_old_version_that_is_the_application_of_a_rule_is_left_to_its_rule(
    intune, graph, store, package, tmp_path, kind, code
):
    """Linked by hand in the portal to the application of a rule: its rule ends it."""
    from iafd import removal, updaterule
    from iafd.store import RemovalStore, UpdateStore

    oldest, current, link, analysis, form = supersede_with_oldest(intune, store, package)
    removals = RemovalStore(tmp_path / "config")
    updates = UpdateStore(tmp_path / "config")
    if kind == "removal":
        intune.apps[oldest["id"]].update(displayName="Removal - App", publisher=removal.PUBLISHER)
    elif kind == "update":
        intune.apps[oldest["id"]].update(
            displayName="Update - App.App (machine)", publisher=updaterule.PUBLISHER
        )
    else:
        # Renamed in the portal: only the stored rule says whose it is.
        rules = removals if kind == "stored removal" else updates
        rules.save({"id": oldest["id"], "app_id": oldest["id"], "label": "App"})
    seen, step, progress = steps()
    # Without the stores, the name alone tells.
    stores = {"removals": removals, "updates": updates} if kind.startswith("stored") else {}

    # Shown at the review: the cleanup would delete it, were it not the application of a rule.
    outcome = publish.publish_supersede(
        graph,
        store,
        package,
        analysis,
        form,
        current,
        step,
        progress,
        **stores,
        reviewed=[oldest["id"]],
    )

    assert oldest["id"] in intune.apps
    assert [item["id"] for item in outcome["cleanup_failed"]] == [oldest["id"]]
    assert outcome["cleanup_failed"][0]["error"] == code
    assert outcome["removed"] == []
    # Still superseded by the version it was: its link is not lost.
    assert intune.relationships[current["id"]] == [link]


# ------------------------------------------- a removal rule and its record


def test_a_removal_rule_whose_record_cannot_be_saved_leaves_nothing_in_intune(
    intune, graph, tmp_path, monkeypatch
):
    """A rule assigned in Intune without its record here would remove software unseen."""
    from iafd.store import RemovalStore

    removals = RemovalStore(tmp_path / "config")

    def refuse(rule):
        raise StoreError("error.config_not_writable")

    monkeypatch.setattr(removals, "save", refuse)
    seen, step, progress = steps()

    with pytest.raises(StoreError):
        publish.publish_removal(
            graph,
            removals,
            {"names": ["Zoom Workplace"]},
            [{"type": "allDevices"}],
            False,
            "admin@example.test",
            tmp_path / "work",
            tmp_path / "config",
            step,
            progress,
        )

    assert intune.apps == {}


def removal_rule(graph, tmp_path):
    from iafd.store import RemovalStore

    removals = RemovalStore(tmp_path / "config")
    seen, step, progress = steps()
    rule = publish.publish_removal(
        graph,
        removals,
        {"names": ["Zoom Workplace"]},
        [{"type": "allDevices"}],
        False,
        "admin@example.test",
        tmp_path / "work",
        tmp_path / "config",
        step,
        progress,
    )
    return removals, rule


def change_removal(graph, removals, rule, tmp_path):
    seen, step, progress = steps()
    return publish.update_removal(
        graph,
        removals,
        rule,
        {"names": ["Zoom Workplace"], "timeout_seconds": 900},
        tmp_path / "work2",
        tmp_path / "config",
        step,
        progress,
    )


def test_a_removal_rule_changed_meanwhile_is_not_overwritten(intune, graph, tmp_path):
    from iafd.removal import RemovalError

    removals, rule = removal_rule(graph, tmp_path)
    other = removals.save({**rule, "targets": [], "changed_at": "2026-12-02T10:00:00Z"})

    with pytest.raises(RemovalError, match="error.removal_rule_changed"):
        change_removal(graph, removals, rule, tmp_path)

    assert removals.get(rule["id"]) == other
    assert change_removal(graph, removals, other, tmp_path)["config"]["timeout_seconds"] == 900


def test_a_removal_rule_ended_meanwhile_is_not_brought_back(intune, graph, tmp_path):
    from iafd.removal import RemovalError

    removals, rule = removal_rule(graph, tmp_path)
    assert removals.end(rule["id"], {"id": rule["id"]})

    with pytest.raises(RemovalError, match="error.removal_rule_changed"):
        change_removal(graph, removals, rule, tmp_path)

    assert removals.get(rule["id"]) is None


def supersede_with_oldest(intune, store, package, **form_changes):
    oldest = existing_app(intune, "0.9", "{AAAAAAAA-0000-0000-0000-000000000000}")
    current = existing_app(intune)
    link = {
        "@odata.type": appmodel.SUPERSEDENCE,
        "targetId": oldest["id"],
        "supersedenceType": "update",
    }
    intune.relationships[current["id"]] = [link]
    analysis = msi_analysis()
    form = appmodel.propose_form(analysis, current)
    form.update(mode="supersede", rollout="none", cleanup_old=True, **form_changes)
    return oldest, current, link, analysis, form


def test_without_the_list_of_the_review_no_old_version_is_deleted(intune, graph, store, package):
    oldest, current, link, analysis, form = supersede_with_oldest(intune, store, package)
    seen, step, progress = steps()

    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress
    )

    assert oldest["id"] in intune.apps and outcome["removed"] == []
    assert intune.relationships[current["id"]] == [link]


def test_an_old_version_not_shown_at_the_review_is_kept_superseded(intune, graph, store, package):
    oldest, current, link, analysis, form = supersede_with_oldest(intune, store, package)
    later = existing_app(intune, "0.8", "{AAAAAAAA-0000-0000-0000-00000000000F}")
    later_link = {**link, "targetId": later["id"]}
    intune.relationships[current["id"]] = [link, later_link]
    seen, step, progress = steps()

    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress, reviewed={oldest["id"]}
    )

    assert [item["id"] for item in outcome["removed"]] == [oldest["id"]]
    assert later["id"] in intune.apps
    assert intune.relationships[current["id"]] == [later_link]
    # Said, so the end screen can name it: the chain of versions grows by one.
    assert outcome["kept_not_reviewed"] == [
        {"id": later["id"], "name": "App 0.8", "version": "0.8"}
    ]


def test_an_old_version_intune_refuses_to_delete_keeps_its_supersedence(
    intune, graph, store, package
):
    oldest, current, link, analysis, form = supersede_with_oldest(intune, store, package)
    intune.refuse_app_delete = True
    seen, step, progress = steps()

    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress, reviewed={oldest["id"]}
    )

    assert oldest["id"] in intune.apps
    assert [item["id"] for item in outcome["cleanup_failed"]] == [oldest["id"]]
    assert intune.relationships[current["id"]] == [link]


def test_when_the_current_version_cannot_be_unlinked_nothing_is_deleted(
    intune, graph, store, package
):
    oldest, current, link, analysis, form = supersede_with_oldest(intune, store, package)
    intune.refuse_relationship_update_for = {current["id"]}
    seen, step, progress = steps()

    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress, reviewed={oldest["id"]}
    )

    assert oldest["id"] in intune.apps
    assert [item["id"] for item in outcome["cleanup_failed"]] == [oldest["id"]]
    assert outcome["removed"] == []


def test_a_new_version_whose_groups_cannot_follow_it_says_so_and_deletes_nothing(
    intune, graph, store, package, monkeypatch
):
    oldest, current, link, analysis, form = supersede_with_oldest(intune, store, package)

    def refuse(*args, **kwargs):
        raise StoreError("error.config_not_writable")

    monkeypatch.setattr(store, "move", refuse)
    seen, step, progress = steps()

    outcome = publish.publish_supersede(
        graph, store, package, analysis, form, current, step, progress, reviewed={oldest["id"]}
    )

    assert outcome["unfinished"]["step"] == "step.groups"
    assert oldest["id"] in intune.apps and outcome["removed"] == []


# ------------------------------------------- removing the older version first


def publish_in_mode(mode, graph, store, package, analysis, form, current, config_dir):
    seen, step, progress = steps()
    if mode == "new":
        return publish.publish_new(
            graph, store, package, analysis, form, step, progress, config_dir=config_dir
        )
    if mode == "supersede":
        return publish.publish_supersede(
            graph, store, package, analysis, form, current, step, progress, config_dir=config_dir
        )
    return publish.publish_inplace(
        graph, package, analysis, form, current, step, progress, config_dir=config_dir
    )


@pytest.mark.parametrize("mode", ["new", "supersede", "inplace"])
def test_removing_protected_software_first_is_refused_whoever_publishes(
    intune, graph, store, package, tmp_path, mode
):
    """The wrapper uninstalls before it installs: the protected list holds here too."""
    from iafd import removal

    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "protected.txt").write_text("Contoso ERP\n", "utf-8")
    current = existing_app(intune) if mode != "new" else None
    analysis = msi_analysis()
    # Built-in entries hold even without the folder; the added ones come from it.
    for name, folder in (("Microsoft Defender", None), ("Contoso ERP", config_dir)):
        form = appmodel.propose_form(analysis, current)
        form.update(
            mode=mode,
            rollout="none",
            replace={"enabled": True, "names": [name], "mode": "reinstall"},
        )
        calls = len(intune.calls)
        with pytest.raises(removal.RemovalError, match="error.removal_protected"):
            publish_in_mode(mode, graph, store, package, analysis, form, current, folder)
        assert len(intune.calls) == calls  # refused before anything is sent to Intune
