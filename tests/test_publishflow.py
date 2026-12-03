"""The publish workflow, outside of an HTTP request: analysis, review, checks, publication.

The routes of ``web.py`` and the automations both go through ``publishflow.PublishFlow``;
these tests drive it directly, against the fake Intune.
"""

import hashlib

import pytest

from iafd.appmodel import FormError
from iafd.config import Settings
from iafd.download import DownloadResult
from iafd.graph import Graph
from iafd.jobs import Job
from iafd.publishflow import PublishFlow
from iafd.store import RemovalStore, RolloutStore, UpdateStore

from .demo import seed
from .fake_intune import BASE, FakeIntune

NOTEPAD = "app-3"


@pytest.fixture
def intune():
    fake = FakeIntune()
    seed(fake)
    return fake


@pytest.fixture
def graph(intune):
    found = Graph(lambda: "test-token", BASE, transport=intune.transport(), sleep=lambda _: None)
    yield found
    found.close()


@pytest.fixture
def flow(tmp_path):
    settings = Settings(tenant_id="t", client_id="c", config_dir=tmp_path / "config")
    config = settings.config_dir
    return PublishFlow(settings, RolloutStore(config), RemovalStore(config), UpdateStore(config))


@pytest.fixture
def job(tmp_path):
    work = tmp_path / "job"
    work.mkdir()
    return Job(id="job-1", owner="user-1", work_dir=work)


def installer(job: Job, name: str = "npp.8.7.0.Installer.x64.exe") -> DownloadResult:
    content = b"MZ" + b"\x00" * 4096
    path = job.work_dir / name
    path.write_bytes(content)
    sha = hashlib.sha256(content).hexdigest()
    return DownloadResult(path, name, len(content), sha, "https://example.test/" + name)


def test_an_installer_for_an_app_is_analysed_and_reviewed_as_its_update(flow, job, graph):
    flow.analyze(job, installer(job), graph, NOTEPAD)

    assert job.data["app_id"] == NOTEPAD
    assert job.data["existing"]["id"] == NOTEPAD
    assert job.data["match"] is None
    assert job.result["form"]["install_command"] == '"npp.8.7.0.Installer.x64.exe" /S'
    assert job.result["existing"]["id"] == NOTEPAD
    assert "match" not in job.result
    assert job.steps[-1] == "step.analyze"


def test_an_installer_without_an_app_is_matched_against_intune(flow, job, graph):
    flow.analyze(job, installer(job), graph, "")

    assert job.data["app_id"] is None
    assert "candidates" in job.result["match"]
    assert job.data["match"] == job.result["match"]


def test_the_review_can_switch_to_a_separate_app(flow, job, graph):
    flow.analyze(job, installer(job), graph, NOTEPAD)
    review = flow.review(graph, job, None)

    assert review["existing"] is None
    assert job.data["existing"] is None
    assert job.data["older"] == []


def test_a_form_is_checked_before_anything_is_sent(flow, job, graph):
    flow.analyze(job, installer(job), graph, "")
    job.data["existing"] = None
    form = dict(job.result["form"], publisher="")
    with pytest.raises(FormError) as raised:
        flow.check(job, form)
    assert str(raised.value) == "error.publisher_required"


def test_the_mode_follows_the_app_being_updated(flow, job, graph):
    flow.analyze(job, installer(job), graph, NOTEPAD)
    form = dict(job.result["form"], version="8.7.0", rollout="prod")
    form["detection"] = dict(form["detection"], value="8.7.0")

    assert flow.check(job, dict(form, mode="supersede")).mode == "supersede"
    assert flow.check(job, dict(form, mode="inplace")).mode == "inplace"
    with pytest.raises(FormError) as raised:
        flow.check(job, dict(form, mode="sideways"))
    assert str(raised.value) == "error.bad_mode"


def test_a_publication_supersedes_the_app_and_records_its_outcome(flow, job, graph, intune):
    flow.analyze(job, installer(job), graph, NOTEPAD)
    form = dict(job.result["form"], mode="supersede", rollout="prod", version="8.7.0")
    form["detection"] = dict(form["detection"], value="8.7.0")
    plan = flow.check(job, form)

    outcome = flow.publish(job, form, plan, graph, saved_by="admin@example.test")

    assert outcome["mode"] == "supersede"
    new_id = outcome["app_id"]
    assert intune.apps[new_id]["displayVersion"] == "8.7.0"
    assert job.result["outcome"] == outcome
    assert "step.package" in job.steps


def test_the_publication_acts_on_the_app_that_was_checked(flow, job, graph, intune):
    """A second tab may switch the review to another app between the check and the claim:
    the publication still updates the app the check accepted."""
    flow.analyze(job, installer(job), graph, NOTEPAD)
    form = dict(job.result["form"], mode="supersede", rollout="prod", version="8.7.0")
    form["detection"] = dict(form["detection"], value="8.7.0")
    plan = flow.check(job, form)
    job.data["existing"], job.data["older"] = None, ["app-2"]

    outcome = flow.publish(job, form, plan, graph, saved_by="admin@example.test")

    assert outcome["mode"] == "supersede"
    assert plan.existing["id"] == NOTEPAD
    assert "app-2" in intune.apps, "an app the check never saw is not cleaned up"
