"""Device-group helpers shared by removals and updates, against the fake tenant."""

import logging

from iafd.devicegroups import ObjectIds, add_devices, delete_group, ensure_group
from iafd.graph import Graph

from .fake_intune import BASE, FakeIntune


def make():
    intune = FakeIntune()
    graph = Graph(lambda: "test-token", BASE, transport=intune.transport(), sleep=lambda _: None)
    return intune, graph


def group_of(graph):
    return ensure_group(graph, None, "Group", "Description", "iafd-test-group")


def patches(intune):
    return [call for call in intune.calls if call[0] == "PATCH"]


def test_ensure_group_creates_then_reuses():
    intune, graph = make()
    group = group_of(graph)
    assert group["name"] == "Group" and group["devices"] == []
    assert intune.groups[group["id"]]["nickname"] == "iafd-test-group"
    assert ensure_group(graph, group, "Other", "x", "iafd-other") is group
    assert len(intune.groups) == 1


def test_add_devices_batches_of_20():
    intune, graph = make()
    devices = [intune.add_device(f"PC-{n}", "a@x.test", []) for n in range(45)]
    group = group_of(graph)
    group, missing = add_devices(graph, group, devices, ObjectIds(graph), batch_size=20)
    assert missing == []
    assert len(patches(intune)) == 3
    assert len(intune.groups[group["id"]]["members"]) == 45
    assert len(group["devices"]) == 45


def test_add_devices_one_by_one_by_default():
    intune, graph = make()
    devices = [intune.add_device(f"PC-{n}", "a@x.test", []) for n in range(3)]
    group, _ = add_devices(graph, group_of(graph), devices, ObjectIds(graph))
    assert patches(intune) == []
    assert len([c for c in intune.calls if c[1].endswith("/members/$ref")]) == 3
    assert [d["name"] for d in group["devices"]] == ["PC-0", "PC-1", "PC-2"]


def test_add_devices_skips_known_and_reports_missing():
    intune, graph = make()
    first = intune.add_device("PC-1", "a@x.test", [])
    second = intune.add_device("PC-2", "a@x.test", [])
    nameless = {"id": "dev-x", "deviceName": "No-Entra"}
    ids = ObjectIds(graph)
    group, _ = add_devices(graph, group_of(graph), [first], ids)
    before = list(group["devices"])
    group2, missing = add_devices(graph, group, [first, second, nameless], ids, batch_size=20)
    assert missing == ["No-Entra"]
    assert group["devices"] == before  # the input group is not mutated
    assert [d["id"] for d in group2["devices"]] == ["dev-1", "dev-2"]


def test_batch_already_member_falls_back_one_by_one():
    intune, graph = make()
    devices = [intune.add_device(f"PC-{n}", "a@x.test", []) for n in range(3)]
    group = group_of(graph)
    intune.groups[group["id"]]["members"].add("obj-dev-2")  # known to Entra, not to the rule
    group, missing = add_devices(graph, group, devices, ObjectIds(graph), batch_size=20)
    assert missing == []
    assert len(patches(intune)) == 1
    assert intune.groups[group["id"]]["members"] == {"obj-dev-1", "obj-dev-2", "obj-dev-3"}


def test_object_ids_resolved_once():
    intune, graph = make()
    device = intune.add_device("PC-1", "a@x.test", [])
    ids = ObjectIds(graph)
    group, _ = add_devices(graph, group_of(graph), [device], ids)
    add_devices(graph, group, [{**device, "id": "dev-other"}], ids)
    assert len([c for c in intune.calls if c == ("GET", "/devices")]) == 1


def test_object_ids_without_entra_id():
    _, graph = make()
    assert ObjectIds(graph).of(None) is None


def test_graph_refuses_more_than_20_members():
    _, graph = make()
    try:
        graph.add_group_members("g", [f"o{n}" for n in range(21)])
    except ValueError:
        return
    raise AssertionError("21 members must be refused before any request")


def test_delete_group_deleted_and_none():
    intune, graph = make()
    group = group_of(graph)
    assert delete_group(graph, group, "rule-1") == ""
    assert intune.groups == {}
    assert delete_group(graph, None, "rule-1") == ""


def test_delete_group_404_is_quiet(caplog):
    _, graph = make()
    with caplog.at_level(logging.WARNING):
        assert delete_group(graph, {"id": "gone", "name": "Gone"}, "rule-1") == ""
    assert caplog.records == []


def test_delete_group_403_returns_name(caplog):
    intune, graph = make()
    intune.refuse_group_delete = True
    group = group_of(graph)
    with caplog.at_level(logging.WARNING):
        assert delete_group(graph, group, "rule-1") == "Group"
    assert "was not deleted (HTTP 403)" in caplog.text
