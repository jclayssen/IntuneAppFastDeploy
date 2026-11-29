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
