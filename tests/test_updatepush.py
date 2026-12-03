"""Pushing a winget update to picked devices, against the fake tenant."""

import pytest

from iafd import updatepush, updaterule
from iafd.auth import AuthError
from iafd.devicegroups import ObjectIds
from iafd.graph import Graph, GraphError
from iafd.store import UpdateStore

from .fake_intune import BASE, FakeIntune


def make(token=lambda: "test-token"):
    intune = FakeIntune()
    graph = Graph(token, BASE, transport=intune.transport(), sleep=lambda _: None)
    return intune, graph


def devices(intune, count, start=1):
    return tuple(
        intune.add_device(f"PC-{n}", f"u{n}@x.test", []) for n in range(start, start + count)
    )


def item(found, package_id="Git.Git", scope="machine", target="2.47.1", name="Git", ceiling=None):
    return updatepush.PushItem(package_id, scope, target, name, tuple(found), ceiling)


def push(graph, store, tmp_path, pushed, user="admin@x.test"):
    return updatepush.push_package(
        graph,
        store,
        pushed,
        user,
        tmp_path / "work",
        ObjectIds(graph),
        lambda _: None,
        lambda *_: None,
    )


def push_all(graph, store, tmp_path, items, seen=None):
    def on_result(results):
        if seen is not None:
            seen.append(results)

    return updatepush.push_all(
        graph,
        store,
        items,
        "admin@x.test",
        tmp_path / "work",
        on_result,
        lambda _: None,
        lambda *_: None,
    )


def update_apps(intune):
    return [app for app in intune.apps.values() if app["displayName"].startswith("Update - ")]


def content_posts(intune):
    return [
        call for call in intune.calls if call[0] == "POST" and call[1].endswith("/contentVersions")
    ]


def test_push_creates_app_group_assignment(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    result = push(graph, store, tmp_path, item(found))
    [app] = update_apps(intune)
    assert app["displayName"] == "Update - Git.Git (machine)"
    assert app["installExperience"]["runAsAccount"] == "system"
    assert result == {"rule_id": app["id"], "extended": False, "added": 2, "missing": []}
    [assignment] = intune.assignments[app["id"]]
    assert assignment["intent"] == "required"
    group = intune.groups[assignment["target"]["groupId"]]
    assert group["members"] == {"obj-dev-1", "obj-dev-2"}
    assert group["nickname"].startswith("iafd-update-git-git-")
    rule = store.get(app["id"])
    assert rule["app_id"] == app["id"] and rule["package_id"] == "Git.Git"
    assert rule["scope"] == "machine" and rule["target"] == "2.47.1" and rule["name"] == "Git"
    assert rule["devices"] == [{"id": "dev-1", "name": "PC-1"}, {"id": "dev-2", "name": "PC-2"}]
    assert rule["device_group"]["id"] == assignment["target"]["groupId"]
    assert rule["created_by"] == "admin@x.test" and rule["created_at"]
    assert "extended_at" not in rule
    # The fake reports every device of the group as waiting for the update.
    states = {s["deviceId"]: s["installState"] for s in graph.device_statuses(app["id"])}
    assert states == {"dev-1": "pendingInstall", "dev-2": "pendingInstall"}


def test_device_statuses_follow_update_results(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    rule_id = push(graph, store, tmp_path, item(found))["rule_id"]
    intune.update_results[rule_id] = {"dev-1": "installed", "dev-2": "failed"}
    statuses = {s["deviceId"]: s for s in graph.device_statuses(rule_id)}
    assert statuses["dev-1"]["installState"] == "installed"
    assert statuses["dev-1"]["errorCode"] == 0
    assert statuses["dev-2"]["installState"] == "failed"
    assert statuses["dev-2"]["errorCode"] != 0


def test_device_without_entra_object_is_missing(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    intune.unregistered.add("dev-2")
    result = push(graph, store, tmp_path, item(found))
    assert result["missing"] == ["PC-2"] and result["added"] == 1
    assert store.get(result["rule_id"])["devices"] == [{"id": "dev-1", "name": "PC-1"}]


def test_second_push_extends_rule(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    first = devices(intune, 2)
    rule_id = push(graph, store, tmp_path, item(first))["rule_id"]
    third = devices(intune, 1, start=3)
    # Picked again: devices already in the rule are not added twice.
    result = push(graph, store, tmp_path, item(first + third, package_id="git.git"))
    assert result == {"rule_id": rule_id, "extended": True, "added": 1, "missing": []}
    assert len(update_apps(intune)) == 1
    rule = store.get(rule_id)
    group = intune.groups[rule["device_group"]["id"]]
    assert group["members"] == {"obj-dev-1", "obj-dev-2", "obj-dev-3"}
    assert [d["id"] for d in rule["devices"]] == ["dev-1", "dev-2", "dev-3"]
    assert rule["device_group"]["devices"] == rule["devices"]
    assert rule["extended_at"] and rule["target"] == "2.47.1"


def test_push_of_nothing_new_does_not_stamp_extension(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    rule_id = push(graph, store, tmp_path, item(found))["rule_id"]
    before = store.get(rule_id)
    result = push(graph, store, tmp_path, item(found, target="2.47.0"))
    assert result == {"rule_id": rule_id, "extended": True, "added": 0, "missing": []}
    assert store.get(rule_id) == before
    assert intune.patches[-1].get("committedContentVersion")  # no PATCH after the commit


def test_extend_with_higher_target_patches_detection(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    rule_id = push(graph, store, tmp_path, item(found))["rule_id"]
    uploads = len(content_posts(intune))
    push(graph, store, tmp_path, item(found, target="2.48.0", name="Git 2"))
    patch = intune.patches[-1]
    wanted = updaterule.content_patch(
        {"package_id": "Git.Git", "scope": "machine", "target": "2.48.0"}, "Git 2"
    )
    assert patch["rules"] == wanted["rules"] and patch["description"] == wanted["description"]
    assert patch["displayVersion"] == "2.48.0"
    assert "committedContentVersion" not in patch
    assert len(content_posts(intune)) == uploads  # nothing uploaded again
    rule = store.get(rule_id)
    assert rule["target"] == "2.48.0" and rule["config"]["target"] == "2.48.0"
    assert rule["extended_at"]


def test_uncorroborated_target_does_not_raise_a_rule(tmp_path):
    """A user-scope version that no second device reports adds the device, not the target."""
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    rule_id = push(graph, store, tmp_path, item(found, scope="user", target="2.0"))["rule_id"]
    patches = len(intune.patches)
    alone = devices(intune, 1, start=3)
    pushed = item(alone, scope="user", target="99999", ceiling="")
    result = push(graph, store, tmp_path, pushed)
    assert result == {"rule_id": rule_id, "extended": True, "added": 1, "missing": []}
    rule = store.get(rule_id)
    assert rule["target"] == "2.0" and rule["config"]["target"] == "2.0"
    assert [d["id"] for d in rule["devices"]] == ["dev-1", "dev-2", "dev-3"]
    assert len(intune.patches) == patches  # Detect and Requirement left as they were


def test_corroborated_user_scope_target_raises_a_rule(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    rule_id = push(graph, store, tmp_path, item(found, scope="user", target="2.0"))["rule_id"]
    push(graph, store, tmp_path, item(found, scope="user", target="2.1", ceiling="2.1"))
    assert store.get(rule_id)["target"] == "2.1"


def test_a_rule_above_what_two_devices_report_is_brought_down(tmp_path):
    """A rule started from one device's own report gets the version two devices back."""
    intune, graph = make()
    store = UpdateStore(tmp_path)
    first = devices(intune, 1)
    lone = item(first, scope="user", target="99999", ceiling="")
    rule_id = push(graph, store, tmp_path, lone)["rule_id"]
    more = devices(intune, 2, start=2)
    push(graph, store, tmp_path, item(more, scope="user", target="2.0", ceiling="2.1"))
    rule = store.get(rule_id)
    assert rule["target"] == "2.1" and rule["config"]["target"] == "2.1"
    assert intune.patches[-1]["displayVersion"] == "2.1"
    assert [d["id"] for d in rule["devices"]] == ["dev-1", "dev-2", "dev-3"]


def test_rule_whose_app_is_gone_is_ended_then_made_again(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    old = push(graph, store, tmp_path, item(found))["rule_id"]
    del intune.apps[old]
    result = push(graph, store, tmp_path, item(found))
    assert result["rule_id"] != old and result["extended"] is False
    [entry] = store.ended()
    assert entry["id"] == old and entry["reason"] == "app_gone"
    assert store.get(old) is None and store.get(result["rule_id"])


def test_failure_after_create_cleans_up(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    intune.fail_assign = True
    with pytest.raises(GraphError):
        push(graph, store, tmp_path, item(devices(intune, 2)))
    assert update_apps(intune) == []
    assert intune.groups == {}
    assert store.all() == [] and store.ended() == []


def test_a_failed_push_whose_app_cannot_be_deleted_keeps_its_rule(tmp_path):
    """Dropped here, its application (maybe assigned) would stay in Intune with nothing to
    end it: the rule stays, as a push that stopped half-way leaves it (no group, no device)."""
    intune, graph = make()
    store = UpdateStore(tmp_path)
    intune.fail_assign = True
    intune.refuse_app_delete = True
    with pytest.raises(GraphError):
        push(graph, store, tmp_path, item(devices(intune, 2)))
    [app] = update_apps(intune)
    rule = store.get(app["id"])
    assert rule is not None and rule["device_group"] is None and rule["devices"] == []
    assert intune.groups == {}

    intune.fail_assign = intune.refuse_app_delete = False
    entry = updatepush.finish_update(graph, store, rule, "boss@x.test", "manual")
    assert entry is not None
    assert update_apps(intune) == [] and store.all() == []


def test_a_later_push_completes_a_kept_rule(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    intune.fail_assign = intune.refuse_app_delete = True
    with pytest.raises(GraphError):
        push(graph, store, tmp_path, item(found))
    intune.fail_assign = intune.refuse_app_delete = False

    result = push(graph, store, tmp_path, item(found))

    [app] = update_apps(intune)
    assert result == {"rule_id": app["id"], "extended": True, "added": 2, "missing": []}
    [assignment] = intune.assignments[app["id"]]
    assert assignment["target"]["groupId"] == store.get(app["id"])["device_group"]["id"]


def test_a_failed_push_before_its_rule_was_saved_leaves_no_record(tmp_path, caplog):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    intune.fail_commit = True
    intune.refuse_app_delete = True
    with pytest.raises(GraphError):
        push(graph, store, tmp_path, item(devices(intune, 2)))
    [app] = update_apps(intune)
    assert intune.assignments.get(app["id"]) in (None, [])
    assert store.all() == []
    assert app["id"] in caplog.text


def test_failure_during_extension_keeps_rule(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    rule_id = push(graph, store, tmp_path, item(found))["rule_id"]
    intune.refuse_app_patch = True
    third = devices(intune, 1, start=3)
    with pytest.raises(GraphError):
        push(graph, store, tmp_path, item(found + third, target="3.0.0"))
    rule = store.get(rule_id)
    # The device went in the group before the refused PATCH: it is recorded.
    assert [d["id"] for d in rule["devices"]] == ["dev-1", "dev-2", "dev-3"]
    assert rule["target"] == "2.47.1"
    assert rule_id in intune.apps


def test_one_failure_does_not_stop_others(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    seen = []
    results = push_all(
        graph,
        store,
        tmp_path,
        [item(found), item(found, package_id="bad id"), item(found, package_id="7zip.7zip")],
        seen,
    )
    assert [r["state"] for r in results] == ["done", "failed", "done"]
    assert results[1] == {
        "id": "bad id",
        "scope": "machine",
        "state": "failed",
        "error": {"code": "error.updates_bad_id", "detail": ""},
    }
    assert results[0]["rule_id"] and results[0]["missing"] == []
    assert [len(step) for step in seen] == [1, 2, 3]
    assert seen[-1] == results
    assert len(update_apps(intune)) == 2


def test_same_package_twice_in_one_push_makes_one_rule(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    first, second = devices(intune, 2)
    results = push_all(graph, store, tmp_path, [item([first]), item([second])])
    assert results[0]["rule_id"] == results[1]["rule_id"]
    assert len(update_apps(intune)) == 1
    assert len(store.get(results[0]["rule_id"])["devices"]) == 2


def test_auth_error_marks_rest_not_attempted(tmp_path):
    expired = []

    def token():
        if expired:
            raise AuthError("error.session_expired")
        return "test-token"

    intune, graph = make(token)
    store = UpdateStore(tmp_path)
    found = devices(intune, 1)
    items = [
        item(found),
        item(found, package_id="7zip.7zip"),
        item(found, package_id="Mozilla.Firefox"),
    ]
    results = updatepush.push_all(
        graph,
        store,
        items,
        "admin@x.test",
        tmp_path / "work",
        lambda _: expired.append(True),
        lambda _: None,
        lambda *_: None,
    )
    assert [r["state"] for r in results] == ["done", "failed", "not_attempted"]
    assert results[1]["error"] == {"code": "error.session_expired", "detail": ""}
    assert results[2] == {"id": "Mozilla.Firefox", "scope": "machine", "state": "not_attempted"}
    assert len(update_apps(intune)) == 1  # no half-made app


def test_finish_manual_moves_to_history(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    rule_id = push(graph, store, tmp_path, item(devices(intune, 2)))["rule_id"]
    rule = store.get(rule_id)
    entry = updatepush.finish_update(graph, store, rule, "boss@x.test", "manual")
    assert entry == {
        "id": rule_id,
        "package_id": "Git.Git",
        "scope": "machine",
        "name": "Git",
        "target": "2.47.1",
        "devices": 2,
        "created_at": rule["created_at"],
        "created_by": "admin@x.test",
        "ended_at": entry["ended_at"],
        "ended_by": "boss@x.test",
        "reason": "manual",
        "pending": 0,
        "group_left": "",
    }
    assert entry["ended_at"]
    assert rule_id not in intune.apps and intune.groups == {}
    assert store.get(rule_id) is None and store.ended() == [entry]
    # Already ended: nothing more.
    assert updatepush.finish_update(graph, store, rule, "boss@x.test", "manual") is None


def test_finish_refuses_unknown_reason(tmp_path):
    _, graph = make()
    with pytest.raises(ValueError):
        updatepush.finish_update(graph, UpdateStore(tmp_path), {"id": "x"}, "a", "bored")


def test_finish_refused_puts_assignment_back(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    rule_id = push(graph, store, tmp_path, item(devices(intune, 2)))["rule_id"]
    rule = store.get(rule_id)
    before = intune.assignments[rule_id]
    intune.refuse_app_delete = True
    with pytest.raises(GraphError) as caught:
        updatepush.finish_update(graph, store, rule, "boss@x.test", "manual")
    assert caught.value.status == 403
    [assignment] = intune.assignments[rule_id]
    assert assignment["intent"] == "required"
    assert assignment["target"] == before[0]["target"]
    assert store.get(rule_id) == rule and store.ended() == []
    assert rule["device_group"]["id"] in intune.groups


def test_finish_of_gone_app_still_ends_rule(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    rule_id = push(graph, store, tmp_path, item(devices(intune, 2)))["rule_id"]
    del intune.apps[rule_id]
    entry = updatepush.finish_update(
        graph, store, store.get(rule_id), "sweep@x.test", "expired", pending=2
    )
    assert entry["reason"] == "expired" and entry["pending"] == 2
    assert intune.groups == {}


def test_finish_keeps_rule_extended_since_it_was_judged(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    rule_id = push(graph, store, tmp_path, item(found))["rule_id"]
    judged = store.get(rule_id)
    push(graph, store, tmp_path, item(found + devices(intune, 1, start=3)))
    assert updatepush.finish_update(graph, store, judged, "sweep@x.test", "done") is None
    assert rule_id in intune.apps and judged["device_group"]["id"] in intune.groups
    assert len(store.get(rule_id)["devices"]) == 3 and store.ended() == []


def test_new_rule_without_any_entra_device_makes_nothing(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    intune.unregistered.update({"dev-1", "dev-2"})
    [result] = push_all(graph, store, tmp_path, [item(found)])
    assert result["state"] == "failed"
    assert result["error"] == {"code": "error.updates_no_device", "detail": ""}
    assert update_apps(intune) == [] and intune.groups == {}
    assert store.all() == []


def test_extending_a_rule_without_group_assigns_the_new_group(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    rule_id = push(graph, store, tmp_path, item(found))["rule_id"]
    # A push that stopped half-way: the rule has no group and the app no assignment.
    rule = store.get(rule_id)
    store.save({**rule, "devices": [], "device_group": None})
    intune.assignments[rule_id] = []
    result = push(graph, store, tmp_path, item(found))
    assert result["added"] == 2
    group_id = store.get(rule_id)["device_group"]["id"]
    assert group_id != rule["device_group"]["id"]
    [assignment] = intune.assignments[rule_id]
    assert assignment["intent"] == "required" and assignment["target"]["groupId"] == group_id


EXCLUSION = "#microsoft.graph.exclusionGroupAssignmentTarget"
LEFT_OUT = "44444444-4444-4444-4444-444444444444"


def left_out(intune, app_id):
    """An exclusion added in the portal: the group is left out of the rule."""
    intune.assignments[app_id].append(
        {
            "id": "portal",
            "@odata.type": "#microsoft.graph.mobileAppAssignment",
            "intent": "required",
            "target": {"@odata.type": EXCLUSION, "groupId": LEFT_OUT},
            "settings": None,
        }
    )


def excluded_groups(intune, app_id):
    return [
        item["target"]["groupId"]
        for item in intune.assignments[app_id]
        if item["target"]["@odata.type"] == EXCLUSION
    ]


def test_finish_refused_puts_the_groups_left_out_back_too(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    rule_id = push(graph, store, tmp_path, item(devices(intune, 2)))["rule_id"]
    left_out(intune, rule_id)
    intune.refuse_app_delete = True
    with pytest.raises(GraphError):
        updatepush.finish_update(graph, store, store.get(rule_id), "boss@x.test", "manual")
    assert excluded_groups(intune, rule_id) == [LEFT_OUT]


def test_a_group_made_later_keeps_the_groups_left_out(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    found = devices(intune, 2)
    intune.fail_assign = intune.refuse_app_delete = True
    with pytest.raises(GraphError):
        push(graph, store, tmp_path, item(found))
    intune.fail_assign = intune.refuse_app_delete = False
    [app] = update_apps(intune)
    left_out(intune, app["id"])

    push(graph, store, tmp_path, item(found))

    assert excluded_groups(intune, app["id"]) == [LEFT_OUT]
    group_id = store.get(app["id"])["device_group"]["id"]
    assert group_id in [a["target"].get("groupId") for a in intune.assignments[app["id"]]]


def test_finish_of_an_app_outside_the_scope_tags_keeps_rule_and_group(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    rule_id = push(graph, store, tmp_path, item(devices(intune, 2)))["rule_id"]
    rule = store.get(rule_id)
    intune.out_of_scope.add(rule_id)
    with pytest.raises(GraphError) as caught:
        updatepush.finish_update(graph, store, rule, "boss@x.test", "manual")
    assert caught.value.status == 404
    assert store.get(rule_id) == rule and rule["device_group"]["id"] in intune.groups


def test_push_for_an_app_outside_the_scope_tags_makes_no_second_rule(tmp_path):
    intune, graph = make()
    store = UpdateStore(tmp_path)
    rule_id = push(graph, store, tmp_path, item(devices(intune, 2)))["rule_id"]
    intune.out_of_scope.add(rule_id)
    # Hidden is not gone: the rule is extended (its group is Entra's), never replaced.
    result = push(graph, store, tmp_path, item(devices(intune, 1, start=3)))
    assert result["rule_id"] == rule_id and result["extended"] is True
    assert [rule["id"] for rule in store.all()] == [rule_id] and store.ended() == []
