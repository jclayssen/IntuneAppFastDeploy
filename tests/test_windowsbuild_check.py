"""The daily check of the Windows build thresholds, started at the first sign-in of the day."""

import logging
from datetime import UTC, datetime

import pytest

from iafd import windowsbuild, windowsbuildflow
from iafd.auth import AuthError, Session
from iafd.config import BASE_PERMISSION, FEATURE_PERMISSIONS
from iafd.graph import Graph, GraphError
from iafd.store import WindowsBuildStore
from iafd.windowsbuildcheck import WindowsBuildCheck

from .fake_intune import BASE, FakeIntune
from .windowsbuild_data import OS_VERSIONS, policy_with, seed

NOW = datetime.now(UTC)
ALL_PERMISSIONS = frozenset(
    {BASE_PERMISSION, *(p for perms in FEATURE_PERMISSIONS.values() for p in perms)}
)


class Setup:
    def __init__(self, tmp_path):
        self.intune = FakeIntune()
        for number in range(len(OS_VERSIONS)):
            self.intune.add_device(f"PC-{number + 1:02d}", f"user{number + 1}@example.test", [])
        seed(self.intune, NOW)
        self.store = WindowsBuildStore(tmp_path)
        self.made = 0
        self.check = WindowsBuildCheck(self.store, self._graph)
        self.check.clock = lambda: NOW.timestamp()
        self.session = Session(
            "sid",
            "uid",
            "Admin",
            "admin@example.test",
            "home",
            NOW.timestamp() + 3600,
            permissions=ALL_PERMISSIONS,
        )

    def _graph(self, _session):
        self.made += 1
        return Graph(
            lambda: "test-token", BASE, transport=self.intune.transport(), sleep=lambda _: None
        )

    def automatic(self, ranges, **settings):
        policy_id = policy_with(self.intune, ranges)
        self.store.update_settings(
            {"policy_id": policy_id, "mode": "automatic", "versions": ["24H2", "25H2"], **settings}
        )
        return policy_id

    def lows(self, policy_id):
        policy = self.intune.compliance_policies[policy_id]
        return {build: low for build, (low, _) in windowsbuild.current_ranges(policy).items()}

    def writes(self):
        return [(m, p) for m, p, _ in self.intune.compliance_requests if m != "GET"]


@pytest.fixture
def setup(tmp_path):
    return Setup(tmp_path)


def test_the_daily_check_raises_existing_ranges(setup):
    policy_id = setup.automatic({26100: 6899, 22631: 4000})
    result = setup.check.run(setup.session)
    assert result.completed
    assert setup.lows(policy_id) == {26100: 7171, 22631: 4000}
    assert len(setup.writes()) == 1
    assert len(setup.store.history()) == 1


def test_the_daily_check_never_lowers(setup):
    policy_id = setup.automatic({26100: 7462, 26200: 7462})
    assert setup.check.run(setup.session).completed
    assert setup.lows(policy_id) == {26100: 7462, 26200: 7462}
    assert setup.writes() == []
    assert setup.store.history() == []


def test_the_daily_check_never_adds_a_first_range(setup):
    policy_id = setup.automatic({})
    assert setup.check.run(setup.session).completed
    assert setup.lows(policy_id) == {}
    assert setup.writes() == []


def test_manual_mode_does_nothing_at_sign_in(setup):
    policy_id = policy_with(setup.intune, {26100: 6899})
    setup.store.update_settings({"policy_id": policy_id, "versions": ["24H2"]})
    assert setup.check.run(setup.session).completed
    assert setup.made == 0
    assert setup.lows(policy_id) == {26100: 6899}
    assert setup.writes() == []


def test_without_a_policy_nothing_is_written(setup):
    setup.store.update_settings({"mode": "automatic", "versions": ["24H2"]})
    assert setup.check.run(setup.session).completed
    assert setup.writes() == []
    assert setup.store.history() == []


def test_a_graph_error_does_not_count_the_check(setup, monkeypatch, caplog):
    setup.automatic({26100: 6899})

    def refused(self):
        raise GraphError(500, "InternalServerError", "secret-token-text")

    monkeypatch.setattr(Graph, "windows_update_catalog", refused)
    with caplog.at_level(logging.WARNING, logger="iafd.windowsbuild"):
        assert not setup.check.run(setup.session).completed
    assert "HTTP 500 InternalServerError" in caplog.text
    assert "secret-token-text" not in caplog.text

    def signed_out(self):
        raise AuthError("session_expired")

    monkeypatch.setattr(Graph, "windows_update_catalog", signed_out)
    assert not setup.check.run(setup.session).completed
    assert setup.writes() == []


def test_the_history_names_the_account_of_the_sign_in(setup):
    setup.automatic({26100: 6899})
    result = setup.check.run(setup.session)
    [entry] = result.ended
    assert entry["automatic"] is True and entry["by"] == "admin@example.test"
    assert setup.store.history()[0]["by"] == "admin@example.test"


def test_the_history_of_an_automatic_raise_names_who_set_what_it_follows(setup):
    """The sign-in only starts the raise: the person who chose the mode, the lag or the
    versions decided it, and is named too."""
    policy_id = policy_with(setup.intune, {26100: 6899})
    setup.store.update_settings({"policy_id": policy_id})
    settings = {"mode": "automatic", "versions": ["24H2", "25H2"]}
    windowsbuildflow.change_settings(setup.store, "owner@example.test", NOW, settings)
    # The grace period does not change what the raise writes: its author is not the one.
    windowsbuildflow.change_settings(setup.store, "other@example.test", NOW, {"grace_days": 3})

    [entry] = setup.check.run(setup.session).ended

    assert entry["by"] == "admin@example.test"
    assert entry["settings_by"] == "owner@example.test"
    assert setup.store.history()[0]["settings_by"] == "owner@example.test"


def test_an_automatic_raise_counts_and_logs_the_devices_it_leaves_below(setup, caplog):
    setup.automatic({26100: 6899, 22631: 4000})

    with caplog.at_level(logging.INFO, logger="iafd.windowsbuild"):
        [entry] = setup.check.run(setup.session).ended

    # 24H2 is raised to 7171: PC-02 (6899) falls below, PC-03 reports no revision.
    assert entry["below"] == 1
    assert "1 device(s) below" in caplog.text
