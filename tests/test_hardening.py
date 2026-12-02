"""Limits that keep one person, a hostile file or a bad answer from hurting everyone."""

import os
import threading
import time

import httpx
import pytest

from iafd import intunewin, protected, removal
from iafd import jobs as jobs_module
from iafd.config import Settings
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


def test_job_manager_startup_preserves_unrelated_work_dir_contents(tmp_path):
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    important = work_dir / "important.json"
    important.write_text("keep", encoding="utf-8")
    stale_job = work_dir / "abcdefghijklmnop"
    stale_job.mkdir()
    (stale_job / "installer.exe").write_bytes(EXE)

    JobManager(work_dir)

    assert important.read_text(encoding="utf-8") == "keep"
    assert not stale_job.exists()


def test_expired_ready_job_is_removed_on_access(tmp_path):
    manager = JobManager(tmp_path / "work")
    job = manager.create("oid-1")
    job.state = "ready"
    job.active -= jobs_module.JOB_TTL + 1
    (job.work_dir / "installer.exe").write_bytes(EXE)

    assert manager.get(job.id, "oid-1") is None
    assert not job.work_dir.exists()
    manager.close()


def test_the_lifetime_of_a_job_counts_from_what_it_last_did(tmp_path):
    """A long publication that just ended keeps its result; an untouched review goes."""
    manager = JobManager(tmp_path / "work")
    old = time.time() - jobs_module.JOB_TTL - 1
    finished = manager.create("oid-1")
    finished.created = finished.active = old  # a publication started six hours ago...
    done = threading.Event()
    manager.run(finished, lambda job: done.wait(5), final_state="ready", busy_state="publishing")
    finished.active = old
    done.set()  # ...ends now
    for _ in range(500):
        if finished.state == "ready":
            break
        time.sleep(0.01)
    untouched = manager.create("oid-2")
    untouched.state, untouched.created, untouched.active = "ready", old, old

    manager.purge()

    assert finished.state == "ready"
    assert manager.get(finished.id, "oid-1") is finished
    assert manager.get(untouched.id, "oid-2") is None  # nothing for six hours: gone


def test_looking_at_a_job_keeps_it(tmp_path):
    manager = JobManager(tmp_path / "work")
    job = manager.create("oid-1")
    job.state = "ready"
    job.active -= jobs_module.JOB_TTL - 60

    assert manager.get(job.id, "oid-1") is job
    job.created -= jobs_module.JOB_TTL
    manager.purge()

    assert manager.get(job.id, "oid-1") is job
    assert manager.get(job.id, "oid-2") is None  # somebody else never sees it


def test_a_job_looked_at_without_end_still_goes_after_a_day(tmp_path):
    """A tab left polling a review must not keep its installer on disk for good."""
    manager = JobManager(tmp_path / "work")
    job = manager.create("oid-1")
    job.state = "ready"
    job.created -= jobs_module.MAX_JOB_AGE + 1

    assert manager.get(job.id, "oid-1") is None
    assert not job.work_dir.exists()

    busy = manager.create("oid-2")
    busy.created -= jobs_module.MAX_JOB_AGE + 1  # still running: never removed
    manager.purge()
    assert manager.get(busy.id, "oid-2") is busy


def test_the_work_folder_is_created_private(tmp_path, monkeypatch):
    made = {}
    original = type(tmp_path).mkdir

    def mkdir(self, *args, **kwargs):
        made[self] = kwargs.get("mode")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(type(tmp_path), "mkdir", mkdir)
    JobManager(tmp_path / "work")

    assert made[tmp_path / "work"] == 0o700


def test_the_sweep_removes_expired_jobs_but_never_a_busy_one(tmp_path):
    manager = JobManager(tmp_path / "work")
    old = time.time() - jobs_module.JOB_TTL - 1
    jobs = {state: manager.create(f"oid-{state}") for state in ("running", "publishing", "ready")}
    for state, job in jobs.items():
        job.state, job.created, job.active = state, old, old
    fresh = manager.create("oid-fresh")
    fresh.state = "ready"

    manager.purge()

    for state in ("running", "publishing"):
        assert manager.get(jobs[state].id, f"oid-{state}") is jobs[state]
        assert jobs[state].work_dir.exists()
    assert manager.get(jobs["ready"].id, "oid-ready") is None
    assert not jobs["ready"].work_dir.exists()
    assert manager.get(fresh.id, "oid-fresh") is fresh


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


def test_the_server_refuses_new_jobs_beyond_its_global_limit(tmp_path):
    manager = JobManager(tmp_path / "work")
    for index in range(jobs_module.MAX_BUSY_JOBS):
        manager.create(f"oid-{index}")  # a new job is running
    with pytest.raises(JobLimitError) as error:
        manager.create("oid-new")
    assert describe_error(error.value)["code"] == "error.server_busy"


def test_the_global_limit_follows_the_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("MAX_BUSY_JOBS", "1")
    settings = Settings.from_env()
    assert settings.max_busy_jobs == 1
    manager = JobManager(tmp_path / "work", settings.max_busy_jobs)
    manager.create("oid-1")
    with pytest.raises(JobLimitError, match="error.server_busy"):
        manager.create("oid-2")
    monkeypatch.setenv("MAX_BUSY_JOBS", "0")
    assert Settings.from_env().max_busy_jobs == 1  # never zero: nothing could ever run


class FreeSpace:
    def __init__(self, free):
        self.free = free


def test_disk_booked_by_another_job_counts_as_taken(tmp_path, monkeypatch):
    manager = JobManager(tmp_path / "work")
    gib = 1024**3
    free = jobs_module.MIN_FREE_BYTES + 10 * gib
    monkeypatch.setattr(jobs_module.shutil, "disk_usage", lambda _: FreeSpace(free))
    first, second = manager.create("oid-1"), manager.create("oid-2")

    manager.reserve(first, 9 * gib // jobs_module.COPIES_ON_DISK)  # books 9 GiB of the 10
    with pytest.raises(JobLimitError, match="error.disk_full"):
        manager.reserve(second, 1 * gib)
    # Once the first job is over, its booking no longer counts.
    first.state = "error"
    manager.reserve(second, 1 * gib)


def test_the_booking_covers_every_copy_a_review_can_hold_at_once(tmp_path):
    """The installer, the package for Intune, the package that also removes the older
    version (left by a failed publication) and the .intunewin handed out for download."""
    installer = tmp_path / "setup.exe"
    installer.write_bytes(b"MZ" + os.urandom(256 * 1024))  # random: zipping cannot shrink it
    script = tmp_path / "Remove-app.ps1"
    script.write_text("exit 0", encoding="utf-8")
    plain = intunewin.build_package(installer, tmp_path / "pkg")
    intunewin.build_package(script, tmp_path / "pkg-replace", [installer])
    intunewin.write_intunewin(plain, tmp_path / "download.intunewin")

    held = sum(path.stat().st_size for path in tmp_path.rglob("*") if path.is_file())

    # A few KB per copy for the zip and encryption headers.
    assert held <= installer.stat().st_size * jobs_module.COPIES_ON_DISK + 16 * 1024


def test_bytes_already_written_are_not_counted_twice(tmp_path, monkeypatch):
    manager = JobManager(tmp_path / "work")
    job, other = manager.create("oid-1"), manager.create("oid-2")
    monkeypatch.setattr(jobs_module, "COPIES_ON_DISK", 1)
    (job.work_dir / "installer.exe").write_bytes(b"x" * 1000)
    job.reserved = 1000  # all of it is already on disk, so already out of the free space
    monkeypatch.setattr(
        jobs_module.shutil, "disk_usage", lambda _: FreeSpace(jobs_module.MIN_FREE_BYTES + 500)
    )
    manager.reserve(other, 500)


def test_a_download_books_disk_space_and_stops_when_there_is_none(tmp_path):
    booked = []

    def reserve(size):
        booked.append(size)
        raise JobLimitError("error.disk_full")

    def handler(request):
        return httpx.Response(200, content=EXE * 10)

    with pytest.raises(JobLimitError):
        download(
            "https://x.test/a.exe",
            tmp_path,
            10**9,
            transport=httpx.MockTransport(handler),
            reserve=reserve,
        )
    assert booked == [len(EXE) * 10]  # the announced size
    assert not list(tmp_path.glob("*"))


def test_a_download_without_announced_size_books_space_as_it_grows(tmp_path, monkeypatch):
    monkeypatch.setattr("iafd.download.RESERVE_STEP", 1000)
    monkeypatch.setattr("iafd.download.CHUNK", 1000)
    booked = []

    def handler(request):
        return httpx.Response(200, content=iter([EXE * 30]))  # streamed, no length

    result = download(
        "https://x.test/a.exe",
        tmp_path,
        10**9,
        transport=httpx.MockTransport(handler),
        reserve=booked.append,
    )
    assert result.size == len(EXE) * 30
    assert booked and booked == sorted(booked) and booked[-1] >= result.size


def test_a_download_that_never_ends_is_stopped(tmp_path, monkeypatch):
    clock = iter(range(0, 10**6, 600))
    monkeypatch.setattr("iafd.download.time.monotonic", lambda: next(clock))
    monkeypatch.setattr("iafd.download.DEADLINE_SECONDS", 1000)

    def handler(request):
        # In pieces, as a network delivers it: the deadline is checked after each one.
        return httpx.Response(200, content=iter([EXE * 1000] * 50))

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
        # Invisible, but outside categories C and Z: Windows PowerShell compared names
        # as if they were absent, so "Microsoft Edge" + a variation selector matched Edge.
        "Microsoft Edge️",  # variation selector
        "Microsoft Edge\U000e0101",  # variation selector supplement
        "Micro͏soft Edge",  # combining grapheme joiner
        "WindowsㅤSecurity",  # Hangul filler
        "WindowsﾠSecurity",  # half-width Hangul filler
    ],
)
def test_names_with_invisible_or_odd_characters_are_refused(name):
    with pytest.raises(removal.RemovalError, match="error.removal_bad_name"):
        removal.clean_config({"names": [name]})


def test_the_protected_list_sees_through_compatibility_forms():
    """Full-width letters are the same name once normalised."""
    assert protected.is_protected("Ｍｉｃｒｏｓｏｆｔ Ｅｄｇｅ")
    assert protected.is_protected("microsoft edge")


def test_an_accent_typed_as_a_combining_mark_still_passes():
    """Only invisible marks are refused: an accent written as a combining mark shows."""
    config = removal.clean_config({"names": ["Café Studio"]})
    assert config["names"] == ["Café Studio"]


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
    """The web layer with a 1 MB upload limit, sign-in bypassed and the fake Intune (an
    upload first proves an Intune role)."""
    from fastapi.testclient import TestClient

    from iafd.graph import Graph
    from iafd.web import create_app

    from .demo import DemoAuth
    from .fake_intune import BASE, FakeIntune

    settings = Settings(
        tenant_id="t",
        client_id="c",
        config_dir=tmp_path / "config",
        work_dir=tmp_path / "work",
        max_download_mb=1,
    )
    intune = FakeIntune()

    def graph_factory(token):
        return Graph(token, BASE, transport=intune.transport(), sleep=lambda _: None)

    app = create_app(settings, graph_factory=graph_factory, auth=DemoAuth([]))
    with TestClient(app) as client:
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
