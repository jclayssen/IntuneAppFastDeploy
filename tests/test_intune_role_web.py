"""Routes that do work before any Graph call first ask Intune about the person.

Every user of the tenant who can sign in gets the permissions consented for the app
registration, whatever their Intune role; Intune checks its roles only on Graph calls.
The fake answers 403 to every Intune request of a person without a role
(``no_intune_role``).
"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from iafd import web
from iafd.download import DownloadError
from iafd.store import WindowsBuildStore

from .demo import build
from .test_web import wait

APP_LIST = ("GET", "")  # the fake records the paths under mobileApps without that prefix
POLICY_LIST = ("GET", "/deviceManagement/deviceCompliancePolicies")
URL = "https://example.test/setup.exe"
EXE = b"MZ" + b"\x00" * 4096
SETTINGS = {"mode": "automatic", "lag_days": 7}


@pytest.fixture
def client():
    with TestClient(build()) as test_client:
        test_client.headers["X-IAFD"] = "1"
        yield test_client


@pytest.fixture
def downloads(monkeypatch) -> list[str]:
    """The links the server starts to download; none is fetched."""
    started: list[str] = []

    def fake_download(url, *args, **kwargs):
        started.append(url)
        raise DownloadError("error.download_failed")

    monkeypatch.setattr(web, "download", fake_download)
    return started


def intune_of(client):
    return client.app.state.intune


def store_of(client) -> WindowsBuildStore:
    return WindowsBuildStore(client.app.state.settings.config_dir)


def code_of(answer) -> str:
    return answer.json()["error"]["code"]


def jobs_on_disk(client) -> list:
    work_dir = client.app.state.settings.work_dir
    return list(work_dir.iterdir()) if work_dir.exists() else []


def expire_proofs(client) -> None:
    """Age the proofs kept in the session well past their lifetime."""
    data = client.app.state.demo_auth.session(None).data
    for key, entry in data.items():
        if key.startswith("intune_role:"):
            entry["at"] -= 3600


def upload(client) -> dict:
    """An installer uploaded as an update of Notepad++, analysed and ready to review."""
    response = client.post(
        "/api/analyze/upload",
        files={"file": ("npp.8.7.0.Installer.x64.exe", EXE)},
        data={"app_id": "app-3"},
    )
    assert response.status_code == 200, response.text
    job = wait(client, response.json()["id"], {"ready", "error"})
    assert job["state"] == "ready", job
    return job


def raw_upload(app) -> tuple[int, bytes, list[int]]:
    """An upload of 2 MB sent straight to the ASGI application: the status, the body of
    the answer, and the size of each piece of request body the server took.

    Larger than a JSON body may be: the refusal must still be the one the route gives,
    not a 413 for the size the request announces.
    """
    installer = b"MZ" + b"\x00" * (2 * 1024 * 1024)
    body = (
        b'--b\r\nContent-Disposition: form-data; name="file"; filename="setup.exe"\r\n'
        b"Content-Type: application/octet-stream\r\n\r\n" + installer + b"\r\n--b--\r\n"
    )
    read: list[int] = []
    sent: list[dict] = []

    async def receive():
        read.append(len(body))
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/analyze/upload",
        "raw_path": b"/api/analyze/upload",
        "root_path": "",
        "query_string": b"",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", b"multipart/form-data; boundary=b"),
            (b"content-length", str(len(body)).encode()),
            (b"x-iafd", b"1"),
        ],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))
    answer = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return sent[0]["status"], answer, read


# ---------------------------------------------------------------- Windows build settings


def test_a_person_without_an_intune_role_cannot_change_the_windows_build_settings(client):
    """Only stored here, the settings are applied later with the token of the next
    administrator who signs in: a person Intune does not know must not set them."""
    before = store_of(client).settings()
    intune_of(client).no_intune_role = True

    answer = client.put("/api/windows-build/settings", json=SETTINGS)

    assert answer.status_code == 403
    assert code_of(answer) == "error.intune_role_required"
    assert store_of(client).settings() == before
    assert store_of(client).history() == []


def test_an_administrator_proves_the_role_once_for_the_windows_build_settings(client):
    intune = intune_of(client)
    for lag in (7, 8):
        answer = client.put("/api/windows-build/settings", json={**SETTINGS, "lag_days": lag})
        assert answer.status_code == 200, answer.text
    assert store_of(client).settings()["lag_days"] == 8
    assert intune.calls.count(POLICY_LIST) == 1  # kept for the session

    expire_proofs(client)
    assert client.put("/api/windows-build/settings", json={"lag_days": 9}).status_code == 200
    assert intune.calls.count(POLICY_LIST) == 2


def test_an_intune_failure_keeps_the_windows_build_settings_unchanged(client):
    """Not a refusal, but not a proof either: nothing is written."""
    before = store_of(client).settings()
    intune_of(client).refuse_compliance_list = True

    answer = client.put("/api/windows-build/settings", json=SETTINGS)

    assert answer.status_code == 502
    assert code_of(answer) == "error.graph"
    assert store_of(client).settings() == before
    assert store_of(client).history() == []


# ---------------------------------------------------------------- analysis of a link


def test_a_person_without_an_intune_role_cannot_start_a_download(client, downloads):
    intune_of(client).no_intune_role = True

    answer = client.post("/api/analyze", json={"url": URL})

    assert answer.status_code == 403
    assert code_of(answer) == "error.intune_role_required"
    assert downloads == []
    assert jobs_on_disk(client) == []


def test_an_intune_failure_starts_no_download(client, downloads):
    intune_of(client).refuse_app_list = True

    answer = client.post("/api/analyze", json={"url": URL})

    assert answer.status_code == 502
    assert code_of(answer) == "error.graph"
    assert downloads == []
    assert jobs_on_disk(client) == []


def test_an_administrator_still_starts_a_download(client, downloads):
    answer = client.post("/api/analyze", json={"url": URL})

    assert answer.status_code == 200, answer.text
    wait(client, answer.json()["id"], {"ready", "error"})
    assert downloads == [URL]
    assert intune_of(client).calls.count(APP_LIST) == 1  # the proof, before the download


# ---------------------------------------------------------------- upload and read-back


def test_a_person_without_an_intune_role_is_refused_before_an_upload_is_read(client):
    intune_of(client).no_intune_role = True

    status, answer, read = raw_upload(client.app)

    assert status == 403, answer
    assert json.loads(answer)["error"]["code"] == "error.intune_role_required"
    assert read == []  # not one byte of the body was taken
    assert jobs_on_disk(client) == []


def test_an_intune_failure_refuses_an_upload_before_it_is_read(client):
    intune_of(client).refuse_app_list = True

    status, answer, read = raw_upload(client.app)

    assert status == 502, answer
    assert json.loads(answer)["error"]["code"] == "error.graph"
    assert read == []
    assert jobs_on_disk(client) == []


def test_an_upload_and_its_package_need_one_proof(client):
    job = upload(client)

    package = client.get(f"/api/jobs/{job['id']}/intunewin")

    assert package.status_code == 200 and package.content[:2] == b"PK"
    assert intune_of(client).calls.count(APP_LIST) == 1


def test_a_package_is_not_handed_back_once_intune_refuses_the_person(client):
    job = upload(client)
    intune_of(client).no_intune_role = True
    expire_proofs(client)

    package = client.get(f"/api/jobs/{job['id']}/intunewin")

    assert package.status_code == 403
    assert code_of(package) == "error.intune_role_required"
