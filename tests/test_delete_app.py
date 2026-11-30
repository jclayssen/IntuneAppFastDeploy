"""Deleting an application from Intune, from its page."""

import logging
import time

import pytest
from fastapi.testclient import TestClient

from iafd import appmodel, publish, removal, updaterule
from iafd.appmodel import FormError
from iafd.graph import Graph, GraphError
from iafd.store import RemovalStore, RolloutStore, StoreError, UpdateStore

from .demo import build
from .fake_intune import BASE, FakeIntune

DEPENDENCY = "#microsoft.graph.mobileAppDependency"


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
def removals(tmp_path):
    return RemovalStore(tmp_path / "config")


def delete(graph, store, removals, app_id, typed):
    return publish.delete_app(graph, store, removals, app_id, typed)


def supersede(intune, newer, older):
    intune.relationships[newer["id"]] = [
        {
            "@odata.type": appmodel.SUPERSEDENCE,
            "targetId": older["id"],
            "supersedenceType": "update",
        }
    ]


def depend(intune, parent, child):
    intune.relationships[parent["id"]] = [
        {"@odata.type": DEPENDENCY, "targetId": child["id"], "dependencyType": "autoInstall"}
    ]


def test_an_app_is_deleted_once_its_exact_name_is_typed(intune, graph, store, removals):
    app = intune.add_app(displayName="Old tool", displayVersion="1.0")
    store.set(app["id"], "Old tool", None, None)

    result = delete(graph, store, removals, app["id"], "  Old tool ")

    assert app["id"] not in intune.apps
    assert not store.has(app["id"])
    assert result == {"deleted": app["id"], "name": "Old tool", "unlinked": []}


@pytest.mark.parametrize("typed", ["", "   ", "old tool", "Old", "Old tool 1.0"])
def test_a_name_that_is_not_exactly_the_apps_deletes_nothing(intune, graph, store, removals, typed):
    app = intune.add_app(displayName="Old tool")

    with pytest.raises(FormError) as refused:
        delete(graph, store, removals, app["id"], typed)

    assert str(refused.value) == "error.app_confirm"
    assert app["id"] in intune.apps
    assert ("DELETE", f"/{app['id']}") not in intune.calls


def test_an_app_that_is_not_win32_is_refused(intune, graph, store, removals):
    app = intune.add_app(**{"@odata.type": "#microsoft.graph.winGetApp", "displayName": "Store"})

    with pytest.raises(FormError) as refused:
        delete(graph, store, removals, app["id"], "Store")

    assert str(refused.value) == "error.not_win32"
    assert app["id"] in intune.apps


def test_the_application_of_a_removal_rule_is_left_to_its_rule(intune, graph, store, removals):
    """Its rule would lose its application: the rule is ended from Removals instead."""
    named = intune.add_app(displayName="Removal - Java 8", publisher=removal.PUBLISHER)
    renamed = intune.add_app(displayName="Renamed in the portal", publisher=removal.PUBLISHER)
    removals.save({"id": "r1", "app_id": renamed["id"], "names": ["Java 8"]})

    for app in (named, renamed):
        with pytest.raises(FormError) as refused:
            delete(graph, store, removals, app["id"], app["displayName"])
        assert str(refused.value) == "error.app_is_removal"
        assert app["id"] in intune.apps


def test_the_application_of_an_update_rule_is_left_to_its_rule(
    intune, graph, store, removals, tmp_path
):
    """Its rule would lose its application: the rule is ended from Updates instead."""
    updates = UpdateStore(tmp_path / "config")
    named = intune.add_app(displayName="Update - Git.Git (machine)", publisher=updaterule.PUBLISHER)
    renamed = intune.add_app(displayName="Renamed in the portal", publisher=updaterule.PUBLISHER)
    updates.save({"id": renamed["id"], "app_id": renamed["id"], "package_id": "Git.Git"})

    assert publish.update_rule_of(named, updates) == {"id": None}
    assert publish.update_rule_of(renamed, updates) == {"id": renamed["id"]}
    assert publish.update_rule_of(intune.add_app(displayName="Update - x"), updates) is None
    with pytest.raises(FormError) as refused:
        publish.delete_app(graph, store, removals, renamed["id"], renamed["displayName"], updates)
    assert str(refused.value) == "error.app_is_update"
    assert renamed["id"] in intune.apps
    # No stored rule holds it (its rule ended without deleting it): it can go.
    publish.delete_app(graph, store, removals, named["id"], named["displayName"], updates)
    assert named["id"] not in intune.apps


def test_an_older_version_is_unlinked_from_the_newer_one_before_it_goes(
    intune, graph, store, removals
):
    old = intune.add_app(displayName="App", displayVersion="1.0")
    other = intune.add_app(displayName="App", displayVersion="0.9")
    newer = intune.add_app(displayName="App 2", displayVersion="2.0")
    intune.relationships[newer["id"]] = [
        {"@odata.type": appmodel.SUPERSEDENCE, "targetId": old["id"], "supersedenceType": "update"},
        {
            "@odata.type": appmodel.SUPERSEDENCE,
            "targetId": other["id"],
            "supersedenceType": "update",
        },
    ]

    result = delete(graph, store, removals, old["id"], "App")

    assert old["id"] not in intune.apps
    # The newer version keeps superseding what it superseded, but this one.
    assert [item["targetId"] for item in intune.relationships[newer["id"]]] == [other["id"]]
    assert intune.relationships[newer["id"]][0]["supersedenceType"] == "update"
    assert result["unlinked"] == [{"id": newer["id"], "name": "App 2", "version": "2.0"}]


def test_the_newest_version_drops_its_own_links_and_the_older_one_stays(
    intune, graph, store, removals
):
    old = intune.add_app(displayName="App 1")
    newer = intune.add_app(displayName="App 2")
    supersede(intune, newer, old)

    delete(graph, store, removals, newer["id"], "App 2")

    assert newer["id"] not in intune.apps
    assert old["id"] in intune.apps
    links = [call for call in intune.calls if call[1].endswith("/updateRelationships")]
    assert links == [("POST", f"/{newer['id']}/updateRelationships")]
    assert intune.calls.index(links[0]) < intune.calls.index(("DELETE", f"/{newer['id']}"))


def test_an_app_that_depends_on_another_drops_that_dependency_first(intune, graph, store, removals):
    runtime = intune.add_app(displayName="Runtime")
    app = intune.add_app(displayName="Tool")
    depend(intune, app, runtime)

    delete(graph, store, removals, app["id"], "Tool")

    assert app["id"] not in intune.apps
    assert runtime["id"] in intune.apps


def test_an_app_another_app_depends_on_is_refused(intune, graph, store, removals):
    """Removing the dependency would change how the other app installs: not done here."""
    runtime = intune.add_app(displayName="Runtime")
    tool = intune.add_app(displayName="Tool", displayVersion="3.1")
    depend(intune, tool, runtime)

    with pytest.raises(FormError) as refused:
        delete(graph, store, removals, runtime["id"], "Runtime")

    assert str(refused.value) == "error.app_needed_by"
    assert refused.value.detail == "Tool 3.1"
    assert runtime["id"] in intune.apps
    assert not [call for call in intune.calls if call[0] != "GET"]


def test_the_links_come_back_when_intune_refuses_the_deletion(intune, graph, store, removals):
    old = intune.add_app(displayName="App 1")
    middle = intune.add_app(displayName="App 2")
    newer = intune.add_app(displayName="App 3")
    supersede(intune, middle, old)
    supersede(intune, newer, middle)
    store.set(middle["id"], "App 2", None, None)
    before = {key: list(value) for key, value in intune.relationships.items()}
    intune.refuse_app_delete = True

    with pytest.raises(GraphError):
        delete(graph, store, removals, middle["id"], "App 2")

    assert middle["id"] in intune.apps
    assert store.has(middle["id"])
    assert intune.relationships == before


def test_a_failed_relink_does_not_hide_the_refusal(intune, graph, store, removals, caplog):
    old = intune.add_app(displayName="App 1")
    newer = intune.add_app(displayName="App 2")
    supersede(intune, newer, old)
    intune.refuse_app_delete = True
    intune.refuse_relationship_update_after = 1  # the first change goes through, not the next

    with pytest.raises(GraphError) as refused, caplog.at_level(logging.WARNING, "iafd.apps"):
        delete(graph, store, removals, newer["id"], "App 2")

    assert refused.value.status == 403
    assert "not put back" in caplog.text


def test_a_failure_halfway_puts_back_the_links_already_changed(intune, graph, store, removals):
    """The second newer version refuses: the first one gets its link back."""
    old = intune.add_app(displayName="App 1")
    first = intune.add_app(displayName="App 2")
    second = intune.add_app(displayName="App 2 bis")
    supersede(intune, first, old)
    supersede(intune, second, old)
    before = {key: list(value) for key, value in intune.relationships.items()}
    intune.refuse_relationship_update_for = {second["id"]}

    with pytest.raises(GraphError):
        delete(graph, store, removals, old["id"], "App 1")

    assert old["id"] in intune.apps
    assert intune.relationships == before
    assert ("DELETE", f"/{old['id']}") not in intune.calls


def test_a_link_is_put_back_even_when_its_change_answered_an_error(intune, graph, store, removals):
    """Intune may apply a change and still answer an error: the link is sent back anyway."""
    old = intune.add_app(displayName="App 1")
    newer = intune.add_app(displayName="App 2")
    supersede(intune, newer, old)
    before = {key: list(value) for key, value in intune.relationships.items()}
    intune.error_after_relationship_update_for = {newer["id"]}

    with pytest.raises(GraphError):
        delete(graph, store, removals, old["id"], "App 1")

    assert intune.relationships == before


def test_an_identifier_from_graph_that_is_not_one_changes_nothing(intune, graph, store, removals):
    app = intune.add_app(displayName="App 1")
    intune.relationships["not an id"] = [
        {"@odata.type": appmodel.SUPERSEDENCE, "targetId": app["id"], "supersedenceType": "update"}
    ]

    with pytest.raises(FormError) as refused:
        delete(graph, store, removals, app["id"], "App 1")

    assert str(refused.value) == "error.bad_id"
    assert app["id"] in intune.apps
    assert not [call for call in intune.calls if call[0] != "GET"]


def test_an_unwritable_config_folder_does_not_turn_a_deletion_into_an_error(
    intune, graph, store, removals, monkeypatch, caplog
):
    app = intune.add_app(displayName="Old tool")

    def refuse(_app_id):
        raise StoreError("error.config_not_writable")

    monkeypatch.setattr(store, "delete", refuse)
    with caplog.at_level(logging.WARNING, "iafd.apps"):
        result = delete(graph, store, removals, app["id"], "Old tool")

    assert result["deleted"] == app["id"]
    assert app["id"] not in intune.apps
    assert "config" in caplog.text


# ------------------------------------------------------------------ through the web


@pytest.fixture
def client():
    with TestClient(build()) as test_client:
        test_client.headers["X-IAFD"] = "1"
        yield test_client


def test_an_app_is_deleted_from_its_page_and_leaves_the_list(client, caplog):
    apps = client.get("/api/apps").json()["apps"]
    notepad = next(app for app in apps if app["name"] == "Notepad++")

    with caplog.at_level(logging.INFO, "iafd.apps"):
        response = client.post(f"/api/apps/{notepad['id']}/delete", json={"confirm": "Notepad++"})

    assert response.status_code == 200
    assert response.json()["name"] == "Notepad++"
    assert notepad["id"] not in [app["id"] for app in client.get("/api/apps").json()["apps"]]
    # Who deleted what stays in the container log.
    assert "Notepad++" in caplog.text and "admin@example.test" in caplog.text


def test_a_wrong_name_is_refused_with_a_translatable_error(client):
    apps = client.get("/api/apps").json()["apps"]
    notepad = next(app for app in apps if app["name"] == "Notepad++")

    response = client.post(f"/api/apps/{notepad['id']}/delete", json={"confirm": "notepad"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "error.app_confirm"


def test_deleting_needs_the_anti_csrf_header_and_a_clean_identifier(client):
    assert client.post("/api/apps/bad%3F%24x/delete", json={"confirm": "x"}).json()["error"][
        "code"
    ] == ("error.bad_id")
    del client.headers["X-IAFD"]
    response = client.post("/api/apps/app-1/delete", json={"confirm": "x"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "error.csrf"


def test_the_page_of_a_removal_rule_app_offers_no_deletion_and_the_server_refuses_it(client):
    intune = client.app.state.intune
    rule_app = intune.add_app(displayName="Removal - Java 8", publisher=removal.PUBLISHER)

    assert client.get(f"/api/apps/{rule_app['id']}").json()["removal_rule"] is True
    response = client.post(
        f"/api/apps/{rule_app['id']}/delete", json={"confirm": "Removal - Java 8"}
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "error.app_is_removal"
    assert rule_app["id"] in intune.apps


def test_the_page_of_an_update_rule_app_points_to_its_rule_and_offers_no_deletion(client):
    intune = client.app.state.intune
    named = intune.add_app(displayName="Update - Git.Git (machine)", publisher=updaterule.PUBLISHER)
    answer = client.post(
        "/api/updates/push",
        json={
            "packages": [{"id": "Notepad++.Notepad++", "scope": "machine", "device_ids": ["dev-3"]}]
        },
    )
    assert answer.status_code == 200, answer.text
    for _ in range(200):
        job = client.get(f"/api/jobs/{answer.json()['id']}").json()
        if job["state"] in ("done", "error"):
            break
        time.sleep(0.05)
    rule_id = job["result"]["packages"][0]["rule_id"]
    intune.apps[rule_id]["displayName"] = "Renamed in the portal"

    detail = client.get(f"/api/apps/{named['id']}").json()
    assert detail["update_rule"] == {"id": None} and detail["removal_rule"] is False
    assert client.get(f"/api/apps/{rule_id}").json()["update_rule"] == {"id": rule_id}
    response = client.post(f"/api/apps/{rule_id}/delete", json={"confirm": "Renamed in the portal"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "error.app_is_update"
    assert rule_id in intune.apps


def test_the_page_lists_what_the_app_depends_on(client):
    intune = client.app.state.intune
    runtime = intune.add_app(displayName="Runtime", displayVersion="8.0")
    tool = intune.add_app(displayName="Tool")
    depend(intune, tool, runtime)

    detail = client.get(f"/api/apps/{tool['id']}").json()

    assert detail["removal_rule"] is False and detail["update_rule"] is None
    assert detail["depends_on"] == [{"id": runtime["id"], "name": "Runtime", "version": "8.0"}]


def test_intune_refusing_the_deletion_reaches_the_page_as_a_graph_error(client):
    intune = client.app.state.intune
    app = intune.add_app(displayName="Locked")
    intune.refuse_app_delete = True

    response = client.post(f"/api/apps/{app['id']}/delete", json={"confirm": "Locked"})

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "error.graph_forbidden"
    assert app["id"] in intune.apps
