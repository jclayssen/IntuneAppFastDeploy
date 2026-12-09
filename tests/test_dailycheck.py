"""The once-a-day gate shared by the rule sweeps."""

import logging

import pytest

from iafd.auth import Session
from iafd.automationstore import AutomationStore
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


# --------------------------------------------------------------------------- with the store


def attached(tmp_path, completed: bool = True) -> Probe:
    probe = Probe(completed)
    probe.attach("probe", AutomationStore(tmp_path / "config"))
    return probe


def test_a_check_done_before_a_restart_is_not_run_again(tmp_path):
    probe = attached(tmp_path)
    assert probe.on_sign_in(make_session()) is True

    restarted = attached(tmp_path)  # a new container reads the same folder
    restarted.now = probe.now + 3600
    assert restarted.on_sign_in(make_session()) is False
    restarted.now = probe.now + CHECK_INTERVAL
    assert restarted.on_sign_in(make_session()) is True


def test_a_disabled_check_does_not_start_at_sign_in(tmp_path):
    probe = attached(tmp_path)
    probe.automations.set_enabled("probe", False, "admin@example.com", "now")

    assert probe.on_sign_in(make_session()) is False
    assert probe.run_now(make_session()) == "disabled"
    assert probe.runs == 0


def test_each_check_is_recorded_with_who_started_it(tmp_path):
    probe = attached(tmp_path)
    probe.on_sign_in(make_session())
    failing = attached(tmp_path, completed=False)
    failing.run_now(make_session())

    runs = probe.automations.runs()
    assert [run["result"] for run in runs] == ["incomplete", "done"]
    assert [run["trigger"] for run in runs] == ["run_now", "sign_in"]
    assert runs[1]["automation"] == "probe"
    assert runs[1]["actor"] == "delegated:admin@example.com"
    assert runs[1]["started"] and runs[1]["ended"]


def test_an_unexpected_error_is_recorded_without_the_message(tmp_path):
    probe = attached(tmp_path)

    def run(session):
        raise RuntimeError("token=secret")

    probe.run = run
    probe.on_sign_in(make_session())

    (entry,) = probe.automations.runs()
    assert entry["result"] == "error"
    assert "secret" not in str(entry)
    assert probe.automations.last_done("probe") is None


def test_run_now_ignores_the_daily_gate_but_not_a_running_check(tmp_path):
    probe = attached(tmp_path)
    assert probe.on_sign_in(make_session()) is True
    assert probe.run_now(make_session()) == "started"
    assert probe.runs == 2

    probe.start = lambda fn: None  # the thread never ends
    assert probe.run_now(make_session()) == "started"
    assert probe.run_now(make_session()) == "running"


def test_run_now_needs_the_feature(tmp_path):
    probe = attached(tmp_path)

    assert probe.run_now(make_session(BASE_PERMISSION)) == "locked"
    assert probe.runs == 0


def test_an_unreadable_store_never_breaks_the_sign_in(tmp_path):
    probe = attached(tmp_path)
    probe.automations.path.parent.mkdir(parents=True)
    probe.automations.path.write_text("{broken", encoding="utf-8")

    assert probe.on_sign_in(make_session()) is True  # falls back to memory
    assert probe.runs == 1
    assert probe.on_sign_in(make_session()) is False  # the gate held in memory


def test_a_check_whose_record_fails_unexpectedly_is_still_released(tmp_path):
    probe = attached(tmp_path)

    def broken(*args):
        raise RuntimeError("odd session")

    probe._record = broken
    assert probe.on_sign_in(make_session()) is True
    assert probe.running is False
    assert probe.last_done is not None


def test_the_run_is_told_even_when_its_record_fails(tmp_path):
    """A failed run whose store write breaks still reaches the notifications."""
    told = []

    class Broken(Probe):
        def run(self, session):
            raise RuntimeError("Graph down")

    probe = Broken()
    probe.attach("probe", AutomationStore(tmp_path / "config"), told.append)

    def broken(*args):
        raise RuntimeError("disk gone")

    probe._record = broken
    probe.on_sign_in(make_session())
    (entry,) = told
    assert entry["result"] == "error"
    assert entry["automation"] == "probe"
    assert entry["actor"] == "delegated:admin@example.com"


def test_a_session_that_cannot_be_named_still_gives_an_entry(tmp_path, monkeypatch):
    told = []
    probe = Probe()
    probe.attach("probe", AutomationStore(tmp_path / "config"), told.append)
    monkeypatch.setattr(
        "iafd.dailycheck.Actor.of_session", lambda session: (_ for _ in ()).throw(ValueError())
    )
    probe.on_sign_in(make_session())
    assert told[0]["actor"] == "delegated:"


class Refused(Probe):
    """A check that meets Intune's refusal, as a person without the role would."""

    def __init__(self, status: int) -> None:
        super().__init__()
        self.status = status

    def run(self, session) -> SweepResult:
        from iafd.graph import GraphError

        self.runs += 1
        raise GraphError(self.status, "Forbidden", "")


@pytest.mark.parametrize("status", [401, 403])
def test_a_refusal_by_intune_leaves_the_day_s_gate_unspent(tmp_path, status):
    store = AutomationStore(tmp_path)
    probe = Refused(status)
    probe.attach("removal_sweep", store)

    assert probe.on_sign_in(make_session()) is True
    assert probe.last_done is None
    assert store.last_done("removal_sweep") is None
    (run,) = store.runs(10)
    assert run["result"] == "incomplete"
    assert probe.on_sign_in(make_session()) is True, "the next sign-in tries again"
    assert probe.runs == 2


def test_the_role_of_a_sign_in_is_proven_in_the_check_s_thread_not_in_the_sign_in(tmp_path):
    store = AutomationStore(tmp_path)
    probe = Probe()
    asked = []
    started = []
    probe.start = started.append  # the thread is not run yet
    probe.attach("removal_sweep", store, prove=lambda session: asked.append(session.login) or False)

    assert probe.on_sign_in(make_session()) is True
    assert asked == []  # the sign-in itself never waits for Intune
    assert probe.running is True

    started[0]()  # the thread runs

    assert asked == ["admin@example.com"]
    assert probe.runs == 0 and probe.running is False
    assert probe.last_done is None
    assert store.runs(10) == []  # nothing ran: nothing to record


def test_a_proof_that_fails_on_an_error_starts_no_check_either(tmp_path):
    probe = Probe()

    def broken(_session):
        raise RuntimeError("no network")

    probe.attach("removal_sweep", AutomationStore(tmp_path), prove=broken)
    probe.on_sign_in(make_session())
    assert probe.runs == 0 and probe.running is False


def test_a_sign_in_with_an_intune_role_starts_the_check(tmp_path):
    probe = Probe()
    probe.attach("removal_sweep", AutomationStore(tmp_path), prove=lambda session: True)
    assert probe.on_sign_in(make_session()) is True
    assert probe.runs == 1


def test_run_now_is_not_held_by_the_sign_in_proof(tmp_path):
    """Run now's route proves the role itself, and answers the person when it fails."""
    probe = Probe()
    probe.attach("removal_sweep", AutomationStore(tmp_path), prove=lambda session: False)
    assert probe.run_now(make_session()) == "started"
