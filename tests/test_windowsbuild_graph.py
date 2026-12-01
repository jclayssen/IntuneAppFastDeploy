"""Graph calls for the update catalog and the compliance policies, through the fake tenant."""

import pytest

from iafd import windowsbuild
from iafd.graph import Graph, GraphError

from .fake_intune import BASE, FakeIntune

RANGES = [
    {
        "@odata.type": windowsbuild.RANGE_TYPE,
        "description": "26100",
        "lowestVersion": "10.0.26100.0",
        "highestVersion": "10.0.26100.65535",
    }
]
GROUP = "55555555-5555-5555-5555-000000000001"


def make():
    intune = FakeIntune()
    graph = Graph(lambda: "test-token", BASE, transport=intune.transport(), sleep=lambda _: None)
    return intune, graph


def created(graph):
    return graph.create_compliance_policy(windowsbuild.policy_body(RANGES, 14))


def test_catalog_is_read_plain_and_paged_with_product_revisions_inline():
    intune, graph = make()
    intune.windows_update_catalog.extend(
        {"id": f"cat-{n}", "productRevisions": [{"osBuild": {"buildNumber": 26100}}]}
        for n in range(3)
    )
    intune.catalog_page_size = 2
    items = graph.windows_update_catalog()
    assert [item["id"] for item in items] == ["cat-0", "cat-1", "cat-2"]
    assert items[0]["productRevisions"]
    gets = [c for c in intune.calls if c == ("GET", "/deviceManagement/windowsUpdateCatalogItems")]
    assert len(gets) == 2  # the second page came from @odata.nextLink
    assert intune.catalog_queries[0] == {}  # no $expand, no $filter


def test_create_sends_the_body_and_the_fake_refuses_server_fields():
    intune, graph = make()
    policy = created(graph)
    method, path, body = intune.compliance_requests[-1]
    assert (method, path) == ("POST", "/deviceManagement/deviceCompliancePolicies")
    assert body["@odata.type"] == windowsbuild.POLICY_TYPE
    assert body["validOperatingSystemBuildRanges"] == RANGES
    assert policy["id"] in intune.compliance_policies
    assert windowsbuild.is_ours(graph.compliance_policy(policy["id"]))
    with pytest.raises(AssertionError):
        graph.create_compliance_policy({**body, "id": "x"})
    with pytest.raises(AssertionError):
        graph.create_compliance_policy({"displayName": "x"})


def test_list_and_get():
    intune, graph = make()
    assert graph.compliance_policies() == []
    policy = created(graph)
    assert [p["id"] for p in graph.compliance_policies()] == [policy["id"]]
    assert ("GET", "/deviceManagement/deviceCompliancePolicies") in intune.calls
    assert graph.compliance_policy(policy["id"])["displayName"] == policy["displayName"]
    assert ("GET", f"/deviceManagement/deviceCompliancePolicies/{policy['id']}") in intune.calls


def test_patch_merges_and_sends_only_what_it_is_given():
    intune, graph = make()
    policy = created(graph)
    new = [{**RANGES[0], "lowestVersion": "10.0.26100.1"}]
    graph.patch_compliance_policy(policy["id"], new)
    method, path, body = intune.compliance_requests[-1]
    assert method == "PATCH" and path.endswith(policy["id"])
    assert body == {
        "@odata.type": "#microsoft.graph.windows10CompliancePolicy",
        "validOperatingSystemBuildRanges": new,
    }
    stored = intune.compliance_policies[policy["id"]]
    assert stored["validOperatingSystemBuildRanges"] == new
    assert stored["displayName"] == policy["displayName"]  # merged, not replaced


def test_assign_replaces_and_assignments_reads_back():
    intune, graph = make()
    policy = created(graph)
    assert graph.compliance_policy_assignments(policy["id"]) == []
    group = {
        "@odata.type": "#microsoft.graph.deviceCompliancePolicyAssignment",
        "target": {"@odata.type": "#microsoft.graph.groupAssignmentTarget", "groupId": GROUP},
    }
    everyone = {
        "@odata.type": "#microsoft.graph.deviceCompliancePolicyAssignment",
        "target": {"@odata.type": "#microsoft.graph.allDevicesAssignmentTarget"},
    }
    graph.assign_compliance_policy(policy["id"], [group, everyone])
    method, path, body = intune.compliance_requests[-1]
    assert (method, path.endswith(f"{policy['id']}/assign")) == ("POST", True)
    assert body == {"assignments": [group, everyone]}
    assert len(graph.compliance_policy_assignments(policy["id"])) == 2
    graph.assign_compliance_policy(policy["id"], [everyone])
    assert len(graph.compliance_policy_assignments(policy["id"])) == 1
    graph.assign_compliance_policy(policy["id"], [])
    assert graph.compliance_policy_assignments(policy["id"]) == []


def test_assign_refuses_a_target_the_project_does_not_use():
    intune, graph = make()
    policy = created(graph)
    bad = {
        "@odata.type": "#microsoft.graph.deviceCompliancePolicyAssignment",
        "target": {"@odata.type": "microsoft.graph.organizationalUnitAssignmentTarget"},
    }
    with pytest.raises(AssertionError):
        graph.assign_compliance_policy(policy["id"], [bad])


@pytest.mark.parametrize("bad", ["../x", "a/b", "", "..", "a b", "x?y"])
def test_ids_are_checked_before_any_url_is_built(bad):
    intune, graph = make()
    before = list(intune.calls)
    for call in (
        lambda: graph.compliance_policy(bad),
        lambda: graph.patch_compliance_policy(bad, []),
        lambda: graph.compliance_policy_assignments(bad),
        lambda: graph.assign_compliance_policy(bad, []),
    ):
        with pytest.raises(ValueError, match="error.bad_id"):
            call()
    assert intune.calls == before


@pytest.mark.parametrize(
    "switch, action",
    [
        ("refuse_compliance_create", lambda g, p: created(g)),
        (
            "refuse_compliance_patch",
            lambda g, p: g.patch_compliance_policy(p, RANGES),
        ),
        ("refuse_compliance_assign", lambda g, p: g.assign_compliance_policy(p, [])),
    ],
)
def test_refusal_switches_answer_403(switch, action):
    intune, graph = make()
    policy = created(graph)
    setattr(intune, switch, True)
    with pytest.raises(GraphError) as error:
        action(graph, policy["id"])
    assert error.value.status == 403


UNKNOWN = "00000000-0000-0000-0000-000000000000"


def test_an_unknown_policy_answers_404():
    _, graph = make()
    for call in (
        lambda: graph.compliance_policy(UNKNOWN),
        lambda: graph.patch_compliance_policy(UNKNOWN, RANGES),
        lambda: graph.assign_compliance_policy(UNKNOWN, []),
    ):
        with pytest.raises(GraphError) as error:
            call()
        assert error.value.status == 404


@pytest.mark.parametrize(
    "target",
    [
        {"@odata.type": "#microsoft.graph.groupAssignmentTarget"},
        {"@odata.type": "#microsoft.graph.groupAssignmentTarget", "groupId": "nope"},
        {"@odata.type": "#microsoft.graph.exclusionGroupAssignmentTarget", "groupId": "nope"},
    ],
)
def test_assign_refuses_a_group_target_without_a_guid(target):
    _, graph = make()
    policy = created(graph)
    item = {"@odata.type": "#microsoft.graph.deviceCompliancePolicyAssignment", "target": target}
    with pytest.raises(AssertionError):
        graph.assign_compliance_policy(policy["id"], [item])


def test_patch_with_another_body_shape_is_refused_by_the_fake():
    intune, graph = make()
    policy = created(graph)
    with pytest.raises(AssertionError):
        graph.request(
            "PATCH",
            f"/deviceManagement/deviceCompliancePolicies/{policy['id']}",
            json={"validOperatingSystemBuildRanges": RANGES},
        )
