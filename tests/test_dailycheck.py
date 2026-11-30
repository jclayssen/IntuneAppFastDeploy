"""The once-a-day gate shared by the rule sweeps."""

import logging

import pytest

from iafd.auth import Session
from iafd.config import BASE_PERMISSION, FEATURE_PERMISSIONS
from iafd.dailycheck import CHECK_INTERVAL, DailyCheck, SweepResult

(INVENTORY_PERMISSION,) = FEATURE_PERMISSIONS["device_inventory"]


class Probe(DailyCheck):
    subject = "probe"

    def __init__(self, completed: bool = True) -> None:
        super().__init__("device_inventory", "iafd-probe", logging.getLogger("iafd.test"))
        self.completed = completed
        self.runs = 0
        self.now = 1_000_000.0
        self.clock = lambda: self.now
        self.start = lambda fn: fn()

    def run(self, session) -> SweepResult:
        self.runs += 1
        return SweepResult(self.completed, [])


def make_session(*permissions: str) -> Session:
    return Session(
        id="s",
        user_id="u",
        user_name="Admin",
        login="admin@example.com",
        home_account_id="h",
        expires=0.0,
        permissions=frozenset(permissions or (BASE_PERMISSION, INVENTORY_PERMISSION)),
    )


def test_runs_once_a_day():
    probe = Probe()
    session = make_session()

    assert probe.on_sign_in(session) is True
    assert probe.on_sign_in(session) is False
    probe.now += CHECK_INTERVAL
    assert probe.on_sign_in(session) is True
    assert probe.runs == 2


def test_not_completed_retries_next_sign_in():
    probe = Probe(completed=False)
    session = make_session()

    assert probe.on_sign_in(session) is True
    assert probe.on_sign_in(session) is True
    assert probe.last_done is None


def test_missing_feature_permission_skips():
    probe = Probe()

    assert probe.on_sign_in(make_session(BASE_PERMISSION)) is False
    assert probe.runs == 0


def test_start_failure_resets_running():
    probe = Probe()

    def boom(fn):
        raise RuntimeError("no thread")

    probe.start = boom
    with pytest.raises(RuntimeError):
        probe.on_sign_in(make_session())
    assert probe.running is False
