"""The registry of automations: what the Automations page shows, and the sign-in loop."""

import logging

from iafd.auth import Session
from iafd.automations import Kind, Registry
from iafd.automationstore import AutomationStore
from iafd.config import BASE_PERMISSION, FEATURE_PERMISSIONS
from iafd.dailycheck import CHECK_INTERVAL, DailyCheck, SweepResult

(INVENTORY,) = FEATURE_PERMISSIONS["device_inventory"]
NOW = 1_800_000_000.0


class Probe(DailyCheck):
    subject = "probe"

    def __init__(self, completed: bool = True) -> None:
        super().__init__("device_inventory", "iafd-probe", logging.getLogger("iafd.test"))
        self.completed = completed
        self.runs = 0
        self.now = NOW
        self.clock = lambda: self.now
        self.start = lambda fn: fn()

    def run(self, session) -> SweepResult:
        self.runs += 1
        return SweepResult(self.completed, [{"id": "x"}])


def session(*permissions: str) -> Session:
    return Session(
        id="s",
        user_id="u",
        user_name="Admin",
        login="admin@example.com",
        home_account_id="h",
        expires=0.0,
        permissions=frozenset(permissions or (BASE_PERMISSION, INVENTORY)),
    )


def registry(tmp_path, *checks: Probe, note=None) -> Registry:
    found = Registry(AutomationStore(tmp_path / "config"))
    for number, check in enumerate(checks):
        found.register(
            Kind(
                id=f"probe{number}",
                label_key="auto.removal_sweep",
                hint_key="auto.removal_sweep_hint",
                feature="device_inventory",
                check=check,
                settings_route="#/updates/windows" if number else "",
                note=note,
            )
        )
    return found


def test_a_check_never_run_is_waiting_for_a_sign_in(tmp_path):
    (row,) = registry(tmp_path, Probe()).describe(session().permissions, NOW)
    assert row["id"] == "probe0"
    assert row["status"] == "waiting"
    assert row["enabled"] and not row["locked"]
    assert row["last_done"] is None and row["due_at"] is None
    assert row["last_run"] is None
    assert row["label_key"] == "auto.removal_sweep"


def test_a_check_done_today_is_ok_until_the_next_day(tmp_path):
    probe = Probe()
    found = registry(tmp_path, probe)
    found.on_sign_in(session())

    (row,) = found.describe(session().permissions, NOW + 60)
    assert row["status"] == "ok"
    assert row["last_run"]["result"] == "done"
    assert row["last_run"]["count"] == 1
    assert row["due_at"] is not None
    (later,) = found.describe(session().permissions, NOW + CHECK_INTERVAL)
    assert later["status"] == "waiting"


def test_a_person_missing_the_feature_sees_it_locked_with_what_to_grant(tmp_path):
    (row,) = registry(tmp_path, Probe()).describe(frozenset({BASE_PERMISSION}), NOW)
    assert row["locked"]
    assert row["missing"] == [INVENTORY]


def test_a_switched_off_automation_is_disabled_and_skipped_at_sign_in(tmp_path):
    probe = Probe()
    found = registry(tmp_path, probe)
    found.store.set_enabled("probe0", False, "admin@example.com", "now")

    found.on_sign_in(session())
    (row,) = found.describe(session().permissions, NOW)
    assert row["status"] == "disabled"
    assert probe.runs == 0


def test_a_running_check_shows_as_running(tmp_path):
    probe = Probe()
    probe.start = lambda fn: None  # never ends
    found = registry(tmp_path, probe)
    found.on_sign_in(session())
    (row,) = found.describe(session().permissions, NOW)
    assert row["status"] == "running"


def test_one_check_failing_to_start_does_not_stop_the_others(tmp_path):
    broken, fine = Probe(), Probe()

    def boom(fn):
        raise RuntimeError("no thread")

    broken.start = boom
    registry(tmp_path, broken, fine).on_sign_in(session())
    assert fine.runs == 1


def test_a_note_and_a_settings_link_are_passed_on(tmp_path):
    rows = registry(tmp_path, Probe(), Probe(), note=lambda: "auto.windows_build_manual").describe(
        session().permissions, NOW
    )
    assert [row["settings_route"] for row in rows] == ["", "#/updates/windows"]
    assert {row["note_key"] for row in rows} == {"auto.windows_build_manual"}


def test_an_unknown_id_is_not_found(tmp_path):
    assert registry(tmp_path, Probe()).get("nope") is None
    assert registry(tmp_path, Probe()).get("probe0") is not None


# --------------------------------------------------------------------------- notifications


class Alerts:
    """Stands for the notifier: keeps what it is given."""

    def __init__(self, probe: Probe | None = None) -> None:
        self.alerts = []
        self.expiry_checks: list[float] = []
        self.probe = probe
        self.running_when_told: list[bool] = []

    def emit(self, alert):
        if self.probe is not None:
            self.running_when_told.append(self.probe.is_running())
        self.alerts.append(alert)
        return {}

    def check_expiry(self, now):
        self.expiry_checks.append(now)


class Broken(Probe):
    def run(self, session):
        raise RuntimeError("Graph down")


def notified_registry(tmp_path, check: Probe, alerts: Alerts) -> Registry:
    found = Registry(AutomationStore(tmp_path / "config"), alerts)
    found.register(
        Kind(
            id="removal_sweep",
            label_key="auto.removal_sweep",
            hint_key="auto.removal_sweep_hint",
            feature="device_inventory",
            check=check,
            settings_route="#/removals",
        )
    )
    return found


def test_a_check_that_stops_on_an_error_raises_a_failed_alert(tmp_path, caplog):
    probe = Broken()
    alerts = Alerts(probe)
    notified_registry(tmp_path, probe, alerts).on_sign_in(session())

    (alert,) = alerts.alerts
    assert alert.event == "failed"
    assert alert.automation == "removal_sweep"
    assert alert.label_key == "auto.removal_sweep"
    assert alert.route == "#/removals"
    assert alert.key == "2027-01-15"  # the day the run ended, UTC
    assert alert.values == {"time": "2027-01-15 08:00 UTC", "who": "admin@example.com"}
    assert alerts.running_when_told == [False], "told once the check is over"


def test_a_check_that_completes_or_stays_incomplete_raises_nothing(tmp_path):
    alerts = Alerts()
    notified_registry(tmp_path, Probe(completed=True), alerts).on_sign_in(session())
    notified_registry(tmp_path / "b", Probe(completed=False), alerts).on_sign_in(session())
    assert alerts.alerts == []


def test_a_notifier_that_breaks_never_breaks_the_check(tmp_path, caplog):
    class Failing(Alerts):
        def emit(self, alert):
            raise RuntimeError("smtp down")

    probe = Broken()
    found = notified_registry(tmp_path, probe, Failing())
    found.on_sign_in(session())
    assert not probe.is_running()
    assert "could not be notified" in caplog.text


def test_the_daily_pass_checks_the_certificates(tmp_path):
    alerts = Alerts()
    notified_registry(tmp_path, Probe(), alerts).daily_pass(NOW)
    assert alerts.expiry_checks == [NOW]


def test_the_daily_pass_runs_the_work_that_needs_no_token_one_failure_stopping_none(tmp_path):
    registry = Registry(AutomationStore(tmp_path / "config"))
    seen = []

    def broken(now):
        raise RuntimeError("source down")

    registry.timer_work += [broken, seen.append]
    registry.daily_pass(42.0)
    assert seen == [42.0]


# --------------------------------------------------------------------------- app-only


class FakeIdentity:
    """Stands for ``apponly.AppIdentity``."""

    def __init__(self, state="ready", permissions=None, error=None):
        self._state = state
        self.permissions = permissions or {BASE_PERMISSION, INVENTORY}
        self.error = error
        self.asked: list[str] = []

    def state(self):
        return self._state

    def describe(self):
        return {"state": self._state, "missing": [], "client_id": "c", "not_after": None}

    def session(self, automation_id):
        self.asked.append(automation_id)
        if self.error is not None:
            raise self.error
        return Session(
            id=f"app:{automation_id}",
            user_id="",
            user_name="",
            login=f"app:{automation_id}",
            home_account_id="",
            expires=0.0,
            permissions=frozenset(self.permissions),
            kind="app",
        )


class AppAlerts:
    def __init__(self):
        self.sent = []

    def emit(self, alert):
        self.sent.append(alert)
        return {}

    def check_expiry(self, now):
        pass


def app_registry(tmp_path, identity, probe=None, kind_id="win32_apps", notifier=None):
    store = AutomationStore(tmp_path / "config")
    found = Registry(store, notifier, app=identity)
    probe = probe or Probe()
    found.register(
        Kind(kind_id, "auto.win32_apps", "auto.win32_apps_hint", "device_inventory", probe)
    )
    return found, store, probe


def test_the_timer_runs_an_automation_switched_to_the_tool(tmp_path):
    identity = FakeIdentity()
    found, store, probe = app_registry(tmp_path, identity)
    store.set_execution("win32_apps", "app", "admin@example.com", "now")

    found.daily_pass(NOW)

    assert probe.runs == 1
    assert identity.asked == ["win32_apps"]
    (run,) = store.runs()
    assert run["actor"] == "app:win32_apps"
    assert run["trigger"] == "timer"
    assert run["result"] == "done"


def test_the_timer_leaves_an_automation_run_by_people_to_them(tmp_path):
    identity = FakeIdentity()
    found, _, probe = app_registry(tmp_path, identity)

    found.daily_pass(NOW)

    assert probe.runs == 0
    assert identity.asked == []


def test_a_kind_that_may_never_act_as_the_tool_is_not_run_even_when_the_file_says_so(tmp_path):
    identity = FakeIdentity()
    found, store, probe = app_registry(tmp_path, identity, kind_id="removal_sweep")
    store.set_execution("removal_sweep", "app", "someone", "now")

    found.daily_pass(NOW)

    assert probe.runs == 0
    assert identity.asked == []


def test_a_pause_from_the_page_stops_the_tool(tmp_path):
    identity = FakeIdentity()
    found, store, probe = app_registry(tmp_path, identity)
    store.set_execution("win32_apps", "app", "a", "now")
    store.set_app_only_paused(True, "a", "now")

    found.daily_pass(NOW)

    assert probe.runs == 0
    assert identity.asked == []


def test_an_identity_cut_or_not_set_runs_nothing(tmp_path):
    for state in ("disabled", "not_configured", "same_registration"):
        identity = FakeIdentity(state)
        found, store, probe = app_registry(tmp_path / state, identity)
        store.set_execution("win32_apps", "app", "a", "now")

        found.daily_pass(NOW)

        assert probe.runs == 0, state
        assert identity.asked == [], state


def test_an_automation_switched_off_is_not_run_by_the_tool(tmp_path):
    identity = FakeIdentity()
    found, store, probe = app_registry(tmp_path, identity)
    store.set_execution("win32_apps", "app", "a", "now")
    store.set_enabled("win32_apps", False, "a", "now")

    found.daily_pass(NOW)

    assert probe.runs == 0


def test_a_check_already_done_today_by_a_person_is_not_run_again(tmp_path):
    identity = FakeIdentity()
    found, store, probe = app_registry(tmp_path, identity)
    store.set_execution("win32_apps", "app", "a", "now")
    found.on_sign_in(session())

    found.daily_pass(NOW + 60)

    assert probe.runs == 1


def test_the_tool_without_the_permissions_of_the_section_runs_nothing_and_says_so(tmp_path):
    identity = FakeIdentity(permissions={BASE_PERMISSION})
    alerts = AppAlerts()
    found, store, probe = app_registry(tmp_path, identity, notifier=alerts)
    store.set_execution("win32_apps", "app", "a", "now")

    found.daily_pass(NOW)

    assert probe.runs == 0
    (run,) = store.runs()
    assert run["result"] == "locked"
    assert run["actor"] == "app:win32_apps"
    (alert,) = alerts.sent
    assert alert.event == "failed"


def test_entra_refusing_the_tool_is_recorded_and_announced(tmp_path):
    from iafd.apponly import AppOnlyError

    identity = FakeIdentity(error=AppOnlyError("error.app_only_token", "invalid_client"))
    alerts = AppAlerts()
    found, store, probe = app_registry(tmp_path, identity, notifier=alerts)
    store.set_execution("win32_apps", "app", "a", "now")

    found.daily_pass(NOW)

    assert probe.runs == 0
    (run,) = store.runs()
    assert run["result"] == "error"
    assert run["trigger"] == "timer"
    assert [alert.event for alert in alerts.sent] == ["failed"]


def test_the_page_says_how_each_automation_runs(tmp_path):
    found, store, _ = app_registry(tmp_path, FakeIdentity())
    store.set_execution("win32_apps", "app", "a", "now")

    (row,) = found.describe(session().permissions, NOW)

    assert row["execution"] == "app"
    assert row["app_capable"] is True
    state = found.app_only_state()
    assert state["state"] == "ready"
    assert state["paused"] is False


def test_without_an_identity_the_page_says_not_configured(tmp_path):
    found = Registry(AutomationStore(tmp_path / "config"))

    assert found.app_only_state()["state"] == "not_configured"


def test_a_check_outside_the_allowed_kinds_refuses_to_run_as_the_tool(tmp_path):
    import pytest

    probe = Probe()
    found, _, _ = app_registry(tmp_path, FakeIdentity(), probe=probe, kind_id="removal_sweep")
    with pytest.raises(ValueError):
        probe.run_app(FakeIdentity().session("removal_sweep"))
    assert probe.runs == 0


def test_an_identity_that_cannot_be_read_never_stops_the_daily_pass(tmp_path):
    class Broken(FakeIdentity):
        def state(self):
            raise OSError("disk")

    found, store, probe = app_registry(tmp_path, Broken())
    store.set_execution("win32_apps", "app", "a", "now")
    ran = []
    found.timer_work.append(ran.append)

    found.daily_pass(NOW)

    assert ran == [NOW]
    assert probe.runs == 0
