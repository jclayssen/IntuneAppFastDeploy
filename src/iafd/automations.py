"""The automations the tool runs, as the **Automations** page lists them.

Each kind is a daily check (``dailycheck.DailyCheck``) with what the page needs to show
it: its texts, the section whose permissions it needs, a link to its own settings and a
note on its state. The registry attaches each check to the automation store, starts the
checks at a sign-in, and describes them for a person (locked when their token lacks the
section). With a notifier, a run that stops on an error raises a ``failed`` alert, and the
timer's daily pass looks at the certificates that are about to end.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from .alerts import Alert
from .auth import Session
from .automationstore import RUNS_LIMIT, AutomationStore
from .config import missing_permissions
from .dailycheck import CHECK_INTERVAL, DailyCheck

log = logging.getLogger("iafd.automations")


@dataclass(frozen=True)
class Kind:
    id: str
    label_key: str
    hint_key: str
    feature: str
    check: DailyCheck
    settings_route: str = ""
    note: Callable[[], str] | None = None  # a translation key on its state, or ""
    # The Intune read that proves a role before it is switched or run (``intunerole``).
    proof: str = "apps"


def _iso(at: float | None) -> str | None:
    if at is None:
        return None
    return datetime.fromtimestamp(at, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class Notifications(Protocol):
    def emit(self, alert: Alert) -> dict: ...
    def check_expiry(self, now: float) -> None: ...


class Registry:
    def __init__(self, store: AutomationStore, notifier: Notifications | None = None) -> None:
        self.store = store
        self.notifier = notifier
        self._kinds: dict[str, Kind] = {}
        # Work of the daily pass that needs no token (the checks of automated applications).
        self.timer_work: list[Callable[[float], None]] = []

    def register(self, kind: Kind) -> None:
        kind.check.attach(kind.id, self.store, lambda entry: self._ran(kind, entry))
        self._kinds[kind.id] = kind

    def _ran(self, kind: Kind, entry: dict) -> None:
        """A run is over: an error is worth an alert (one a day per automation)."""
        if self.notifier is None or entry.get("result") != "error":
            return
        ended = str(entry.get("ended") or "")
        actor = str(entry.get("actor") or "")
        self.notifier.emit(
            Alert(
                "failed",
                ended[:10],
                automation=kind.id,
                label_key=kind.label_key,
                values={
                    "time": ended[:16].replace("T", " ") + " UTC",
                    "who": actor.split(":", 1)[-1],
                },
                route=kind.settings_route or "#/automations",
            )
        )

    def get(self, automation_id: str) -> Kind | None:
        return self._kinds.get(automation_id)

    def kinds(self) -> list[Kind]:
        return list(self._kinds.values())

    def on_sign_in(self, session: Session) -> None:
        """Start every check that is due with the new session; one failing never stops the
        others, and never the sign-in."""
        for kind in self._kinds.values():
            try:
                kind.check.on_sign_in(session)
            except Exception:
                log.exception("The automation %s could not start", kind.id)

    def daily_pass(self, now: float) -> None:
        """The timer's once-a-day work, which needs no token. The checks registered so far
        all need a signed-in administrator: they wait for the next sign-in. What it does is
        announce a certificate of the tool that ends soon, then run ``timer_work``: the checks
        of the automated applications, which read public sources only."""
        if self.notifier is not None:
            self.notifier.check_expiry(now)
        for work in self.timer_work:
            try:
                work(now)
            except Exception:
                log.exception("A part of the daily pass stopped")

    def describe(self, permissions: Iterable[str], now: float) -> list[dict]:
        held = frozenset(permissions)
        latest: dict[str, dict] = {}
        for run in self.store.runs(RUNS_LIMIT):
            latest.setdefault(str(run.get("automation")), run)
        return [self._row(kind, held, now, latest.get(kind.id)) for kind in self._kinds.values()]

    def _row(self, kind: Kind, held: frozenset[str], now: float, run: dict | None) -> dict:
        enabled = kind.check.enabled()
        last_done = kind.check.last_completed()
        record = self.store.record(kind.id)
        if not enabled:
            status = "disabled"
        elif kind.check.is_running():
            status = "running"
        elif last_done is None or now - last_done >= CHECK_INTERVAL:
            status = "waiting"
        else:
            status = "ok"
        missing = missing_permissions(kind.feature, held)
        note = ""
        if kind.note is not None:
            try:
                note = kind.note() or ""
            except Exception:
                log.exception("The note of the automation %s could not be read", kind.id)
        return {
            "id": kind.id,
            "label_key": kind.label_key,
            "hint_key": kind.hint_key,
            "enabled": enabled,
            "status": status,
            "locked": bool(missing),
            "missing": missing,
            "last_done": _iso(last_done),
            "due_at": _iso(None if last_done is None else last_done + CHECK_INTERVAL),
            "last_run": _public_run(run),
            "settings_route": kind.settings_route,
            "note_key": note,
            "updated_by": str(record.get("updated_by") or ""),
            "updated_at": str(record.get("updated_at") or ""),
        }


def _public_run(run: dict | None) -> dict | None:
    """What the page shows of a run; the stored entry is the tool's own, kept as it is."""
    if run is None:
        return None
    keys = ("actor", "trigger", "started", "ended", "result", "count")
    return {key: run.get(key) for key in keys}
