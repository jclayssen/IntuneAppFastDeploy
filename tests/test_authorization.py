"""What the server checks itself before it acts for the signed-in person.

The interface hides what a person cannot do; these checks hold whatever it shows.
"""

import pytest
from fastapi.testclient import TestClient

from iafd import removal, updaterule

from .demo import build
from .test_web import wait

EXE = b"MZ" + b"\x00" * 4096


@pytest.fixture
def client():
    with TestClient(build()) as test_client:
        test_client.headers["X-IAFD"] = "1"
        yield test_client


def error_of(response) -> str:
    return response.json()["error"]["code"]


# ------------------------------------------- signed in, without the applications of Intune


def test_an_analysis_from_a_link_needs_the_applications_of_intune(client, monkeypatch):
    """Someone of the tenant without an Intune role gets nothing downloaded for them."""
    fetched = []
    monkeypatch.setattr("iafd.web.download", lambda *args, **kwargs: fetched.append(args))
    client.app.state.intune.no_intune_role = True

    response = client.post("/api/analyze", json={"url": "https://example.test/setup.exe"})

    assert response.status_code == 403
    assert error_of(response) == "error.graph_forbidden"
    assert fetched == []


def test_an_uploaded_installer_needs_the_applications_of_intune(client):
    client.app.state.intune.no_intune_role = True

    response = client.post("/api/analyze/upload", files={"file": ("setup.exe", EXE)}, data={})

    assert response.status_code == 403
    assert error_of(response) == "error.graph_forbidden"


def test_the_package_is_only_handed_to_who_reads_the_applications_of_intune(client):
    started = client.post("/api/analyze/upload", files={"file": ("setup.exe", EXE)}, data={})
    job = wait(client, started.json()["id"], {"ready", "error"})
    assert job["state"] == "ready", job
    client.app.state.intune.no_intune_role = True

    response = client.get(f"/api/jobs/{job['id']}/intunewin")

    assert response.status_code == 403
    assert error_of(response) == "error.graph_forbidden"


def test_the_probe_is_the_documented_read_of_the_applications(client):
    """GET mobileApps with no query, as the Graph reference gives it: before the analysis."""
    intune = client.app.state.intune
    intune.calls.clear()
    intune.list_params.clear()

    client.post("/api/analyze/upload", files={"file": ("setup.exe", EXE)}, data={})

    assert intune.calls[0] == ("GET", "")
    assert intune.list_params[0] == {}


def test_an_upload_without_the_applications_of_intune_is_refused_before_its_body_is_read(client):
    """The body would be spooled to disk before the route runs: the check comes first."""
    read = []

    def chunks():
        read.append(1)
        yield b"x" * 1024

    client.app.state.intune.no_intune_role = True
    response = client.post(
        "/api/analyze/upload",
        content=chunks(),
        headers={"Content-Type": "multipart/form-data; boundary=b"},
    )

    assert response.status_code == 403
    assert error_of(response) == "error.graph_forbidden"
    assert read == []


def test_an_intune_failure_refuses_an_upload_before_its_body_is_read(client):
    """Graph failing (not refusing) is answered by the middleware as the routes answer it."""
    read = []

    def chunks():
        read.append(1)
        yield b"x" * 1024

    client.app.state.intune.refuse_app_list = True
    response = client.post(
        "/api/analyze/upload",
        content=chunks(),
        headers={"Content-Type": "multipart/form-data; boundary=b"},
    )

    assert response.status_code == 502
    assert response.json()["error"] == {"code": "error.graph", "detail": "Unavailable: "}
    assert read == []


# ------------------------------------------- applications that belong to a rule


def rule_apps(client) -> list[dict]:
    intune = client.app.state.intune
    return [
        intune.add_app(displayName="Removal - Java 8", publisher=removal.PUBLISHER),
        intune.add_app(displayName="Update - Git.Git (machine)", publisher=updaterule.PUBLISHER),
    ]


@pytest.mark.parametrize(
    ("method", "action", "body"),
    [
        ("PUT", "rollout", {"name": "x", "pilot": {"targets": [{"type": "allDevices"}]}}),
        ("PUT", "advanced", {}),
        ("POST", "promote", None),
        ("POST", "apply", None),
        ("POST", "uninstall", {"targets": [{"type": "allDevices"}], "confirm": "x"}),
    ],
)
def test_the_application_of_a_rule_is_left_to_its_rule(client, method, action, body):
    """Its rule assigns it and ends it: groups, settings and removals stay with the rule."""
    removal_app, update_app = rule_apps(client)
    intune = client.app.state.intune

    for app, code in ((removal_app, "error.app_is_removal"), (update_app, "error.app_is_update")):
        before = list(intune.assignments.get(app["id"], []))
        response = client.request(method, f"/api/apps/{app['id']}/{action}", json=body)
        assert response.status_code == 400, (action, response.text)
        assert error_of(response) == code
        assert intune.assignments.get(app["id"], []) == before


def test_the_page_of_a_removal_rule_app_says_so(client):
    removal_app, _ = rule_apps(client)

    detail = client.get(f"/api/apps/{removal_app['id']}").json()

    assert detail["removal_rule"] is True


def test_an_update_of_the_application_of_a_rule_is_refused_before_the_analysis(client, monkeypatch):
    fetched = []
    monkeypatch.setattr("iafd.web.download", lambda *args, **kwargs: fetched.append(args))
    removal_app, update_app = rule_apps(client)

    for app, code in ((removal_app, "error.app_is_removal"), (update_app, "error.app_is_update")):
        link = client.post(
            "/api/analyze", json={"url": "https://example.test/setup.exe", "app_id": app["id"]}
        )
        upload = client.post(
            "/api/analyze/upload", files={"file": ("setup.exe", EXE)}, data={"app_id": app["id"]}
        )
        for response in (link, upload):
            assert response.status_code == 400, response.text
            assert error_of(response) == code
    assert fetched == []


def test_a_new_version_does_not_replace_the_application_of_a_rule(client, monkeypatch):
    """Even when the review was opened on it before the check existed (a job still held)."""
    removal_app, _ = rule_apps(client)
    monkeypatch.setattr("iafd.publish.refuse_rule_app", lambda *args: None)
    started = client.post(
        "/api/analyze/upload",
        files={"file": ("setup.exe", EXE)},
        data={"app_id": removal_app["id"]},
    )
    job = wait(client, started.json()["id"], {"ready", "error"})
    monkeypatch.undo()
    assert job["state"] == "ready", job
    form = {**job["result"]["form"], "mode": "supersede", "rollout": "none", "version": "2.0"}

    response = client.post(f"/api/jobs/{job['id']}/publish", json=form)

    assert response.status_code == 400
    assert error_of(response) == "error.app_is_removal"


# ------------------------------------------- removing an application from devices


def test_removing_an_application_from_devices_needs_its_name_typed(client):
    intune = client.app.state.intune
    app = intune.add_app(displayName="Contoso Viewer", publisher="Contoso")
    targets = [{"type": "allDevices"}]

    for typed in (None, "", "contoso viewer", "Contoso"):
        response = client.post(
            f"/api/apps/{app['id']}/uninstall", json={"targets": targets, "confirm": typed}
        )
        assert response.status_code == 400, typed
        assert error_of(response) == "error.app_confirm"
    assert not any(a.get("intent") == "uninstall" for a in intune.assignments.get(app["id"], []))

    response = client.post(
        f"/api/apps/{app['id']}/uninstall", json={"targets": targets, "confirm": "Contoso Viewer"}
    )
    assert response.status_code == 200, response.text
    assert any(a.get("intent") == "uninstall" for a in intune.assignments[app["id"]])

    # Stopping removes nothing from the devices: no name to type.
    stopped = client.post(f"/api/apps/{app['id']}/uninstall", json={"targets": []})
    assert stopped.status_code == 200, stopped.text
    assert not any(a.get("intent") == "uninstall" for a in intune.assignments[app["id"]])


def test_a_protected_application_is_not_removed_from_devices(client):
    app = client.app.state.intune.add_app(displayName="Microsoft Edge", publisher="Microsoft")

    response = client.post(
        f"/api/apps/{app['id']}/uninstall",
        json={"targets": [{"type": "allDevices"}], "confirm": "Microsoft Edge"},
    )

    assert response.status_code == 400
    assert error_of(response) == "error.removal_protected"


def test_removing_from_devices_checks_the_identifier_first(client):
    intune = client.app.state.intune
    intune.calls.clear()

    response = client.post("/api/apps/bad%3F%24x/uninstall", json={"targets": []})

    assert error_of(response) == "error.bad_id"
    assert intune.calls == []


def test_only_a_win32_application_is_removed_from_devices(client):
    intune = client.app.state.intune
    app = intune.add_app(displayName="Store App")
    intune.apps[app["id"]]["@odata.type"] = "#microsoft.graph.winGetApp"

    response = client.post(
        f"/api/apps/{app['id']}/uninstall",
        json={"targets": [{"type": "allDevices"}], "confirm": "Store App"},
    )

    assert response.status_code == 400
    assert error_of(response) == "error.not_win32"
    assert intune.assignments.get(app["id"], []) == []


# ------------------------------------------- who saved the groups


def test_saved_groups_say_who_saved_them_and_when(client):
    """They are assigned later, maybe by another administrator: the page says whose they are."""
    saved = client.put("/api/apps/app-2/rollout", json={"name": "7-Zip"})
    assert saved.status_code == 200, saved.text

    rollout = client.get("/api/apps/app-2").json()["rollout"]

    assert rollout["saved_by"] == "admin@example.test"
    assert rollout["saved_at"].startswith("20")


def test_groups_chosen_when_publishing_a_new_application_name_who_published_it(client):
    started = client.post(
        "/api/analyze/upload",
        files={"file": ("npp.8.7.0.Installer.x64.exe", EXE)},
        data={"app_id": "app-3"},
    )
    job = wait(client, started.json()["id"], {"ready", "error"})
    assert job["state"] == "ready", job
    form = {**job["result"]["form"], "mode": "new", "rollout": "none", "version": "8.7.0"}
    form["detection"]["value"] = "8.7.0"

    published = client.post(f"/api/jobs/{job['id']}/publish", json=form)
    assert published.status_code == 200, published.text
    done = wait(client, job["id"], {"done", "ready"})
    assert done["state"] == "done", done

    new_id = done["result"]["outcome"]["app_id"]
    assert client.get(f"/api/apps/{new_id}").json()["rollout"]["saved_by"] == "admin@example.test"


def test_groups_never_saved_from_the_page_have_no_author(client):
    rollout = client.get("/api/apps/app-3").json()["rollout"]

    assert rollout["saved_by"] == "" and rollout["saved_at"] == ""
