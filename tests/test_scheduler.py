"""The daily timer: once a day at the set local time, one per config folder."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from iafd.automations import Registry
from iafd.automationstore import AutomationStore
from iafd.scheduler import Scheduler

PARIS = ZoneInfo("Europe/Paris")


def at(year, month, day, hour, minute, tz=PARIS) -> float:
    return datetime(year, month, day, hour, minute, tzinfo=tz).timestamp()


class Recorder(Registry):
    def __init__(self, store):
        super().__init__(store)
        self.passes: list[float] = []

    def daily_pass(self, now: float) -> None:
        self.passes.append(now)


@pytest.fixture
def config(tmp_path):
    return tmp_path / "config"


def scheduler(config, **kwargs) -> tuple[Scheduler, Recorder]:
    store = AutomationStore(config)
    found = Recorder(store)
    return Scheduler(store, found, config / ".scheduler.lock", **kwargs), found


def test_the_pass_runs_once_a_day_at_the_set_local_time(config):
    timer, found = scheduler(config)
    assert timer.start(thread=False)
    try:
        assert not timer.tick(at(2026, 12, 3, 6, 39))
        assert timer.tick(at(2026, 12, 3, 6, 40))
        assert not timer.tick(at(2026, 12, 3, 18, 0))
        assert not timer.tick(at(2026, 12, 4, 6, 0))
        assert timer.tick(at(2026, 12, 4, 7, 0))  # late, but still that day
    finally:
        timer.close()
    assert len(found.passes) == 2


def test_a_restart_the_same_day_does_not_run_the_pass_again(config):
    first, _ = scheduler(config)
    first.start(thread=False)
    first.tick(at(2026, 12, 3, 6, 45))
    first.close()

    second, found = scheduler(config)
    second.start(thread=False)
    try:
        assert not second.tick(at(2026, 12, 3, 9, 0))
    finally:
        second.close()
    assert found.passes == []


def test_the_pass_runs_on_the_day_the_clocks_go_forward(config):
    timer, found = scheduler(config)
    timer.store.update_settings({"daily_at": "02:30"}, "admin@x", "now")
    timer.start(thread=False)
    try:
        # 2026-03-29: 02:00 becomes 03:00 in Paris, 02:30 never happens.
        assert timer.tick(datetime(2026, 3, 29, 1, 5, tzinfo=UTC).timestamp())  # 03:05 local
    finally:
        timer.close()
    assert len(found.passes) == 1


def test_the_time_zone_decides_the_day(config):
    timer, found = scheduler(config)
    timer.store.update_settings({"tz": "America/New_York", "daily_at": "06:40"}, "a", "now")
    timer.start(thread=False)
    try:
        # 08:00 in Paris is 02:00 in New York: not yet.
        assert not timer.tick(at(2026, 12, 3, 8, 0))
        assert timer.tick(at(2026, 12, 3, 6, 41, ZoneInfo("America/New_York")))
    finally:
        timer.close()


def test_the_next_pass_is_today_or_tomorrow(config):
    timer, _ = scheduler(config)
    timer.start(thread=False)
    try:
        assert timer.next_pass(at(2026, 12, 3, 5, 0)) == "2026-12-03T05:40:00Z"
        timer.tick(at(2026, 12, 3, 7, 0))
        assert timer.next_pass(at(2026, 12, 3, 7, 0)) == "2026-12-04T05:40:00Z"
    finally:
        timer.close()


def test_a_second_scheduler_on_the_same_folder_stays_passive(config):
    first, _ = scheduler(config)
    second, found = scheduler(config)
    assert first.start(thread=False)
    try:
        assert not second.start(thread=False)
        assert not second.active
        assert not second.tick(at(2026, 12, 3, 7, 0))
        assert found.passes == []
    finally:
        first.close()
    assert second.start(thread=False), "free again once the first one stops"
    second.close()


def test_an_error_in_the_pass_is_logged_and_the_day_still_counts(config, caplog):
    timer, found = scheduler(config)

    def boom(now):
        raise RuntimeError("down")

    found.daily_pass = boom
    timer.start(thread=False)
    try:
        assert timer.tick(at(2026, 12, 3, 7, 0))
    finally:
        timer.close()
    assert "daily pass" in caplog.text
    assert timer.store.last_pass_day() == "2026-12-03"


def test_the_thread_starts_and_stops(config):
    timer, found = scheduler(config, interval=0.01)
    timer.clock = lambda: at(2026, 12, 3, 7, 0)
    assert timer.start()
    try:
        for _ in range(200):
            if found.passes:
                break
            timer._stop.wait(0.01)
    finally:
        timer.close()
    assert len(found.passes) == 1
    assert timer._thread is None or not timer._thread.is_alive()


def test_a_time_zone_change_never_runs_a_second_pass_the_same_morning(config):
    timer, found = scheduler(config)
    timer.start(thread=False)
    try:
        assert timer.tick(at(2026, 12, 3, 6, 45))  # Paris
        # Kiritimati is 11 hours ahead: it is already the 4th there, past 06:40.
        timer.store.update_settings({"tz": "Pacific/Kiritimati"}, "a", "now")
        assert not timer.tick(at(2026, 12, 3, 8, 0))
    finally:
        timer.close()
    assert len(found.passes) == 1
