"""The workflow of the Windows build policy, shared by the routes and the daily check."""

import threading
import time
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
    assert state["not_windows_11"] == 1  # the Windows 10 device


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
    with pytest.raises(FormError, match="error.windows_build_no_range"):
        flow.preview(flow.state(graph, store, NOW))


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


# ----------------------------------------------------------------------------- fix round 1


def ranges_of(intune: FakeIntune, policy_id: str) -> list[dict]:
    return intune.compliance_policies[policy_id]["validOperatingSystemBuildRanges"]


def test_an_order_only_difference_writes_nothing(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899, 26200: 6899})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2", "25H2"]})
    flow.apply(graph, store, "admin@example.test", False, NOW, True)
    ranges_of(intune, policy_id).reverse()  # Intune may answer them in another order
    assert flow.apply(graph, store, "admin@example.test", False, NOW, True) is None
    assert len(writes(intune)) == 1


def test_a_confirmed_apply_must_be_the_one_previewed(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899, 26200: 6899})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2", "25H2"]})
    shown = flow.preview(flow.state(graph, store, NOW))["digest"]
    store.update_settings({"versions": ["24H2"]})
    with pytest.raises(FormError, match="error.windows_build_changed"):
        flow.apply(graph, store, "admin@example.test", False, NOW, True, expected=shown)
    assert writes(intune) == []
    again = flow.preview(flow.state(graph, store, NOW))["digest"]
    assert again != shown
    assert flow.apply(graph, store, "admin@example.test", False, NOW, True, expected=again)
    assert lows(intune, policy_id) == {26100: 7171}


def test_the_digest_ignores_the_order_of_the_ranges(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899, 26200: 6899})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2", "25H2"]})
    shown = flow.preview(flow.state(graph, store, NOW))["digest"]
    ranges_of(intune, policy_id).reverse()
    assert flow.preview(flow.state(graph, store, NOW))["digest"] == shown


def test_a_stored_policy_that_lost_its_marker_is_kept_but_never_written(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899}, marked=False)
    policy_with(intune, {26100: 6899})  # a marked one elsewhere is not adopted instead
    store.update_settings({"policy_id": policy_id, "versions": ["24H2"]})
    assert flow.find_policy(graph, store)["id"] == policy_id
    st = flow.state(graph, store, NOW)
    assert st["deleted"] is False
    for write in (
        lambda: flow.preview(st),
        lambda: flow.apply(graph, store, "admin@example.test", False, NOW, True),
        lambda: flow.create(graph, store, "admin@example.test", NOW),
        lambda: flow.assign(graph, store, "admin@example.test", NOW, []),
    ):
        with pytest.raises(FormError, match="error.windows_build_not_marked"):
            write()
    assert flow.apply(graph, store, "admin@example.test", True, NOW, False) is None
    assert writes(intune) == []
    assert store.settings()["policy_id"] == policy_id
    assert store.history() == []


def test_the_automatic_apply_merges_two_ranges_of_one_build(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899})
    first = ranges_of(intune, policy_id)[0]
    ranges_of(intune, policy_id).append({**first, "lowestVersion": "10.0.26100.7000"})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2"]})
    entry = flow.apply(graph, store, "admin@example.test", True, NOW, False)
    assert [r["lowestVersion"] for r in ranges_of(intune, policy_id)] == ["10.0.26100.7171"]
    assert len(entry["ranges_before"]) == 2 and len(entry["ranges_after"]) == 1


def test_the_automatic_apply_logs_each_version_it_leaves(tenant, caplog):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 7462})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2", "25H2", "22H2"]})
    with caplog.at_level("INFO", logger="iafd.windowsbuild"):
        flow.apply(graph, store, "admin@example.test", True, NOW, False)
    said = caplog.text
    assert "24H2 left as it is (proposal lower)" in said
    assert "25H2 left as it is (no range yet)" in said
    assert "22H2 left as it is (no release old enough)" in said


def test_two_applies_at_once_write_once(tenant, monkeypatch):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899, 26200: 6899})
    store.update_settings({"policy_id": policy_id, "versions": ["24H2", "25H2"]})
    shown = flow.preview(flow.state(graph, store, NOW))["digest"]
    second_graph = Graph(
        lambda: "test-token", BASE, transport=intune.transport(), sleep=lambda _: None
    )
    patching, release = threading.Event(), threading.Event()
    patch = graph.patch_compliance_policy

    def slow_patch(policy, ranges):
        patching.set()
        assert release.wait(5)
        patch(policy, ranges)

    monkeypatch.setattr(graph, "patch_compliance_policy", slow_patch)
    results: dict[str, object] = {}

    def run(name, client):
        try:
            results[name] = flow.apply(client, store, name, False, NOW, True, expected=shown)
        except FormError as exc:
            results[name] = str(exc)

    first = threading.Thread(target=run, args=("first", graph))
    first.start()
    assert patching.wait(5)
    reads = len(intune.catalog_queries)
    second = threading.Thread(target=run, args=("second", second_graph))
    second.start()
    # The second reads the catalog while the first holds the lock, then waits for it.
    deadline = time.monotonic() + 5
    while len(intune.catalog_queries) == reads and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(intune.catalog_queries) == reads + 1
    assert second.is_alive() and flow.WRITE_LOCK.locked()
    release.set()
    first.join(5)
    second.join(5)
    assert isinstance(results["first"], dict)
    assert results["second"] == "error.windows_build_changed"
    assert len(writes(intune)) == 1
    assert [entry["by"] for entry in store.history()] == ["first"]


# ----------------------------------------------------------------------------- assign guard


def other_target(intune, policy_id):
    intune.compliance_assignments[policy_id] = [
        {
            "@odata.type": ASSIGNMENT_TYPE,
            "id": f"{policy_id}_0",
            "target": {
                "@odata.type": "#microsoft.graph.configurationManagerCollectionAssignmentTarget"
            },
        }
    ]


ASSIGNMENT_TYPE = "#microsoft.graph.deviceCompliancePolicyAssignment"


def test_an_assignment_the_editor_cannot_show_is_never_replaced(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899})
    store.update_settings({"policy_id": policy_id})
    other_target(intune, policy_id)
    with pytest.raises(FormError, match="error.windows_build_unknown_assignment"):
        flow.assign(graph, store, "admin@example.test", NOW, [{"type": "allDevices"}])
    assert writes(intune) == []
    assert store.history() == []


def test_assignments_that_cannot_be_read_are_not_replaced_blindly(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899})
    store.update_settings({"policy_id": policy_id})
    intune.refuse_compliance_assignments = True
    with pytest.raises(GraphError):
        flow.assign(graph, store, "admin@example.test", NOW, [{"type": "allDevices"}])
    assert writes(intune) == []
    assert store.history() == []


# ----------------------------------------------------------------------------- settings history


def test_the_history_records_only_the_settings_that_changed(tenant):
    _, _, store = tenant
    current = store.settings()
    same = {key: current[key] for key in ("mode", "lag_days", "grace_days", "versions")}
    flow.change_settings(store, "admin@example.test", NOW, {**same, "lag_days": 7})
    assert store.history()[0]["settings"] == {"lag_days": 7}
    flow.change_settings(store, "admin@example.test", NOW, {**same, "lag_days": 7})
    assert len(store.history()) == 1  # nothing changed: nothing recorded


# ----------------------------------------------------------------------------- unreadable ranges


@pytest.mark.parametrize(
    "odd",
    [
        {"description": "x", "lowestVersion": {"a": 1}, "highestVersion": "10.0.19045.65535"},
        {"description": "x", "lowestVersion": "latest", "highestVersion": "10.0.19045.65535"},
        {"description": "x", "lowestVersion": "10.0.19045.0"},
        {"description": ["x"], "lowestVersion": "10.0.19045.0", "highestVersion": "10.0.19045.1"},
        "10.0.19045.0",
    ],
)
def test_a_range_the_tool_cannot_send_back_as_it_was_stops_every_write(tenant, caplog, odd):
    """Sent back changed (a text made of an object, an empty version) or dropped, it would
    change what the policy allows: nothing is written, the person is told why."""
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899})
    ranges_of(intune, policy_id).append(odd)
    store.update_settings({"policy_id": policy_id, "versions": ["24H2"]})

    with caplog.at_level("WARNING", logger="iafd.windowsbuild"):
        assert flow.apply(graph, store, "admin@example.test", True, NOW, allow_lower=False) is None
    assert flow.BAD_RANGE in caplog.text
    for attempt in (
        lambda: flow.apply(graph, store, "admin@example.test", False, NOW, True),
        lambda: flow.preview(flow.state(graph, store, NOW)),
    ):
        with pytest.raises(FormError, match=flow.BAD_RANGE):
            attempt()
    assert writes(intune) == []


def test_a_well_formed_range_the_tool_does_not_handle_stays_as_it_is(tenant):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899})
    spanning = {
        "@odata.type": windowsbuild.RANGE_TYPE,
        "description": None,
        "lowestVersion": "10.0.19045.0",
        "highestVersion": "10.0.26100.65535",
    }
    ranges_of(intune, policy_id).append(spanning)
    store.update_settings({"policy_id": policy_id, "versions": ["24H2"]})

    assert flow.apply(graph, store, "admin@example.test", True, NOW, allow_lower=False)
    assert {**spanning, "description": ""} in ranges_of(intune, policy_id)


@pytest.mark.parametrize(
    "odd, named",
    [
        (
            {"description": "Windows 10 kiosks", "lowestVersion": "latest", "highestVersion": ""},
            "Windows 10 kiosks",
        ),
        ({"lowestVersion": "10.0.19045", "highestVersion": {"a": 1}}, "10.0.19045"),
        ({"description": 5, "lowestVersion": None}, "#2"),
    ],
)
def test_the_refusal_names_the_range_to_correct(tenant, caplog, odd, named):
    intune, graph, store = tenant
    policy_id = policy_with(intune, {26100: 6899})
    ranges_of(intune, policy_id).append(odd)
    store.update_settings({"policy_id": policy_id, "versions": ["24H2"]})

    with pytest.raises(FormError) as refused:
        flow.apply(graph, store, "admin@example.test", False, NOW, True)
    assert refused.value.detail == named
    with caplog.at_level("WARNING", logger="iafd.windowsbuild"):
        flow.apply(graph, store, "admin@example.test", True, NOW, allow_lower=False)
    assert repr(named) in caplog.text
