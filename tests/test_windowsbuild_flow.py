"""The workflow of the Windows build policy, shared by the routes and the daily check."""

from datetime import UTC, datetime

import pytest

from iafd import windowsbuild
from iafd import windowsbuildflow as flow
from iafd.appmodel import FormError
from iafd.graph import Graph, GraphError
from iafd.store import WindowsBuildStore

from .fake_intune import BASE, FakeIntune
from .windowsbuild_data import OS_VERSIONS, policy_with, seed

NOW = datetime.now(UTC)
GONE = "deadbeef-0000-0000-0000-000000000000"
GROUP = "55555555-5555-5555-5555-000000000001"
FILTER = "66666666-6666-6666-6666-000000000001"


@pytest.fixture
def tenant(tmp_path):
    intune = FakeIntune()
    for number in range(len(OS_VERSIONS)):
        intune.add_device(f"PC-{number + 1:02d}", f"user{number + 1}@example.test", [])
    seed(intune, NOW)
    graph = Graph(lambda: "test-token", BASE, transport=intune.transport(), sleep=lambda _: None)
    return intune, graph, WindowsBuildStore(tmp_path)


def writes(intune: FakeIntune) -> list[tuple[str, str]]:
    return [(m, p) for m, p, _ in intune.compliance_requests if m != "GET"]


def lows(intune: FakeIntune, policy_id: str) -> dict[int, int]:
    policy = intune.compliance_policies[policy_id]
    return {build: low for build, (low, _) in windowsbuild.current_ranges(policy).items()}


# ----------------------------------------------------------------------------- find_policy


def test_the_stored_policy_is_read_by_its_id(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899})
    store.update_settings({"policy_id": policy_id})
    assert flow.find_policy(graph, store)["id"] == policy_id
    assert ("GET", "/deviceManagement/deviceCompliancePolicies") not in intune.calls


def test_a_marked_policy_is_adopted_after_a_404(tenant):
    intune, graph, store = tenant
    store.update_settings({"policy_id": GONE})
    policy_with(intune, {26100: 6899}, marked=False)
    marked = policy_with(intune, {26100: 7000})
    found = flow.find_policy(graph, store)
    assert found["id"] == marked
    assert found["validOperatingSystemBuildRanges"]
    assert store.settings()["policy_id"] == marked


def test_without_a_marked_policy_nothing_is_found(tenant):
    intune, graph, store = tenant
    policy_with(intune, {26100: 6899}, marked=False)
    store.update_settings({"policy_id": GONE})
    assert flow.find_policy(graph, store) is None
    assert store.settings()["policy_id"] == GONE  # kept: the page says it was deleted


def test_an_error_other_than_404_is_not_taken_for_a_deleted_policy(tenant, monkeypatch):
    intune, graph, store = tenant
    store.update_settings({"policy_id": policy_with(intune, {26100: 6899})})

    def refused(_):
        raise GraphError(403, "Forbidden", "")

    monkeypatch.setattr(graph, "compliance_policy", refused)
    with pytest.raises(GraphError):
        flow.find_policy(graph, store)


# ----------------------------------------------------------------------------- state


def test_versions_default_to_those_of_the_catalog_and_the_fleet(tenant):
    _, graph, store = tenant
    state = flow.state(graph, store, NOW)
    # 23H2 is on a device but has had no release for 90 days.
    assert state["versions"] == ["24H2", "25H2"]
    assert state["versions_defaulted"] is True
    store.update_settings({"versions": ["25H2"]})
    state = flow.state(graph, store, NOW)
    assert (state["versions"], state["versions_defaulted"]) == (["25H2"], False)


def test_rows_compare_the_policy_with_the_proposal(tenant):
    intune, graph, store = tenant
    store.update_settings({"policy_id": policy_with(intune, {26100: 6899, 26200: 7462})})
    rows = {row["version"]: row for row in flow.state(graph, store, NOW)["rows"]}
    first = rows["24H2"]
    assert (first["build"], first["current"], first["proposed"]) == (
        26100,
        "10.0.26100.6899",
        "10.0.26100.7171",
    )
    assert first["change"] == "raise"
    assert first["release"]["kb"] == "KB5070773"
    assert (first["devices"], first["below"], first["below_current"]) == (3, 1, 0)
    assert first["revision_unknown"] == 1
    assert rows["25H2"]["change"] == "lower"
    assert (rows["25H2"]["below"], rows["25H2"]["below_current"]) == (1, 1)


def test_devices_outside_the_allowed_versions_are_counted_apart(tenant):
    _, graph, store = tenant
    state = flow.state(graph, store, NOW)
    assert state["other_windows_11"] == [{"build": 22631, "version": "23H2", "devices": 1}]
    assert state["not_reported"] == 1


def test_a_version_absent_from_the_catalog_has_a_known_build_and_no_proposal(tenant):
    _, graph, store = tenant
    store.update_settings({"versions": ["22H2"]})
    row = flow.state(graph, store, NOW)["rows"][0]
    assert (row["build"], row["in_catalog"], row["change"]) == (22621, False, "missing")


# ----------------------------------------------------------------------------- preview


def test_the_preview_lists_decreases_removed_ranges_and_devices_left_out(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899, 26200: 7462, 22631: 4000})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2", "25H2"]})
    preview = flow.preview(flow.state(graph, store, NOW))
    changes = {item["version"]: item["change"] for item in preview["changes"]}
    assert changes == {"24H2": "raise", "25H2": "lower"}
    assert [item["lowestVersion"] for item in preview["removed"]] == ["10.0.22631.4000"]
    assert [device["name"] for device in preview["left_without_range"]] == ["PC-06"]
    assert preview["ranges"] == 2


# ----------------------------------------------------------------------------- apply


def test_a_manual_apply_writes_one_range_per_allowed_version_and_may_lower(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899, 26200: 7462, 22631: 4000})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2", "25H2"]})
    entry = flow.apply(graph, store, "admin@example.test", False, NOW, allow_lower=True)
    assert lows(intune, policy_id) == {26100: 7171, 26200: 7171}
    assert entry["automatic"] is False and entry["by"] == "admin@example.test"
    assert entry["releases"] == {"24H2": "KB5070773", "25H2": "KB5070773"}
    assert len(entry["ranges_before"]) == 3 and len(entry["ranges_after"]) == 2
    assert store.history()[0] == entry


def test_a_manual_apply_can_keep_a_higher_range(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899, 26200: 7462})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2", "25H2"]})
    flow.apply(graph, store, "admin@example.test", False, NOW, allow_lower=False)
    assert lows(intune, policy_id) == {26100: 7171, 26200: 7462}


def test_a_version_missing_from_the_catalog_keeps_its_range(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899, 22621: 4000})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2", "22H2"]})
    flow.apply(graph, store, "admin@example.test", False, NOW, allow_lower=True)
    assert lows(intune, policy_id) == {26100: 7171, 22621: 4000}


def test_an_apply_without_any_range_is_refused(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899})
    store.update_settings({"policy_id": policy_id, "versions": ["22H2"]})
    with pytest.raises(FormError, match="error.windows_build_no_range"):
        flow.apply(graph, store, "admin@example.test", False, NOW, allow_lower=True)
    assert writes(intune) == []


def test_a_manual_apply_without_a_policy_is_refused(tenant):
    intune, graph, store = tenant
    with pytest.raises(FormError, match="error.windows_build_no_policy"):
        flow.apply(graph, store, "admin@example.test", False, NOW, allow_lower=True)
    assert writes(intune) == []


def test_an_unchanged_apply_writes_nothing(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2"]})
    assert flow.apply(graph, store, "admin@example.test", False, NOW, True) is not None
    assert flow.apply(graph, store, "admin@example.test", False, NOW, True) is None
    assert len(writes(intune)) == 1
    assert len(store.history()) == 1


def test_the_automatic_apply_raises_existing_ranges_only(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899, 22631: 4000})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2", "25H2"]})
    entry = flow.apply(graph, store, "admin@example.test", True, NOW, allow_lower=True)
    # 24H2 raised; 25H2 gets no first range; the range of 23H2 stays.
    assert lows(intune, policy_id) == {26100: 7171, 22631: 4000}
    assert entry["automatic"] is True
    assert entry["releases"] == {"24H2": "KB5070773"}


def test_the_automatic_apply_never_lowers(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 7462, 26200: 7462})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2", "25H2"]})
    assert flow.apply(graph, store, "admin@example.test", True, NOW, allow_lower=True) is None
    assert writes(intune) == []
    assert lows(intune, policy_id) == {26100: 7462, 26200: 7462}


def test_the_automatic_apply_never_adds_a_first_range(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2"]})
    assert flow.apply(graph, store, "admin@example.test", True, NOW, allow_lower=False) is None
    assert writes(intune) == []


def test_the_automatic_apply_without_a_policy_writes_nothing(tenant):
    intune, graph, store = tenant
    assert flow.apply(graph, store, "admin@example.test", True, NOW, allow_lower=False) is None
    assert writes(intune) == []
    assert store.history() == []


# ----------------------------------------------------------------------------- create, assign


def test_creating_refuses_a_second_policy(tenant):
    intune, graph, store = tenant
    policy_with(intune, {26100: 6899})
    with pytest.raises(FormError, match="error.windows_build_policy_exists"):
        flow.create(graph, store, "admin@example.test", NOW)
    assert writes(intune) == []


def test_compliance_assignments_take_the_targets_of_the_editor():
    body = flow.assignments_body(
        [
            {"type": "group", "id": GROUP, "filter_id": FILTER, "filter_type": "include"},
            {"type": "exclusion", "id": "55555555-5555-5555-5555-000000000002"},
            {"type": "allDevices"},
        ]
    )
    assert all(item["@odata.type"] == flow.ASSIGNMENT for item in body)
    assert all(set(item) == {"@odata.type", "target"} for item in body)
    assert body[0]["target"] == {
        "@odata.type": "#microsoft.graph.groupAssignmentTarget",
        "groupId": GROUP,
        "deviceAndAppManagementAssignmentFilterId": FILTER,
        "deviceAndAppManagementAssignmentFilterType": "include",
    }
    assert flow.assignments_body([]) == []


@pytest.mark.parametrize(
    "targets, key",
    [
        ("all", "error.script_bad_targets"),
        ([{"type": "everyone"}], "error.script_bad_targets"),
        ([{"type": "group", "id": "x' or 1 eq 1"}], "error.script_bad_targets"),
        ([{"type": "allDevices"}] * 2, "error.script_duplicate_target"),
        ([{"type": "allDevices"}] * 51, "error.script_bad_targets"),
    ],
)
def test_bad_compliance_targets_are_refused(targets, key):
    with pytest.raises(FormError, match=key):
        flow.assignments_body(targets)


def test_the_automatic_apply_leaves_hand_made_duplicates_alone(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 7462})
    policy = intune.compliance_policies[policy_id]
    policy["validOperatingSystemBuildRanges"] *= 2
    store.update_settings({"policy_id": policy_id, "versions": ["24H2"]})
    assert flow.apply(graph, store, "admin@example.test", True, NOW, allow_lower=False) is None
    assert writes(intune) == []
