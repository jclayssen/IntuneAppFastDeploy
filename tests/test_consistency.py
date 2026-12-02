"""What the server keeps consistent when a step fails or two requests meet."""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from iafd import intunewin, removal
from iafd.appmodel import SUPERSEDENCE
from iafd.jobs import Job, JobManager
from iafd.store import RolloutStore

from .demo import build
from .test_web import wait

EXE = b"MZ" + b"\x00" * 4096


@pytest.fixture
def client():
    with TestClient(build()) as test_client:
        test_client.headers["X-IAFD"] = "1"
        yield test_client


def ready_job(client) -> dict:
    started = client.post(
        "/api/analyze/upload",
        files={"file": ("npp.8.7.0.Installer.x64.exe", EXE)},
        data={"app_id": "app-3"},
    )
    job = wait(client, started.json()["id"], {"ready", "error"})
    assert job["state"] == "ready", job
    return job


# ------------------------------------------- a publication that fails once the app exists


def test_a_publication_that_fails_after_creating_the_app_cannot_be_sent_again(client):
    intune = client.app.state.intune
    job = ready_job(client)
    form = {**job["result"]["form"], "mode": "new", "rollout": "prod", "version": "8.7.0"}
    form["prod"] = {"intent": "required", "targets": [{"type": "allDevices"}]}
    form["detection"]["value"] = "8.7.0"
    before = set(intune.apps)
    intune.fail_assign = True

    client.post(f"/api/jobs/{job['id']}/publish", json=form)
    done = wait(client, job["id"], {"done", "ready"})

    assert done["state"] == "done", done
    assert done["result"]["outcome"]["unfinished"]["step"] == "step.assign"
    created = set(intune.apps) - before
    assert created == {done["result"]["outcome"]["app_id"]}
    again = client.post(f"/api/jobs/{job['id']}/publish", json=form)
    assert again.status_code == 409
    assert set(intune.apps) - before == created


# ------------------------------------------- a review shown hours before the publication


def npp_form(job: dict, mode: str) -> dict:
    form = {**job["result"]["form"], "mode": mode, "rollout": "none", "version": "8.7.0"}
    form["detection"] = {**form["detection"], "value": "8.7.0"}
    return form


def older_npp(intune, version: str) -> dict:
    """An older Notepad++ that the current one (app-3) supersedes."""
    app = intune.add_app(displayName="Notepad++", displayVersion=version, publisher="Notepad++")
    intune.relationships.setdefault("app-3", []).append(
        {"@odata.type": SUPERSEDENCE, "targetId": app["id"], "supersedenceType": "update"}
    )
    return app


def test_only_the_older_versions_shown_at_the_review_are_deleted(client):
    intune = client.app.state.intune
    shown = older_npp(intune, "8.5.0")
    job = ready_job(client)
    assert [item["id"] for item in job["result"]["older"]] == [shown["id"]]
    later = older_npp(intune, "8.4.0")  # superseded by app-3 after the review

    client.post(f"/api/jobs/{job['id']}/publish", json=npp_form(job, "supersede"))
    done = wait(client, job["id"], {"done", "ready"})

    assert done["state"] == "done", done
    assert [item["id"] for item in done["result"]["outcome"]["removed"]] == [shown["id"]]
    assert [item["id"] for item in done["result"]["outcome"]["kept_not_reviewed"]] == [later["id"]]
    assert shown["id"] not in intune.apps and later["id"] in intune.apps
    # Not deleted, it stays superseded by the version it was.
    assert [link["targetId"] for link in intune.relationships["app-3"]] == [later["id"]]


def test_a_new_version_copies_the_application_as_it_is_at_the_publication(client):
    intune = client.app.state.intune
    job = ready_job(client)
    intune.apps["app-3"]["notes"] = "changed after the review"

    client.post(f"/api/jobs/{job['id']}/publish", json=npp_form(job, "supersede"))
    done = wait(client, job["id"], {"done", "ready"})

    assert done["state"] == "done", done
    assert intune.apps[done["result"]["outcome"]["app_id"]]["notes"] == "changed after the review"


def test_an_application_taken_by_a_rule_since_the_review_is_left_alone(client):
    intune = client.app.state.intune
    job = ready_job(client)
    app = intune.apps["app-3"]
    app.update(publisher=removal.PUBLISHER, displayName=removal.NAME_PREFIX + "Notepad++")
    before = dict(app)

    client.post(f"/api/jobs/{job['id']}/publish", json=npp_form(job, "inplace"))
    done = wait(client, job["id"], {"done", "ready"})

    assert done["state"] == "ready" and done["error"]["code"] == "error.app_is_removal", done
    assert intune.apps["app-3"] == before


# ------------------------------------------- jobs


def test_the_steps_of_a_job_are_sent_as_a_copy(tmp_path):
    job = Job(id="a" * 16, owner="me", work_dir=tmp_path)
    job.set_step("step.download")

    sent = job.public()["steps"]
    job.set_step("step.analyze")

    assert sent == ["step.download"]


def test_a_busy_job_is_never_removed(tmp_path):
    jobs = JobManager(tmp_path / "work")
    job = jobs.create("me")
    assert jobs.claim(job, "running", "publishing")

    assert jobs.remove_idle(job) is False
    assert jobs.get(job.id, "me") is job
    assert job.work_dir.exists()

    job.state = "ready"
    assert jobs.remove_idle(job) is True
    assert jobs.get(job.id, "me") is None


def test_a_downloaded_package_leaves_nothing_behind_and_the_job_ready(client):
    job = ready_job(client)

    first = client.get(f"/api/jobs/{job['id']}/intunewin")
    second = client.get(f"/api/jobs/{job['id']}/intunewin")

    assert first.status_code == second.status_code == 200
    assert first.content[:2] == second.content[:2] == b"PK"
    status = client.get(f"/api/jobs/{job['id']}").json()
    assert status["state"] == "ready"
    work = client.app.state.settings.work_dir / job["id"]
    assert not list(work.glob("download*.intunewin"))


def test_a_package_is_not_built_without_room_for_it_and_the_job_stays_ready(client, monkeypatch):
    """The .intunewin is one more copy of the installer: the disk is checked again first."""
    job = ready_job(client)
    jobs = client.app.state.jobs

    class Full:
        free = 0

    monkeypatch.setattr("iafd.jobs.shutil.disk_usage", lambda _: Full)
    response = client.get(f"/api/jobs/{job['id']}/intunewin")

    assert response.status_code == 507
    assert response.json()["error"]["code"] == "error.disk_full"
    assert jobs.get(job["id"], "demo-user").state == "ready"
    work = client.app.state.settings.work_dir / job["id"]
    assert not list(work.glob("download*.intunewin"))


def test_building_a_package_counts_as_activity_of_its_job(client, monkeypatch):
    """The lifetime of a job counts from its last activity: the end of a build is one."""
    job = ready_job(client)
    held = client.app.state.jobs.get(job["id"], "demo-user")
    original = intunewin.write_intunewin

    def long_build(*args, **kwargs):
        held.active = 0.0  # as if the build had taken hours
        return original(*args, **kwargs)

    monkeypatch.setattr(intunewin, "write_intunewin", long_build)
    started = time.time()
    assert client.get(f"/api/jobs/{job['id']}/intunewin").status_code == 200

    assert held.state == "ready" and held.active >= started


def test_a_package_is_not_built_while_the_job_is_busy(client):
    """Two builds in the same folder would mix their files: one waits for the other."""
    job = ready_job(client)
    jobs = client.app.state.jobs
    held = jobs.get(job["id"], "demo-user")
    assert jobs.claim(held, "ready", "publishing")

    response = client.get(f"/api/jobs/{job['id']}/intunewin")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "error.job_not_ready"


# ------------------------------------------- the configuration folder


def test_the_write_check_of_the_config_folder_ignores_what_lies_at_a_fixed_name(tmp_path):
    store = RolloutStore(tmp_path / "config")
    (tmp_path / "config" / ".write-test").mkdir(parents=True)

    assert store.writable() is True


def test_write_checks_made_together_do_not_disturb_each_other(tmp_path):
    """/api/config needs no session: anyone can call it many times at once."""
    store = RolloutStore(tmp_path / "config")
    results: list[bool] = []

    def check():
        for _ in range(50):
            results.append(store.writable())

    threads = [threading.Thread(target=check) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results and all(results)
    assert list((tmp_path / "config").iterdir()) == []


def test_an_older_download_left_behind_is_removed_by_the_next_one(client):
    """A download the browser gave up leaves its file: the next one clears it."""
    job = ready_job(client)
    work = client.app.state.settings.work_dir / job["id"]
    (work / "download-0123456789abcdef.intunewin").write_bytes(b"left over")

    response = client.get(f"/api/jobs/{job['id']}/intunewin")

    assert response.status_code == 200
    assert not list(work.glob("download*.intunewin"))
