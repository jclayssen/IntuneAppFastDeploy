"""Automated applications over HTTP: a review prepared from a source, the automation kept
after the publication, then confirmed, changed and forgotten; against the fake Intune."""

import hashlib
import time

import pytest
from fastapi.testclient import TestClient

from iafd import win32record
from iafd.download import DownloadResult
from iafd.signature import Signer
from iafd.sources import Release

from .demo import build

NOTEPAD = "app-3"
CONTENT = b"MZ" + b"\x00" * 4096
SHA = hashlib.sha256(CONTENT).hexdigest()
URL = "https://github.com/notepad-plus-plus/releases/npp.8.7.0.Installer.x64.exe"
SIGNER = Signer("CN=Notepad++", "CN=CA", "b" * 64, "2028-01-01")


class FakeIndex:
    def search(self, query):
        return [
            {"id": "Notepad++.Notepad++", "name": "Notepad++", "moniker": "", "version": "8.7.0"}
        ]

    def editions(self, package_id):
        if package_id != "Notepad++.Notepad++":
            return None
        return {
            "channel": package_id,
            "language": "",
            "truncated": False,
            "channels": [{"id": package_id, "name": "Notepad++", "version": "8.7.0"}],
            "languages": [],
        }


class FakeSources:
    def __init__(self):
        self.index = FakeIndex()
        self.asked = []

    def resolve(self, source, languages):
        self.asked.append((source, languages))
        return Release(
            "winget", "8.7.0", URL, SHA, "exe", "2026-11-01", {"switches": {"silent": "/S"}}
        )


@pytest.fixture
def client():
    with TestClient(build()) as test_client:
        test_client.headers["X-IAFD"] = "1"
        web = test_client.app.state.win32
        web.sources = FakeSources()
        web.signer = lambda path, kind: SIGNER

        def fetch(url, job):
            path = job.work_dir / url.rsplit("/", 1)[-1]
            path.write_bytes(CONTENT)
            return DownloadResult(path, path.name, len(CONTENT), SHA, url)

        web.fetch = fetch
        yield test_client


def wait(client, job_id, states):
    for _ in range(200):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["state"] in states:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job stuck in {job['state']}")


def error_of(answer) -> str:
    return answer.json()["error"]["code"]


SOURCE = {"type": "winget", "package_id": "Notepad++.Notepad++"}


def prepared(client, **body):
    started = client.post("/api/automations/win32/start", json={"source": SOURCE, **body})
    assert started.status_code == 200, started.text
    job = wait(client, started.json()["id"], {"ready", "error"})
    assert job["state"] == "ready", job
    return job


def publish(client, job, **changes):
    form = {**job["result"]["form"], "mode": "supersede", "rollout": "pilot", **changes}
    started = client.post(f"/api/jobs/{job['id']}/publish", json=form)
    assert started.status_code == 200, started.text
    done = wait(client, job["id"], {"done", "ready", "error"})
    assert done["state"] == "done", done
    return done


def test_the_winget_catalog_is_searched_and_its_editions_listed(client):
    found = client.get("/api/sources/winget", params={"q": "notepad"}).json()["items"]
    assert found[0]["id"] == "Notepad++.Notepad++"
    editions = client.get("/api/sources/winget/editions", params={"id": "Notepad++.Notepad++"})
    assert editions.json()["chosen"] == "Notepad++.Notepad++"
    missing = client.get("/api/sources/winget/editions", params={"id": "Nope.Nope"})
    assert missing.status_code == 404


def test_a_review_is_prepared_from_the_source_not_from_a_link_of_the_page(client):
    job = prepared(client, app_id=NOTEPAD, url="https://evil.example/x.exe")
    automation = job["result"]["automation"]
    assert automation["version"] == "8.7.0"
    assert automation["host"] == "github.com"
    assert automation["signer"] == "CN=Notepad++"
    assert job["result"]["existing"]["id"] == NOTEPAD


def test_a_source_that_is_not_valid_is_refused(client):
    bad = {"source": {"type": "winget", "package_id": "../x"}}
    answer = client.post("/api/automations/win32/start", json=bad)
    assert answer.status_code == 400


def test_the_automation_is_kept_when_the_person_asks_for_it(client):
    job = prepared(client, app_id=NOTEPAD)
    form = job["result"]["form"]
    form["detection"] = {**form["detection"], "value": "8.7.0"}
    done = publish(client, job, automate=True, detection=form["detection"])
    automation_id = done["result"]["automation_id"]
    record = client.get(f"/api/automations/win32/{automation_id}").json()
    new_id = done["result"]["outcome"]["app_id"]
    assert record["app_id"] == new_id
    assert record["known"] == {"version": "8.7.0", "sha256": SHA, "host": "github.com"}
    assert record["pinned"]["signer"]["subject"] == "CN=Notepad++"
    assert record["pinned"]["host"] == "github.com"
    assert record["state"]["status"] == "pilot"
    listed = client.get("/api/automations/win32").json()["items"]
    assert [item["id"] for item in listed] == [automation_id]


def test_nothing_is_kept_without_the_box_ticked(client):
    job = prepared(client, app_id=NOTEPAD)
    done = publish(client, job)
    assert "automation_id" not in done["result"]
    assert client.get("/api/automations/win32").json()["items"] == []


def saved(client, **state) -> str:
    store = client.app.state.win32.store
    automation_id = win32record.new_id("Notepad++")
    store.save_win32(
        automation_id,
        {
            "name": "Notepad++",
            "source": SOURCE,
            "app_id": NOTEPAD,
            "known": {"version": "8.6.0", "host": "github.com"},
            "pinned": {"host": "github.com"},
            "state": state,
        },
        "admin",
        "now",
    )
    return automation_id


def test_another_site_is_confirmed_by_a_person(client):
    pending = {
        "version": "8.7.0",
        "sha256": SHA,
        "host": "mirror.example",
        "reason": "host_changed",
    }
    automation_id = saved(client, status="needs_info", pending=pending)
    answer = client.post(
        f"/api/automations/win32/{automation_id}/confirm", json={"version": "8.7.0", "sha256": SHA}
    )
    assert answer.status_code == 200, answer.text
    record = answer.json()
    assert record["state"]["status"] == "ready"
    assert record["pinned"]["host"] == "mirror.example"


def test_a_missing_field_is_not_confirmed_but_completed(client):
    pending = {
        "version": "8.7.0",
        "sha256": SHA,
        "reason": "missing_fields",
        "missing": ["detection"],
    }
    automation_id = saved(client, status="needs_info", pending=pending)
    answer = client.post(f"/api/automations/win32/{automation_id}/confirm")
    assert error_of(answer) == "error.automation_nothing_to_confirm"
    job = prepared(client, automation_id=automation_id)
    assert job["result"]["automation"]["id"] == automation_id


def test_the_settings_of_an_automation_are_checked_and_saved(client):
    automation_id = saved(client)
    changed = client.put(
        f"/api/automations/win32/{automation_id}",
        json={"languages": "fr-FR, en-US", "rollout": {"promote_after_days": 5}},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["languages"] == ["fr-FR", "en-US"]
    assert changed.json()["rollout"]["promote_after_days"] == 5
    refused = client.put(
        f"/api/automations/win32/{automation_id}", json={"guards": {"max_publish_per_day": 9}}
    )
    assert refused.status_code == 400
    assert (
        client.put(f"/api/automations/win32/{automation_id}", json={"app_id": "x"}).status_code
        == 400
    )


def test_an_automation_is_forgotten_and_the_application_stays(client):
    automation_id = saved(client)
    assert client.delete(f"/api/automations/win32/{automation_id}").status_code == 200
    assert client.get(f"/api/automations/win32/{automation_id}").status_code == 404
    assert client.get(f"/api/apps/{NOTEPAD}").status_code == 200


def test_an_unknown_automation_is_404(client):
    assert client.get("/api/automations/win32/nope-00000000").status_code == 404
    assert client.get("/api/automations/win32/..%2Fx").status_code == 404


def test_the_default_languages_reach_the_source(client):
    client.put("/api/automations/settings", json={"languages": ["de-DE"]})
    prepared(client)
    assert client.app.state.win32.sources.asked[-1] == (
        SOURCE | {"architecture": "x64", "scope": "machine"},
        ("de-DE",),
    )


def test_a_session_is_needed(client):
    del client.headers["X-IAFD"]
    assert client.post("/api/automations/win32/start", json={"source": SOURCE}).status_code == 403


def test_a_command_set_by_a_person_follows_the_next_installer(client):
    job = prepared(client, app_id=NOTEPAD)
    form = job["result"]["form"]
    install = form["install_command"] + " /NORESTART"
    done = publish(
        client,
        job,
        automate=True,
        install_command=install,
        description="Notepad++ 8.7.0 for the whole company",
        detection={**form["detection"], "value": "8.7.0"},
    )
    store = client.app.state.win32.store
    record = store.win32_record(done["result"]["automation_id"])
    assert record["overrides"]["install_command"] == '"{installer}" /S /NORESTART'
    assert "description" not in record["overrides"], "it names this version"


def test_one_application_is_followed_by_one_automation(client):
    automation_id = saved(client)
    answer = client.post("/api/automations/win32/start", json={"source": SOURCE, "app_id": NOTEPAD})
    assert error_of(answer) == "error.automation_exists"
    assert client.get(f"/api/automations/win32/{automation_id}").status_code == 200


def test_a_confirmation_is_for_the_version_the_person_saw(client):
    pending = {
        "version": "8.7.0",
        "sha256": SHA,
        "host": "mirror.example",
        "reason": "host_changed",
    }
    automation_id = saved(client, status="needs_info", pending=pending)
    stale = client.post(
        f"/api/automations/win32/{automation_id}/confirm", json={"version": "8.6.9", "sha256": SHA}
    )
    assert error_of(stale) == "error.automation_nothing_to_confirm"
    assert (
        client.get(f"/api/automations/win32/{automation_id}").json()["pinned"]["host"]
        == "github.com"
    )
