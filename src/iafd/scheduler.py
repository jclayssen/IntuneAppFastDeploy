"""The daily timer of the automations.

One thread, started and stopped with the application. It wakes every minute and, once a
day at the time set on the Automations page (in its time zone), runs the registry's daily
pass. The pass needs no token: what has to act in Intune waits for an administrator's
sign-in. The day of the last pass is kept in the store, so a restart the same day does
not run it again.

Two containers given the same ``config`` folder would run every pass twice: the first one
holds an exclusive lock on ``config/.scheduler.lock``, and any other stays passive.
"""

from __future__ import annotations

import contextlib
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import IO
from zoneinfo import ZoneInfo

from .automations import Registry
from .automationstore import AutomationStore
from .store import StoreError

log = logging.getLogger("iafd.automations")

INTERVAL = 60.0  # seconds between two looks at the clock
MIN_GAP = 12 * 3600.0  # two passes never closer than this, whatever the time zone does


def _lock(path: Path) -> IO | None:
    """An exclusive, non-blocking lock on ``path``; None when another process holds it or
    the folder cannot be written."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Never through a link left in the folder.
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        handle = os.fdopen(os.open(path, flags, 0o600), "r+b")
    except OSError as exc:
        log.warning("The automation timer stays off: %s cannot be opened (%s)", path.name, exc)
        return None
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def _unlock(handle: IO) -> None:
    with contextlib.suppress(OSError):
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    handle.close()


class Scheduler:
    def __init__(
        self,
        store: AutomationStore,
        registry: Registry,
        lock_path: Path,
        interval: float = INTERVAL,
    ) -> None:
        self.store = store
        self.registry = registry
        self.lock_path = lock_path
        self.interval = interval
        self.clock: Callable[[], float] = time.time
        self.active = False
        self._handle: IO | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, thread: bool = True) -> bool:
        """Take the lock and start the thread; False (passive) when another holds it."""
        self._handle = _lock(self.lock_path)
        self.active = self._handle is not None
        if not self.active:
            log.warning("Another instance runs the automation timer for this config folder")
            return False
        if thread:
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="iafd-automation-timer", daemon=True
            )
            self._thread.start()
        return True

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        if self._handle is not None:
            _unlock(self._handle)
            self._handle = None
        self.active = False

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick(self.clock())
            except Exception:
                log.exception("The automation timer failed; it tries again in a minute")
            self._stop.wait(self.interval)

    def _settings(self) -> tuple[ZoneInfo, int, int]:
        settings = self.store.settings()
        hour, minute = (int(part) for part in settings["daily_at"].split(":"))
        return ZoneInfo(settings["tz"]), hour, minute

    def tick(self, now: float) -> bool:
        """Run the daily pass if it is due; True when it ran."""
        if not self.active:
            return False
        try:
            tz, hour, minute = self._settings()
            local = datetime.fromtimestamp(now, tz)
            today = local.date().isoformat()
            if (local.hour, local.minute) < (hour, minute) or self.store.last_pass_day() == today:
                return False
            last = self.store.last_pass_at()
            if last is not None and 0 <= now - last < MIN_GAP:
                return False
            # Counted first: a pass that fails is not run again every minute.
            self.store.mark_pass(today, now)
        except StoreError as exc:
            log.warning("The automation timer cannot read its settings: %s", exc)
            return False
        try:
            self.registry.daily_pass(now)
        except Exception:
            log.exception("The daily pass of the automations stopped on an unexpected error")
        return True

    def next_pass(self, now: float) -> str | None:
        """When the next daily pass is due, in UTC; None when the settings cannot be read."""
        try:
            tz, hour, minute = self._settings()
            done_today = self.store.last_pass_day()
        except (StoreError, ValueError, KeyError):  # ValueError covers a damaged tz database
            return None
        local = datetime.fromtimestamp(now, tz)
        day: date = local.date()
        if done_today == day.isoformat():
            day += timedelta(days=1)
        due = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz).timestamp()
        # Past the time and not run yet: the next look at the clock runs it.
        due = max(due, now)
        return datetime.fromtimestamp(due, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
