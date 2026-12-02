"""The Windows build policy over HTTP, against the fake Intune."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from iafd import windowsbuild
from iafd.graph import Graph, GraphError
from iafd.store import WindowsBuildStore

from .demo import build
from .windowsbuild_data import catalog_item, policy_with, revision, seed, stamp

BASE = "DeviceManagementApps.ReadWrite.All"
INVENTORY = "DeviceManagementManagedDevices.Read.All"
GROUP = "55555555-5555-5555-5555-000000000001"
OTHER_GROUP = "55555555-5555-5555-5555-000000000002"
COMPLIANCE = "/deviceManagement/deviceCompliancePolicies"


def make_client(**kwargs):
    test_client = TestClient(build(**kwargs))
    test_client.headers["X-IAFD"] = "1"
    seed(test_client.app.state.intune, datetime.now(UTC))
    return test_client


@pytest.fixture
def client():
    with make_client() as test_client:
        yield test_client


def intune_of(client):
    return client.app.state.intune


def writes(client) -> list[tuple[str, str, dict]]:
    return [item for item in intune_of(client).compliance_requests if item[0] != "GET"]


def page(client, **params) -> dict:
    answer = client.get("/api/windows-build", params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()


def error_of(answer) -> str:
    return answer.json()["error"]["code"]


def preview_of(client) -> dict:
    answer = client.post("/api/windows-build/apply", json={})
    assert answer.status_code == 200, answer.text
    return answer.json()["preview"]


def confirm(client, digest: str | None = None):
    """The confirmation of the preview just shown (or of the digest given)."""
    if digest is None:
        digest = preview_of(client)["digest"]
    return client.post("/api/windows-build/apply", json={"confirm": True, "digest": digest})


ROUTES = [
    ("GET", "/api/windows-build", None),
    ("PUT", "/api/windows-build/settings", {"mode": "manual"}),
    ("POST", "/api/windows-build/policy", {}),
    ("PUT", "/api/windows-build/policy/assignments", {"targets": []}),
    ("POST", "/api/windows-build/apply", {"confirm": True}),
    ("GET", "/api/windows-build/devices?version=24H2", None),
]


@pytest.mark.parametrize("method, path, body", ROUTES)
def test_the_section_is_locked_without_the_permission(method, path, body):
    with make_client(permissions=[BASE, INVENTORY]) as locked:
        answer = locked.request(method, path, json=body)
        assert answer.status_code == 403
        assert error_of(answer) == "error.permission_missing"
        assert "DeviceManagementConfiguration.ReadWrite.All" in answer.json()["error"]["detail"]
        assert intune_of(locked).compliance_requests == []


def test_the_page_shows_each_version_against_the_fleet(client):
    body = page(client)
    assert body["versions"] == ["24H2", "25H2"] and body["versions_defaulted"] is True
    assert body["policy"] == {
        "id": "",
        "exists": False,
        "marked": False,
        "deleted": False,
        "name": "",
        "assignments": [],
    }
    first = body["rows"][0]
    assert first["version"] == "24H2" and first["build"] == 26100
    assert (first["current"], first["proposed"], first["change"]) == (
        None,
        "10.0.26100.7171",
        "first",
    )
    assert first["release"]["kb"] == "KB5070773"
    assert (first["devices"], first["below"], first["revision_unknown"]) == (3, 1, 1)
    assert body["other_windows_11"] == [{"build": 22631, "version": "23H2", "devices": 1}]
    assert body["not_reported"] == 1
    assert body["not_windows_11"] == 1
    assert body["history"] == []
    assert body["fetched_at"]
    assert [v["version"] for v in body["catalog_versions"]] == ["23H2", "24H2", "25H2"]


def test_the_catalog_and_the_inventory_are_kept_a_few_minutes(client):
    intune = intune_of(client)
    page(client)
    catalog_reads = intune.calls.count(("GET", "/deviceManagement/windowsUpdateCatalogItems"))
    device_reads = intune.calls.count(("GET", "/deviceManagement/managedDevices"))
    page(client)
    client.get("/api/windows-build/devices", params={"version": "24H2"})
    assert intune.calls.count(("GET", "/deviceManagement/windowsUpdateCatalogItems")) == (
        catalog_reads
    )
    assert intune.calls.count(("GET", "/deviceManagement/managedDevices")) == device_reads
    page(client, refresh="true")
    assert intune.calls.count(("GET", "/deviceManagement/managedDevices")) == device_reads + 1


def test_creating_the_policy_sends_only_ranges_and_no_assignment(client):
    answer = client.post("/api/windows-build/policy", json={})
    assert answer.status_code == 200, answer.text
    sent = writes(client)
    assert [(method, path) for method, path, _ in sent] == [("POST", COMPLIANCE)]
    body = sent[0][2]
    assert windowsbuild.is_ours(body)
    assert body["displayName"] == windowsbuild.POLICY_NAME
    assert [r["lowestVersion"] for r in body["validOperatingSystemBuildRanges"]] == [
        "10.0.26100.7171",
        "10.0.26200.7171",
    ]
    assert "assignments" not in body
    policy_id = answer.json()["policy_id"]
    assert intune_of(client).compliance_assignments[policy_id] == []
    shown = page(client)
    assert shown["policy"]["id"] == policy_id and shown["policy"]["exists"] is True
    assert shown["settings"]["policy_id"] == policy_id
    assert shown["history"][0]["action"] == "create"
    assert shown["rows"][0]["change"] == "same"


def test_a_marked_policy_is_adopted_not_created_twice(client):
    intune = intune_of(client)
    policy_with(intune, {26100: 6899}, marked=False)
    marked = policy_with(intune, {26100: 6899})
    shown = page(client)
    assert shown["policy"]["id"] == marked and shown["policy"]["exists"] is True
    assert shown["settings"]["policy_id"] == marked
    answer = client.post("/api/windows-build/policy", json={})
    assert answer.status_code == 400
    assert error_of(answer) == "error.windows_build_policy_exists"
    assert writes(client) == []
    assert len(intune.compliance_policies) == 2


def test_the_preview_lists_devices_left_without_a_range(client):
    policy_with(intune_of(client), {26100: 6899, 26200: 7462})
    client.put("/api/windows-build/settings", json={"versions": ["24H2"]})
    answer = client.post("/api/windows-build/apply", json={})
    assert answer.status_code == 200, answer.text
    preview = answer.json()["preview"]
    assert [(c["version"], c["change"]) for c in preview["changes"]] == [("24H2", "raise")]
    assert [r["lowestVersion"] for r in preview["removed"]] == ["10.0.26200.7462"]
    left = sorted(device["name"] for device in preview["left_without_range"])
    assert left == ["PC-ATELIER-04", "PC-DIRECTION-01", "PC-IT-01"]
    assert writes(client) == []  # a preview writes nothing


def test_an_apply_without_any_range_is_refused(client):
    policy_with(intune_of(client), {26100: 6899})
    client.put("/api/windows-build/settings", json={"versions": ["21H2"]})
    answer = confirm(client, "any")
    assert answer.status_code == 400
    assert error_of(answer) == "error.windows_build_no_range"
    assert writes(client) == []
    preview = client.post("/api/windows-build/apply", json={})
    assert preview.status_code == 400
    assert error_of(preview) == "error.windows_build_no_range"


def test_creating_without_any_range_is_refused(client):
    client.put("/api/windows-build/settings", json={"versions": []})
    answer = client.post("/api/windows-build/policy", json={})
    assert answer.status_code == 400
    assert error_of(answer) == "error.windows_build_no_range"
    assert writes(client) == []


def test_apply_patches_only_the_ranges_and_writes_history(client):
    policy_id = policy_with(intune_of(client), {26100: 6899, 26200: 6899})
    answer = confirm(client)
    assert answer.status_code == 200, answer.text
    sent = writes(client)
    assert [(method, path) for method, path, _ in sent] == [("PATCH", f"{COMPLIANCE}/{policy_id}")]
    assert set(sent[0][2]) == {"@odata.type", "validOperatingSystemBuildRanges"}
    entry = answer.json()["entry"]
    assert entry["action"] == "apply" and entry["automatic"] is False
    assert entry["by"] == "admin@example.test"
    assert entry["releases"] == {"24H2": "KB5070773", "25H2": "KB5070773"}
    assert [r["lowestVersion"] for r in entry["ranges_before"]] == [
        "10.0.26100.6899",
        "10.0.26200.6899",
    ]
    assert [r["lowestVersion"] for r in entry["ranges_after"]] == [
        "10.0.26100.7171",
        "10.0.26200.7171",
    ]
    assert page(client)["history"][0] == entry


def test_apply_without_a_policy_is_refused(client):
    for body in ({}, {"confirm": True}):
        answer = client.post("/api/windows-build/apply", json=body)
        assert answer.status_code == 400
        assert error_of(answer) == "error.windows_build_no_policy"
    assert writes(client) == []


def test_a_deleted_policy_is_reported_and_can_be_created_again(client):
    intune = intune_of(client)
    first = client.post("/api/windows-build/policy", json={}).json()["policy_id"]
    del intune.compliance_policies[first]
    shown = page(client)
    assert shown["policy"]["exists"] is False and shown["policy"]["deleted"] is True
    assert shown["policy"]["id"] == first
    answer = client.post("/api/windows-build/policy", json={})
    assert answer.status_code == 200, answer.text
    second = answer.json()["policy_id"]
    assert second != first
    shown = page(client)
    assert shown["policy"]["id"] == second and shown["policy"]["deleted"] is False


def test_assignments_replace_and_are_read_back(client):
    policy_id = client.post("/api/windows-build/policy", json={}).json()["policy_id"]
    targets = [{"type": "group", "id": GROUP}, {"type": "allDevices"}]
    answer = client.put("/api/windows-build/policy/assignments", json={"targets": targets})
    assert answer.status_code == 200, answer.text
    assert answer.json()["assigned"] == 2
    method, path, body = writes(client)[-1]
    assert (method, path) == ("POST", f"{COMPLIANCE}/{policy_id}/assign")
    assert [item["target"]["@odata.type"] for item in body["assignments"]] == [
        "#microsoft.graph.groupAssignmentTarget",
        "#microsoft.graph.allDevicesAssignmentTarget",
    ]
    shown = page(client)["policy"]["assignments"]
    assert [(item["type"], item["id"]) for item in shown] == [
        ("group", GROUP),
        ("allDevices", None),
    ]
    client.put(
        "/api/windows-build/policy/assignments",
        json={"targets": [{"type": "group", "id": OTHER_GROUP}]},
    )
    shown = page(client)["policy"]["assignments"]
    assert [(item["type"], item["id"]) for item in shown] == [("group", OTHER_GROUP)]
    assert page(client)["history"][0]["action"] == "assign"


def test_bad_assignments_are_refused_before_any_call(client):
    client.post("/api/windows-build/policy", json={})
    before = len(writes(client))
    answer = client.put(
        "/api/windows-build/policy/assignments", json={"targets": [{"type": "group", "id": "x"}]}
    )
    assert answer.status_code == 400
    assert error_of(answer) == "error.script_bad_targets"
    assert len(writes(client)) == before


def test_assigning_without_a_policy_is_refused(client):
    answer = client.put("/api/windows-build/policy/assignments", json={"targets": []})
    assert answer.status_code == 400
    assert error_of(answer) == "error.windows_build_no_policy"


def test_devices_below_a_threshold_are_listed(client):
    answer = client.get("/api/windows-build/devices", params={"version": "24H2"})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["threshold"] == "10.0.26100.7171"
    assert [d["name"] for d in body["devices"]] == ["PC-COMPTA-02"]
    assert body["devices"][0]["os_version"] == "10.0.26100.6899"
    assert [d["name"] for d in body["revision_unknown"]] == ["PC-COMPTA-03"]
    for bad in ("23H2", "nope", ""):
        refused = client.get("/api/windows-build/devices", params={"version": bad})
        assert refused.status_code == 400
        assert error_of(refused) == "error.windows_build_unknown_version"


def test_settings_are_saved_and_recorded(client):
    answer = client.put("/api/windows-build/settings", json={"mode": "automatic", "lag_days": 7})
    assert answer.status_code == 200, answer.text
    assert answer.json()["settings"]["mode"] == "automatic"
    entry = page(client)["history"][0]
    assert entry["action"] == "settings" and entry["settings"] == {
        "mode": "automatic",
        "lag_days": 7,
    }
    for bad in ({"policy_id": GROUP}, {"lag_days": 999}, {"mode": "sometimes"}, {"other": 1}):
        refused = client.put("/api/windows-build/settings", json=bad)
        assert refused.status_code == 400
        assert error_of(refused) == "error.windows_build_bad_setting"
    assert page(client)["settings"]["policy_id"] == ""


def test_only_a_version_the_catalog_or_the_tool_knows_can_be_allowed(client):
    refused = client.put("/api/windows-build/settings", json={"versions": ["24H2", "29H2"]})
    assert refused.status_code == 400
    assert error_of(refused) == "error.windows_build_unknown_version"
    assert page(client)["settings"]["versions"] is None
    # In the catalog, known to the tool though the catalog no longer lists it, or none.
    for known in (["24H2", "25H2"], ["21H2"], []):
        answer = client.put("/api/windows-build/settings", json={"versions": known})
        assert answer.status_code == 200, answer.text


def test_a_version_already_allowed_can_be_saved_again(client):
    """One the catalog dropped, and the tool does not know, is not refused on a re-save."""
    WindowsBuildStore(client.app.state.settings.config_dir).update_settings({"versions": ["29H2"]})
    answer = client.put("/api/windows-build/settings", json={"versions": ["29H2", "24H2"]})
    assert answer.status_code == 200, answer.text
    assert answer.json()["settings"]["versions"] == ["29H2", "24H2"]


def test_saving_the_settings_needs_the_catalog_only_for_a_version_new_to_the_tool(
    client, monkeypatch
):
    """The form always sends the versions: allowed ones, and those the tool knows, are
    saved without Graph, so a catalog that cannot be read refuses only a new version."""
    WindowsBuildStore(client.app.state.settings.config_dir).update_settings({"versions": ["29H2"]})

    def refused(self):
        raise GraphError(503, "ServiceUnavailable", "")

    monkeypatch.setattr(Graph, "windows_update_catalog", refused)
    for body in (
        {"versions": ["29H2"], "lag_days": 9, "grace_days": 0, "mode": "manual"},
        {"versions": ["29H2", "21H2", "25H2"], "lag_days": 9},
    ):
        answer = client.put("/api/windows-build/settings", json=body)
        assert answer.status_code == 200, answer.text
    refused_answer = client.put("/api/windows-build/settings", json={"versions": ["26H1"]})
    assert refused_answer.status_code == 502
    assert page_settings(client)["versions"] == ["29H2", "21H2", "25H2"]


def test_a_version_only_the_catalog_lists_can_be_allowed(client):
    now = datetime.now(UTC)
    released = stamp(now, 20)
    intune_of(client).windows_update_catalog.append(
        catalog_item("KB5099999", released, [revision("26H1", 28000, 100, "KB5099999", released)])
    )
    answer = client.put("/api/windows-build/settings", json={"versions": ["26H1"]})
    assert answer.status_code == 200, answer.text
    assert intune_of(client).catalog_queries  # read to check the new version


def page_settings(client) -> dict:
    return WindowsBuildStore(client.app.state.settings.config_dir).settings()


def test_unreadable_assignments_leave_the_rest_of_the_page(client):
    policy_with(intune_of(client), {26100: 6899})
    intune_of(client).refuse_compliance_assignments = True
    shown = page(client)
    assert shown["policy"]["exists"] is True
    assert shown["policy"]["assignments"] is None
    assert shown["rows"]


def test_an_apply_that_changes_nothing_writes_nothing(client):
    client.post("/api/windows-build/policy", json={})
    before = len(writes(client))
    answer = confirm(client)
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"entry": None}
    assert len(writes(client)) == before
    assert [e["action"] for e in page(client)["history"]] == ["create"]


def test_a_refused_patch_writes_no_history(client):
    policy_with(intune_of(client), {26100: 6899})
    intune_of(client).refuse_compliance_patch = True
    answer = confirm(client)
    assert answer.status_code == 502
    assert error_of(answer) == "error.graph_forbidden"
    assert page(client)["history"] == []


def test_a_confirm_applies_only_what_was_previewed(client):
    policy_with(intune_of(client), {26100: 6899, 26200: 6899})
    shown = preview_of(client)
    # Another tab narrows the versions: the confirmed apply would drop the 25H2 range.
    client.put("/api/windows-build/settings", json={"versions": ["24H2"]})
    for digest in (shown["digest"], "", "0" * 64):
        answer = confirm(client, digest)
        assert answer.status_code == 400
        assert error_of(answer) == "error.windows_build_changed"
    no_digest = client.post("/api/windows-build/apply", json={"confirm": True})
    assert error_of(no_digest) == "error.windows_build_changed"
    assert writes(client) == []
    assert confirm(client).status_code == 200  # a new preview, then its confirmation
    assert len(writes(client)) == 1


def test_the_caches_are_cleared_after_a_create_and_a_confirmed_apply(client):
    data = client.app.state.demo_auth.session(None).data
    page(client)
    assert {"windows_build:catalog", "windows_build:devices"} <= set(data)
    client.post("/api/windows-build/policy", json={})
    assert not {"windows_build:catalog", "windows_build:devices"} & set(data)
    page(client)
    assert confirm(client).status_code == 200
    assert not {"windows_build:catalog", "windows_build:devices"} & set(data)


def test_a_refused_create_stores_nothing(client):
    intune_of(client).refuse_compliance_create = True
    answer = client.post("/api/windows-build/policy", json={})
    assert answer.status_code == 502
    assert error_of(answer) == "error.graph_forbidden"
    shown = page(client)
    assert shown["settings"]["policy_id"] == "" and shown["history"] == []


def test_a_refused_assign_records_nothing(client):
    client.post("/api/windows-build/policy", json={})
    intune_of(client).refuse_compliance_assign = True
    answer = client.put(
        "/api/windows-build/policy/assignments", json={"targets": [{"type": "allDevices"}]}
    )
    assert answer.status_code == 502
    assert error_of(answer) == "error.graph_forbidden"
    assert [entry["action"] for entry in page(client)["history"]] == ["create"]


def test_a_policy_that_lost_its_marker_is_shown_and_never_written(client):
    intune = intune_of(client)
    policy_id = policy_with(intune, {26100: 6899}, marked=False)
    WindowsBuildStore(client.app.state.settings.config_dir).update_settings(
        {"policy_id": policy_id}
    )
    shown = page(client)["policy"]
    assert (shown["id"], shown["exists"], shown["marked"], shown["deleted"]) == (
        policy_id,
        True,
        False,
        False,
    )
    targets = {"targets": [{"type": "allDevices"}]}
    for answer in (
        client.post("/api/windows-build/apply", json={}),
        confirm(client, "0" * 64),
        client.post("/api/windows-build/policy", json={}),
        client.put("/api/windows-build/policy/assignments", json=targets),
    ):
        assert answer.status_code == 400
        assert error_of(answer) == "error.windows_build_not_marked"
    assert writes(client) == []
    assert len(intune.compliance_policies) == 1


def test_an_assignment_the_editor_cannot_show_is_not_replaced_over_http(client):
    policy_id = client.post("/api/windows-build/policy", json={}).json()["policy_id"]
    intune_of(client).compliance_assignments[policy_id] = [
        {
            "@odata.type": "#microsoft.graph.deviceCompliancePolicyAssignment",
            "id": f"{policy_id}_0",
            "target": {
                "@odata.type": "#microsoft.graph.configurationManagerCollectionAssignmentTarget"
            },
        }
    ]
    before = len(writes(client))
    answer = client.put(
        "/api/windows-build/policy/assignments", json={"targets": [{"type": "allDevices"}]}
    )
    assert answer.status_code == 400
    assert error_of(answer) == "error.windows_build_unknown_assignment"
    assert len(writes(client)) == before
    intune_of(client).compliance_assignments[policy_id] = []
    intune_of(client).refuse_compliance_assignments = True
    answer = client.put(
        "/api/windows-build/policy/assignments", json={"targets": [{"type": "allDevices"}]}
    )
    assert answer.status_code == 502
    assert len(writes(client)) == before


def test_unchanged_settings_write_no_history(client):
    client.put("/api/windows-build/settings", json={"lag_days": 7})
    shown = page(client)["settings"]
    again = client.put("/api/windows-build/settings", json=shown | {"policy_id": None})
    assert again.status_code == 400  # the policy id is never accepted
    same = {key: shown[key] for key in ("mode", "lag_days", "grace_days", "versions")}
    answer = client.put("/api/windows-build/settings", json=same)
    assert answer.status_code == 200 and answer.json()["settings"] == shown
    assert [e["action"] for e in page(client)["history"]] == ["settings"]
