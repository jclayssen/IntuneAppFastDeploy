"""Update rules end themselves once done, gone or expired, at the first sign-in of the day."""

import logging
import time

import pytest
from fastapi.testclient import TestClient

from iafd import updatepush
from iafd.auth import COOKIE, AuthError, Session
from iafd.config import BASE_PERMISSION, FEATURE_PERMISSIONS
from iafd.devicegroups import ObjectIds
from iafd.graph import Graph, GraphError
from iafd.store import UpdateStore
from iafd.updatesweep import UpdateSweeper

from .demo import build
from .fake_intune import BASE, FakeIntune

DAY = 86400
ALL_PERMISSIONS = frozenset(
    {BASE_PERMISSION, *(p for perms in FEATURE_PERMISSIONS.values() for p in perms)}
)


class Setup:
    def __init__(self, tmp_path, permissions=ALL_PERMISSIONS):
        self.tmp_path = tmp_path
        self.intune = FakeIntune()
        self.token = lambda: "test-token"
        self.graph = self._graph()
        self.store = UpdateStore(tmp_path)
        self.sweeper = UpdateSweeper(self.store, lambda _session: self._graph())
        self.now = time.time()
        self.sweeper.clock = lambda: self.now
        self.session = Session(
            "sid", "uid", "Admin", "admin@x.test", "home", self.now + 3600, permissions=permissions
        )

    def _graph(self):
        return Graph(
            lambda: self.token(), BASE, transport=self.intune.transport(), sleep=lambda _: None
        )

    def push(self, package_id="Git.Git", count=2, start=1):
        found = tuple(
            self.intune.add_device(f"PC-{n}", f"u{n}@x.test", [])
            for n in range(start, start + count)
        )
        item = updatepush.PushItem(package_id, "machine", "2.47.1", "Git", found)
        result = updatepush.push_package(
            self.graph,
            self.store,
            item,
            "admin@x.test",
            self.tmp_path / "work",
            ObjectIds(self.graph),
            lambda _: None,
            lambda *_: None,
        )
        return result["rule_id"]

    def finish(self, rule_id, devices=None, state="installed"):
        rule = self.store.get(rule_id)
        ids = devices or [d["id"] for d in rule["devices"]]
        self.intune.update_results[rule_id] = dict.fromkeys(ids, state)

    def delete_app(self, rule_id):
        self.graph.assign(rule_id, [])
        self.graph.delete_app(rule_id)


def test_done_rule_ends(tmp_path):
    setup = Setup(tmp_path)
    rule_id = setup.push()
    setup.finish(rule_id)
    result = setup.sweeper.run(setup.session)
    assert result.completed
    [entry] = result.ended
    assert entry["reason"] == "done" and entry["ended_by"] == "admin@x.test"
    assert setup.store.get(rule_id) is None
    assert rule_id not in setup.intune.apps
    assert [e["id"] for e in setup.store.ended()] == [rule_id]


def test_not_done_rule_kept(tmp_path):
    setup = Setup(tmp_path)
    rule_id = setup.push()
    setup.finish(rule_id, devices=["dev-1"])  # dev-2 stays pending
    result = setup.sweeper.run(setup.session)
    assert result.completed and result.ended == []
    assert setup.store.get(rule_id) is not None and rule_id in setup.intune.apps


def test_expired_rule_ends_with_pending_count(tmp_path):
    setup = Setup(tmp_path)
    rule_id = setup.push()
    setup.finish(rule_id, devices=["dev-1"])
    setup.now += 31 * DAY
    [entry] = setup.sweeper.run(setup.session).ended
    assert entry["reason"] == "expired" and entry["pending"] == 1
    assert setup.store.get(rule_id) is None


def test_extension_delays_expiry(tmp_path):
    setup = Setup(tmp_path)
    rule_id = setup.push()
    rule = setup.store.get(rule_id)
    setup.now += 31 * DAY
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(setup.now - 5 * DAY))
    assert setup.store.replace(rule, {**rule, "extended_at": stamp})
    result = setup.sweeper.run(setup.session)
    assert result.completed and result.ended == []
    assert setup.store.get(rule_id) is not None


def test_app_gone_cleans_rule(tmp_path):
    setup = Setup(tmp_path)
    rule_id = setup.push()
    setup.delete_app(rule_id)
    [entry] = setup.sweeper.run(setup.session).ended
    assert entry["reason"] == "app_gone"
    assert setup.store.get(rule_id) is None


def test_expired_rule_with_app_gone_counts_all_devices(tmp_path):
    setup = Setup(tmp_path)
    rule_id = setup.push()
    setup.delete_app(rule_id)
    setup.now += 31 * DAY
    [entry] = setup.sweeper.run(setup.session).ended
    assert entry["reason"] == "expired" and entry["pending"] == 2


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_rule_does_not_stop_the_next_one(tmp_path, status):
    setup = Setup(tmp_path)
    first = setup.push()
    second = setup.push("Other.Pkg", start=3)
    setup.finish(first)
    setup.finish(second)
    refused, good = (rule["id"] for rule in setup.store.all())
    if status == 403:
        setup.intune.refused_apps = {refused}  # the first one met is refused
    else:

        def make_graph(_session):
            graph = setup._graph()
            real = graph.device_statuses

            def statuses(app_id):
                if app_id == refused:
                    raise GraphError(401, "Unauthorized", "")
                return real(app_id)

            graph.device_statuses = statuses
            return graph

        setup.sweeper.make_graph = make_graph
    result = setup.sweeper.run(setup.session)
    assert not result.completed  # the day is not done: the refused rule waits
    assert [entry["id"] for entry in result.ended] == [good]
    assert setup.store.get(refused) is not None and setup.store.get(good) is None


def test_without_device_groups_not_completed(tmp_path):
    setup = Setup(tmp_path, permissions=frozenset({BASE_PERMISSION}))
    rule_id = setup.push()
    setup.finish(rule_id)
    result = setup.sweeper.run(setup.session)
    assert not result.completed and result.ended == []
    assert setup.store.get(rule_id) is not None


def test_signed_out_stops_check(tmp_path):
    setup = Setup(tmp_path)
    rule_id = setup.push()
    setup.finish(rule_id)

    def expired_token():
        raise AuthError("session_expired")

    setup.token = expired_token
    result = setup.sweeper.run(setup.session)
    assert not result.completed
    assert setup.store.get(rule_id) is not None


def test_ended_rule_logs_reason_and_sign_in(tmp_path, caplog):
    setup = Setup(tmp_path)
    setup.finish(setup.push())
    with caplog.at_level(logging.INFO, logger="iafd.updates"):
        setup.sweeper.run(setup.session)
    lines = [r.getMessage() for r in caplog.records if "ended automatically" in r.getMessage()]
    assert len(lines) == 1 and "done" in lines[0] and "admin@x.test" in lines[0]


def test_status_report_404_with_app_present_keeps_rule(tmp_path, caplog):
    setup = Setup(tmp_path)
    rule_id = setup.push()
    setup.intune.statuses_not_found = True
    with caplog.at_level(logging.WARNING, logger="iafd.updates"):
        result = setup.sweeper.run(setup.session)
    assert result.completed and result.ended == []
    assert setup.store.get(rule_id) is not None and rule_id in setup.intune.apps
    assert any(rule_id in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)


def test_expired_rule_ends_even_when_statuses_cannot_be_read(tmp_path):
    setup = Setup(tmp_path)
    rule_id = setup.push()
    setup.intune.fail_statuses = True  # HTTP 400
    setup.now += 31 * DAY
    [entry] = setup.sweeper.run(setup.session).ended
    assert entry["reason"] == "expired" and entry["pending"] == 2
    assert setup.store.get(rule_id) is None


def test_expired_rule_ends_when_statuses_answer_404_and_app_exists(tmp_path):
    setup = Setup(tmp_path)
    setup.push()
    setup.intune.statuses_not_found = True
    setup.now += 31 * DAY
    [entry] = setup.sweeper.run(setup.session).ended
    assert entry["reason"] == "expired" and entry["pending"] == 2


def test_other_errors_are_logged_and_next_rule_is_checked(tmp_path, caplog):
    setup = Setup(tmp_path)
    broken = setup.push()
    fine = setup.push("Other.Pkg", start=3)
    setup.finish(broken)
    setup.finish(fine)

    def make_graph(_session):
        graph = setup._graph()
        real = graph.device_statuses

        def statuses(app_id):
            if app_id == broken:
                raise GraphError(500, "InternalServerError", "boom")
            return real(app_id)

        graph.device_statuses = statuses
        return graph

    setup.sweeper.make_graph = make_graph
    with caplog.at_level(logging.WARNING, logger="iafd.updates"):
        result = setup.sweeper.run(setup.session)
    assert result.completed
    assert [e["id"] for e in result.ended] == [fine]
    assert setup.store.get(broken) is not None
    assert any(broken in r.getMessage() for r in caplog.records)


@pytest.fixture
def client():
    with TestClient(build(group_picker=True)) as test_client:
        test_client.headers["X-IAFD"] = "1"
        yield test_client


def sign_in(client):
    return client.get("/auth/callback", params={"state": "s", "code": "c"}, follow_redirects=False)


def test_the_sign_in_survives_a_broken_update_sweeper(client, monkeypatch, caplog):
    def broken(_session):
        raise RuntimeError("a bug")

    monkeypatch.setattr(client.app.state.update_sweeper, "on_sign_in", broken)
    response = sign_in(client)
    assert response.headers["location"] == "/" and response.cookies.get(COOKIE)
    assert "RuntimeError: a bug" in caplog.text


def test_a_broken_removal_sweeper_does_not_stop_the_update_check(client, monkeypatch):
    def broken(_session):
        raise RuntimeError("a bug")

    called = []
    monkeypatch.setattr(client.app.state.removal_sweeper, "on_sign_in", broken)
    monkeypatch.setattr(client.app.state.update_sweeper, "on_sign_in", called.append)
    response = sign_in(client)
    assert response.headers["location"] == "/" and response.cookies.get(COOKIE)
    assert len(called) == 1


def test_app_outside_the_administrators_scope_tags_keeps_rule(tmp_path, caplog):
    """Seen on a real tenant: such an application answers 404, like a deleted one."""
    setup = Setup(tmp_path)
    rule_id = setup.push()
    setup.intune.out_of_scope.add(rule_id)
    with caplog.at_level(logging.WARNING, logger="iafd.updates"):
        result = setup.sweeper.run(setup.session)
    assert result.ended == []
    assert setup.store.get(rule_id) is not None and rule_id in setup.intune.apps
    assert any(rule_id in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)


def test_expired_rule_outside_the_scope_tags_keeps_its_app_and_group(tmp_path):
    setup = Setup(tmp_path)
    rule_id = setup.push()
    group_id = setup.store.get(rule_id)["device_group"]["id"]
    setup.intune.out_of_scope.add(rule_id)
    setup.now += 31 * DAY
    assert setup.sweeper.run(setup.session).ended == []
    assert setup.store.get(rule_id) is not None
    assert rule_id in setup.intune.apps and group_id in setup.intune.groups
