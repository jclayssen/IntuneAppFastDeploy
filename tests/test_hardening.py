"""Limits that keep one person, a hostile file or a bad answer from hurting everyone."""

import httpx
import pytest

from iafd import jobs as jobs_module
from iafd import protected, removal
from iafd.download import DownloadError, download
from iafd.graph import Graph, GraphError
from iafd.jobs import JobLimitError, JobManager, describe_error

BASE = "https://graph.example.test/beta"
EXE = b"MZ" + b"\x00" * 100


def graph_answering(*statuses):
    """A Graph client whose server answers ``statuses`` in turn; records the calls."""
    calls = []
    answers = list(statuses)

    def handler(request):
        calls.append(request.method)
        status = answers.pop(0) if answers else 200
        return httpx.Response(status, json={"id": "x"} if status < 400 else {"error": {}})

    client = Graph(
        lambda: "token", BASE, transport=httpx.MockTransport(handler), sleep=lambda _: None
    )
    return client, calls


# ---------------------------------------------------------------- M4: no double publication


def test_a_create_that_failed_on_the_server_side_is_not_sent_again():
    """After a 503 the app may already exist: a second POST would make a duplicate."""
    client, calls = graph_answering(503, 201)
    with pytest.raises(GraphError):
        client.request("POST", "/deviceAppManagement/mobileApps", json={})
    assert calls == ["POST"]


def test_a_throttled_create_is_sent_again():
    """429 means Graph did nothing yet: trying again is safe."""
    client, calls = graph_answering(429, 201)
    assert client.request("POST", "/deviceAppManagement/mobileApps", json={}) == {"id": "x"}
    assert calls == ["POST", "POST"]


def test_reads_are_retried_after_a_server_error():
    client, calls = graph_answering(503, 200)
    client.request("GET", "/deviceAppManagement/mobileApps")
    assert calls == ["GET", "GET"]


def test_a_retry_after_given_as_a_date_does_not_break_the_retry():
    waited = []

    def handler(request):
        if not waited:
            return httpx.Response(429, headers={"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"})
        return httpx.Response(200, json={})

    client = Graph(lambda: "t", BASE, transport=httpx.MockTransport(handler), sleep=waited.append)
    client.request("GET", "/x")
    assert waited and 0 < waited[0] <= 60


def test_only_one_of_two_simultaneous_publications_starts(tmp_path):
    manager = JobManager(tmp_path / "work")
    job = manager.create("oid-1")
    job.state = "ready"
    assert manager.claim(job, "ready", "publishing") is True
    assert manager.claim(job, "ready", "publishing") is False
    assert job.state == "publishing"


# ---------------------------------------------------------------- M3: quotas


def test_a_new_job_replaces_the_oldest_waiting_one_beyond_the_limit(tmp_path):
    manager = JobManager(tmp_path / "work")
    made = [manager.create("oid-1") for _ in range(jobs_module.MAX_JOBS_PER_USER)]
    for job in made:
        job.state = "ready"
    newest = manager.create("oid-1")
    assert manager.get(made[0].id, "oid-1") is None
    assert not made[0].work_dir.exists()
    assert manager.get(newest.id, "oid-1") is newest
    # Somebody else is not affected by the limit of oid-1.
    assert manager.create("oid-2")


def test_too_many_busy_jobs_are_refused(tmp_path):
    manager = JobManager(tmp_path / "work")
    for _ in range(jobs_module.MAX_JOBS_PER_USER):
        manager.create("oid-1").state = "running"
    with pytest.raises(JobLimitError):
        manager.create("oid-1")
    assert describe_error(JobLimitError())["code"] == "error.too_many_jobs"


def test_no_job_starts_on_an_almost_full_disk(tmp_path, monkeypatch):
    manager = JobManager(tmp_path / "work")

    class Usage:
        free = jobs_module.MIN_FREE_BYTES - 1

    monkeypatch.setattr(jobs_module.shutil, "disk_usage", lambda _: Usage)
    with pytest.raises(JobLimitError) as error:
        manager.create("oid-1")
    assert describe_error(error.value)["code"] == "error.disk_full"


def test_a_download_that_never_ends_is_stopped(tmp_path, monkeypatch):
    clock = iter(range(0, 10**6, 600))
    monkeypatch.setattr("iafd.download.time.monotonic", lambda: next(clock))
    monkeypatch.setattr("iafd.download.DEADLINE_SECONDS", 1000)

    def handler(request):
        return httpx.Response(200, content=EXE * 50_000)

    with pytest.raises(DownloadError, match="error.download_slow"):
        download("https://x.test/a.exe", tmp_path, 10**9, transport=httpx.MockTransport(handler))
    assert not list(tmp_path.glob("*"))


def test_an_unexpected_error_does_not_show_its_internal_message():
    error = describe_error(FileNotFoundError("/tmp/iafd/abc123/pkg/secret-path"))
    assert error == {"code": "error.unexpected", "detail": "FileNotFoundError"}


# ---------------------------------------------------------------- M6: invisible characters


@pytest.mark.parametrize(
    "name",
    [
        "Micro­soft Intune Management Extension",  # soft hyphen
        "Microsoft​ Edge",  # zero-width space
        "Windows Security",  # no-break space
        "Notepad‮++",  # right-to-left override
        "Tab\tname",
    ],
)
def test_names_with_invisible_or_odd_characters_are_refused(name):
    with pytest.raises(removal.RemovalError, match="error.removal_bad_name"):
        removal.clean_config({"names": [name]})


def test_the_protected_list_sees_through_compatibility_forms():
    """Full-width letters are the same name once normalised."""
    assert protected.is_protected("Ｍｉｃｒｏｓｏｆｔ Ｅｄｇｅ")
    assert protected.is_protected("microsoft edge")


def test_ordinary_names_still_pass():
    config = removal.clean_config({"names": ["7-Zip 24.09 (x64)", "Notepad++", "Lenovo Vantage"]})
    assert config["names"][0] == "7-Zip 24.09 (x64)"


# ---------------------------------------------------------------- where the token goes


def test_a_next_page_link_to_another_host_is_not_followed_with_the_token():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"value": [1], "@odata.nextLink": "https://evil.test/p2"})

    client = Graph(lambda: "t", BASE, transport=httpx.MockTransport(handler), sleep=lambda _: None)
    with pytest.raises(GraphError):
        client.get_all("/deviceAppManagement/mobileApps")
    assert all(url.startswith(BASE) for url in seen)


@pytest.mark.parametrize(
    "uri",
    [
        "http://account.blob.core.windows.net/c/b?sig=1",
        "https://evil.test/c/b?sig=1",
        "https://account.blob.core.windows.net.evil.test/c/b?sig=1",
    ],
)
def test_the_package_is_only_sent_to_azure_storage(uri):
    client, _ = graph_answering()
    with pytest.raises(GraphError):
        client.check_storage_uri(uri)


def test_azure_storage_addresses_are_accepted():
    client, _ = graph_answering()
    client.check_storage_uri("https://account.blob.core.windows.net/c/b?sig=1")


# ---------------------------------------------------------------- request body limits


@pytest.fixture
def small_upload_client(tmp_path):
    """The web layer with a 1 MB upload limit and sign-in bypassed."""
    from fastapi.testclient import TestClient

    from iafd.config import Settings
    from iafd.web import create_app

    from .demo import DemoAuth

    settings = Settings(
        tenant_id="t",
        client_id="c",
        config_dir=tmp_path / "config",
        work_dir=tmp_path / "work",
        max_download_mb=1,
    )
    with TestClient(create_app(settings, auth=DemoAuth([]))) as client:
        client.headers["X-IAFD"] = "1"
        yield client


def multipart(size: int) -> tuple[bytes, str]:
    boundary = "iafdboundary"
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="big.exe"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        + b"MZ"
        + b"\x00" * size
        + f"\r\n--{boundary}--\r\n".encode()
    )
    return body, f"multipart/form-data; boundary={boundary}"


def test_an_upload_declared_too_large_is_refused_before_it_is_read(small_upload_client):
    body, content_type = multipart(3 * 1024 * 1024)
    response = small_upload_client.post(
        "/api/analyze/upload", content=body, headers={"Content-Type": content_type}
    )
    assert response.status_code == 413


def test_an_upload_without_length_is_cut_off_at_the_limit(small_upload_client):
    """Sent in chunks with no Content-Length: the server stops reading near the limit."""
    import asyncio

    body, content_type = multipart(3 * 1024 * 1024)
    chunk = 64 * 1024
    pieces = [body[i : i + chunk] for i in range(0, len(body), chunk)]
    read = []
    sent = []

    async def receive():
        index = len(read)
        read.append(index)
        return {
            "type": "http.request",
            "body": pieces[index],
            "more_body": index < len(pieces) - 1,
        }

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
            (b"content-type", content_type.encode()),
            (b"transfer-encoding", b"chunked"),
            (b"x-iafd", b"1"),
        ],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
    }
    asyncio.run(small_upload_client.app(scope, receive, send))
    assert sent[0]["type"] == "http.response.start"
    assert sent[0]["status"] == 413
    # 1 MB of file plus 1 MB of multipart room, out of the 3 MB sent.
    assert len(read) * chunk <= 2 * 1024 * 1024 + chunk
    assert len(read) < len(pieces)


def test_an_upload_within_the_limit_is_accepted(small_upload_client):
    response = small_upload_client.post(
        "/api/analyze/upload", files={"file": ("small.exe", EXE)}, data={}
    )
    assert response.status_code == 200, response.text


def test_an_upload_without_session_is_refused_before_its_body_is_read(tmp_path):
    from fastapi.testclient import TestClient

    from iafd.config import Settings
    from iafd.web import create_app

    settings = Settings(tenant_id="t", client_id="c", config_dir=tmp_path, work_dir=tmp_path / "w")
    read = []

    def chunks():
        read.append(1)
        yield b"x" * 1024

    with TestClient(create_app(settings)) as anonymous:
        response = anonymous.post(
            "/api/analyze/upload",
            content=chunks(),
            headers={"Content-Type": "multipart/form-data; boundary=b", "X-IAFD": "1"},
        )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "error.sign_in_required"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_an_upload_without_the_anti_csrf_header_is_refused(small_upload_client):
    del small_upload_client.headers["X-IAFD"]
    response = small_upload_client.post(
        "/api/analyze/upload", files={"file": ("small.exe", EXE)}, data={}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "error.csrf"


def test_a_json_body_larger_than_a_megabyte_is_refused(small_upload_client):
    response = small_upload_client.post(
        "/api/analyze", json={"url": "https://x.test/a.exe", "pad": "x" * (2 * 1024 * 1024)}
    )
    assert response.status_code == 413
