"""Winget applications over HTTP, against the fake Intune: deployed from the catalog,
found again by their marker, moved to the latest version; and the daily check."""

import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from iafd import wingetapp

from .demo import build


class FakeIndex:
    def __init__(self):
        self.version = "2.47.1"

    def lookup(self, package_id):
        if package_id.casefold() != "git.git":
            return None
        return {"id": "Git.Git", "name": "Git", "moniker": "git", "version": self.version}


@pytest.fixture
def client():
    with TestClient(build()) as test_client:
        test_client.headers["X-IAFD"] = "1"
        index = FakeIndex()
        test_client.app.state.win32.sources = SimpleNamespace(index=index)
        test_client.index = index
        yield test_client


def wait(client, job_id, states):
    for _ in range(200):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["state"] in states:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job stuck in {job['state']}")


def deployed(client, **body) -> dict:
    started = client.post(
        "/api/winget/apps", json={"package_id": "git.git", "scope": "machine", **body}
    )
    assert started.status_code == 200, started.text
    job = wait(client, started.json()["id"], {"done", "error"})
    assert job["state"] == "done", job
    return job


def test_a_package_of_the_catalog_is_deployed_as_a_winget_application(client):
    job = deployed(client, locale="fr-FR", rollout="none")
    app_id = job["result"]["outcome"]["app_id"]
    app = client.app.state.intune.apps[app_id]
    assert app["displayName"] == "winget - Git (Git.Git)"
    assert app["displayVersion"] == "2.47.1"
    assert wingetapp.config_of(app)["locale"] == "fr-FR"
    listed = client.get("/api/winget/apps").json()["items"]
    assert [(item["id"], item["target"], item["behind"]) for item in listed] == [
        (app_id, "2.47.1", False)
    ]


def test_a_package_the_catalog_does_not_have_is_refused(client):
    answer = client.post("/api/winget/apps", json={"package_id": "Nope.Nope", "scope": "machine"})
    assert answer.status_code == 404
    bad = client.post("/api/winget/apps", json={"package_id": "../x", "scope": "machine"})
    assert bad.status_code == 400
    locale = client.post(
        "/api/winget/apps", json={"package_id": "Git.Git", "scope": "machine", "locale": "fr; x"}
    )
    assert locale.status_code == 400


def test_an_application_moves_to_the_latest_version_of_the_catalog(client):
    app_id = deployed(client)["result"]["outcome"]["app_id"]
    client.index.version = "2.48.0"
    assert client.get("/api/winget/apps").json()["items"][0]["behind"] is True
    moved = client.post(f"/api/winget/apps/{app_id}/latest").json()
    assert moved == {"target": "2.48.0", "changed": True}
    app = client.app.state.intune.apps[app_id]
    assert app["displayVersion"] == "2.48.0"
    assert wingetapp.config_of(app)["target"] == "2.48.0"
    again = client.post(f"/api/winget/apps/{app_id}/latest").json()
    assert again["changed"] is False


def test_an_application_that_is_not_a_winget_one_is_not_moved(client):
    assert client.post("/api/winget/apps/app-3/latest").status_code == 404


def test_the_daily_check_moves_every_winget_application(client):
    app_id = deployed(client)["result"]["outcome"]["app_id"]
    client.index.version = "2.49.0"
    started = client.post("/api/automations/winget_apps/run")
    assert started.status_code == 202, started.text
    check = client.app.state.automations.get("winget_apps").check
    for _ in range(200):
        if not check.running:
            break
        time.sleep(0.02)
    run = client.get("/api/automations/runs").json()["runs"][0]
    assert (run["automation"], run["result"], run["count"]) == ("winget_apps", "done", 1)
    assert client.app.state.intune.apps[app_id]["displayVersion"] == "2.49.0"


def test_bad_groups_are_refused_before_anything_starts(client):
    bad = {
        "package_id": "Git.Git",
        "scope": "machine",
        "pilot": {"targets": [{"type": "group", "id": "nope"}]},
    }
    answer = client.post("/api/winget/apps", json=bad)
    assert answer.status_code == 400


def test_an_excluded_package_is_left_at_its_version(client):
    app_id = deployed(client)["result"]["outcome"]["app_id"]
    saved = client.put("/api/automations/settings", json={"winget_excluded": ["git.git"]})
    assert saved.status_code == 200, saved.text
    client.index.version = "2.49.0"
    assert client.post("/api/automations/winget_apps/run").status_code == 202
    check = client.app.state.automations.get("winget_apps").check
    for _ in range(200):
        if not check.running:
            break
        time.sleep(0.02)
    assert client.app.state.intune.apps[app_id]["displayVersion"] == "2.47.1"
    bad = client.put("/api/automations/settings", json={"winget_excluded": ["../x"]})
    assert bad.status_code == 400


def test_two_people_leave_out_two_applications_and_both_stay_out(client):
    first = client.put("/api/winget/excluded", json={"package_id": "Git.Git", "excluded": True})
    assert first.json() == {"excluded": ["Git.Git"]}
    second = client.put(
        "/api/winget/excluded", json={"package_id": "VideoLAN.VLC", "excluded": True}
    )
    assert second.json() == {"excluded": ["Git.Git", "VideoLAN.VLC"]}
    back = client.put("/api/winget/excluded", json={"package_id": "git.git", "excluded": False})
    assert back.json() == {"excluded": ["VideoLAN.VLC"]}
    assert (
        client.put(
            "/api/winget/excluded", json={"package_id": "../x", "excluded": True}
        ).status_code
        == 400
    )
    assert client.put("/api/winget/excluded", json={"package_id": "Git.Git"}).status_code == 400
