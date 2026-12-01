"""Loading the Windows Update status reports and the device contacts, against the fake Intune."""

import json
from datetime import UTC, datetime

import pytest

from iafd import scripttemplates, windowsversionsweb
from iafd.graph import Graph, GraphError

from .fake_intune import BASE, FakeIntune

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def report(build: str) -> str:
    return json.dumps({"DisplayVersion": "24H2", "Build": build, "LastUpdateKB": "KB5072033"})


def state(device: str, build: str, updated: str) -> dict:
    return {
        "device": device,
        "preRemediationDetectionScriptOutput": report(build),
        "lastStateUpdateDateTime": updated,
    }


@pytest.fixture
def intune():
    return FakeIntune()


@pytest.fixture
def graph(intune):
    graph = Graph(lambda: "test-token", BASE, transport=intune.transport(), sleep=lambda _: None)
    yield graph
    graph.close()


def marked(intune, name, states):
    return intune.add_health_script(name, scripttemplates.render("windows_update"), states=states)


def test_reports_come_from_marked_scripts_only(intune, graph):
    marked(intune, "wu", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    intune.add_health_script(
        "up",
        scripttemplates.render("uptime"),
        states=[state("dev-1", "26100.1", "2026-11-28T07:30:00Z")],
    )
    found = windowsversionsweb.status_reports(graph, NOW)
    assert list(found) == ["dev-1"]
    assert found["dev-1"]["reported_at"].startswith("2026-11-28")


def test_the_newest_report_wins_across_two_scripts(intune, graph):
    marked(intune, "old", [state("dev-1", "26100.7000", "2026-11-20T07:30:00Z")])
    marked(intune, "new", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    found = windowsversionsweb.status_reports(graph, NOW)
    assert found["dev-1"]["reported_at"].startswith("2026-11-28")


def test_a_script_listed_without_content_is_read_on_its_own(intune, graph):
    marked(intune, "wu", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    intune.list_without_content = True
    found = windowsversionsweb.status_reports(graph, NOW)
    assert list(found) == ["dev-1"]
    assert any(
        method == "GET" and path.startswith("/deviceManagement/deviceHealthScripts/")
        for method, path in intune.calls
    )


def test_the_inventory_asks_for_the_contact_fields(intune, graph):
    intune.add_device("PC-1", "ana.martin@contoso.com", [])
    seen = []
    original = graph.get_all

    def spy(path, params=None):
        seen.append((path, params))
        return original(path, params)

    graph.get_all = spy
    devices = graph.managed_devices()
    select = next(p["$select"] for path, p in seen if path.endswith("/managedDevices"))
    for field in ("userDisplayName", "emailAddress", "skuFamily"):
        assert field in select
    assert devices[0]["userDisplayName"] == "ana.martin"
    assert devices[0]["emailAddress"] == "ana.martin@contoso.com"
    assert devices[0]["skuFamily"] == "Enterprise"


def test_two_reports_with_the_same_time_keep_the_first_found(intune, graph):
    stamp = "2026-11-28T07:30:00Z"
    marked(intune, "first", [state("dev-1", "26100.1111", stamp)])
    marked(intune, "second", [state("dev-1", "26100.2222", stamp)])
    found = windowsversionsweb.status_reports(graph, NOW)
    assert found["dev-1"]["build"] == "26100.1111"


def test_a_failing_script_list_propagates(intune, graph):
    def broken():
        raise GraphError(500, "boom", "")

    graph.health_scripts = broken
    with pytest.raises(GraphError):
        windowsversionsweb.status_reports(graph, NOW)


def test_failing_states_of_one_script_propagate(intune, graph):
    marked(intune, "ok", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    bad = marked(intune, "bad", [])
    original = graph.health_script_states

    def states(script_id):
        if script_id == bad["id"]:
            raise GraphError(500, "boom", "")
        return original(script_id)

    graph.health_script_states = states
    with pytest.raises(GraphError):
        windowsversionsweb.status_reports(graph, NOW)


def test_a_script_with_an_invalid_id_is_skipped_without_a_request(intune, graph):
    marked(intune, "wu", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    odd = {"id": "../x", "detectionScriptContent": None}
    original = graph.health_scripts
    graph.health_scripts = lambda: [odd, *original()]
    intune.calls.clear()
    found = windowsversionsweb.status_reports(graph, NOW)
    assert list(found) == ["dev-1"]
    assert not any("x" == path.rsplit("/", 1)[-1] for _, path in intune.calls)


def test_a_script_listed_with_null_content_is_read_on_its_own(intune, graph):
    marked(intune, "wu", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    intune.list_null_content = True
    assert list(windowsversionsweb.status_reports(graph, NOW)) == ["dev-1"]
