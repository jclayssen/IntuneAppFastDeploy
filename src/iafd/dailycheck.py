"""The once-a-day gate shared by the rule sweeps.

A check uses the delegated token of the administrator who just signed in, at most once a
day, or of the one who clicks **Run now** on the Automations page; an automation switched
to the tool's own identity is also run by the timer with it (``run_app``). Attached to
the automation store (``attach``), a check can be switched off, remembers when it last
completed across restarts, and records each run.

A sign-in starts a check only once the person proved an Intune role (``prove``, given by
the registry). Intune refusing a request during a run (401 or 403) never counts as a
completed check: the day's gate stays open for the next administrator who signs in.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from .actor import Actor
from .apponly import APP_KINDS
from .auth import AuthError, Session
from .automationstore import AutomationStore
from .config import missing_permissions
from .graph import GraphError
from .store import StoreError

CHECK_INTERVAL = 24 * 3600  # seconds between two completed checks


@dataclass(frozen=True)
class SweepResult:
    """``completed`` is False when the check must be tried again at the next sign-in."""

    completed: bool
    ended: list[dict]


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def refused(exc: BaseException) -> bool:
    """Intune refused the request: the person lacks a role, not the request its form."""
    return isinstance(exc, GraphError) and exc.status in (401, 403)


def reason(exc: Exception) -> str:
    """What a log line may say about an error: Graph codes, never a token."""
    if isinstance(exc, GraphError):
        return f"HTTP {exc.status} {exc.code}"
    return type(exc).__name__


class DailyCheck:
    """Starts ``run`` in a thread at the first sign-in of the day, one at a time."""

    subject = "rule"  # the word the logs use: "removal", "update"

    def __init__(self, feature: str, thread_name: str, logger: logging.Logger) -> None:
        self.feature = feature
        self.logger = logger
        self.clock: Callable[[], float] = time.time
        self.start: Callable[[Callable[[], None]], None] = lambda work: threading.Thread(
            target=work, name=thread_name, daemon=True
        ).start()
        self.running = False
        self.last_done: float | None = None
        self.automation_id = ""
        self.automations: AutomationStore | None = None
        self.on_run: Callable[[dict], None] | None = None
        # Whether a person who just signed in holds the Intune role the check needs.
        self.prove: Callable[[Session], bool] | None = None
        self._lock = threading.Lock()

    def attach(
        self,
        automation_id: str,
        store: AutomationStore,
        on_run: Callable[[dict], None] | None = None,
        prove: Callable[[Session], bool] | None = None,
    ) -> None:
        """Keep the switch, the last completed check and the runs in the automation store;
        ``on_run`` is told of each run once it is over (the notifications); ``prove`` says
        whether a person who signs in holds the Intune role the check needs."""
        self.automation_id = automation_id
        self.automations = store
        self.on_run = on_run
        self.prove = prove

    def enabled(self) -> bool:
        if self.automations is None:
            return True
        try:
            return self.automations.is_enabled(self.automation_id)
        except StoreError as exc:
            self.logger.warning("%s check: automations file unreadable (%s)", self.subject, exc)
            return True

    def is_running(self) -> bool:
        with self._lock:
            return self.running

    def last_completed(self) -> float | None:
        """When the check last completed (this process or the store), or None."""
        return self._last_done()

    def _last_done(self) -> float | None:
        """The later of what this process saw and what the store kept."""
        stored = None
        if self.automations is not None:
            try:
                stored = self.automations.last_done(self.automation_id)
            except StoreError as exc:
                self.logger.warning("%s check: automations file unreadable (%s)", self.subject, exc)
        known = [value for value in (self.last_done, stored) if value is not None]
        return max(known) if known else None

    def on_sign_in(self, session: Session) -> bool:
        """Start a check for this new session when one is due; True when it started."""
        if missing_permissions(self.feature, session.permissions) or not self.enabled():
            return False
        # The role is proven in the check's own thread (``_proven_check``): a sign-in never
        # waits for Intune.
        return self._start(session, "sign_in", daily=True) == "started"

    def run_now(self, session: Session) -> str:
        """Start a check now, whatever the time of the last one: ``started``, ``running``
        (one is in progress), ``disabled`` or ``locked`` (the session lacks the feature)."""
        if missing_permissions(self.feature, session.permissions):
            return "locked"
        if not self.enabled():
            return "disabled"
        return self._start(session, "run_now", daily=False)

    def run_app(self, session: Session) -> str:
        """The timer's run with the tool's own identity (``apponly``), at most once a day
        like a sign-in: ``started``, ``not_due``, ``running``, ``disabled``, or ``locked``
        (recorded: its Application permissions lack the section)."""
        if session.kind != "app":
            raise ValueError("run_app takes a session of the tool's own identity")
        if self.automation_id not in APP_KINDS:  # the registry checks it too
            raise ValueError(f"{self.automation_id} never runs as the tool")
        if not self.enabled():
            return "disabled"
        if missing_permissions(self.feature, session.permissions):
            self.record_refused(Actor.of_session(session).label(), "locked")
            return "locked"
        return self._start(session, "timer", daily=True)

    def record_refused(self, actor: str, result: str) -> None:
        """A run of the timer that could not even start (``error``, ``locked``): kept in the
        history and told to ``on_run``, so that the page and the notifications show it."""
        now = self.clock()
        entry = {
            "automation": self.automation_id,
            "actor": actor,
            "trigger": "timer",
            "started": _iso(now),
            "ended": _iso(now),
            "result": result,
            "count": 0,
        }
        try:
            self._record(entry, False, now)
        except Exception:
            self.logger.exception("The %s check could not be recorded", self.subject)
        if self.on_run is not None:
            try:
                self.on_run(entry)
            except Exception:
                self.logger.exception("The %s check could not be notified", self.subject)

    def _start(self, session: Session, trigger: str, daily: bool) -> str:
        with self._lock:
            if self.running:
                return "running"
            last = self._last_done() if daily else None
            if last is not None and self.clock() - last < CHECK_INTERVAL:
                return "not_due"
            self.running = True
        try:
            if trigger == "sign_in":
                self.start(lambda: self._proven_check(session, trigger))
            else:
                self.start(lambda: self._check(session, trigger))
        except Exception:
            with self._lock:
                self.running = False
            raise
        return "started"

    def _holds_role(self, session: Session) -> bool:
        if self.prove is None:
            return True
        try:
            return self.prove(session)
        except Exception:
            self.logger.exception("The Intune role of %s could not be proven", session.login)
            return False

    def _proven_check(self, session: Session, trigger: str) -> None:
        """A check started by a sign-in: first the person's Intune role, in this thread."""
        if self._holds_role(session):
            self._check(session, trigger)
            return
        self.logger.warning(
            "%s check not started: %s holds no Intune role for it; the next sign-in tries again",
            self.subject,
            session.login,
        )
        with self._lock:
            self.running = False

    def _check(self, session: Session, trigger: str = "sign_in") -> None:
        started = self.clock()
        completed = False
        result = "error"
        count = 0
        try:
            try:
                outcome = self.run(session)
            except GraphError as exc:
                if not refused(exc):
                    raise
                # Nothing is kept of it: the next administrator who signs in tries again.
                outcome = self.refused_run(exc, session.login, [])
            completed = outcome.completed
            count = len(outcome.ended)
            result = "done" if completed else "incomplete"
        except Exception:
            self.logger.exception(
                "The check of the %s rules stopped on an unexpected error", self.subject
            )
        finally:
            ended = self.clock()
            entry = self._entry(session, trigger, started, ended, result, count)
            try:
                # Recorded before the check counts as over: whoever sees it idle sees its run.
                self._record(entry, completed, ended)
            except Exception:
                self.logger.exception("The %s check could not be recorded", self.subject)
            finally:
                with self._lock:
                    if completed:
                        self.last_done = ended
                    self.running = False
        # Told once the check is over, even when its record failed: a slow mail server
        # never keeps it "running", and a broken disk never hides a failed run.
        if self.on_run is not None:
            try:
                self.on_run(entry)
            except Exception:
                self.logger.exception("The %s check could not be notified", self.subject)

    def _entry(
        self,
        session: Session,
        trigger: str,
        started: float,
        ended: float,
        result: str,
        count: int,
    ) -> dict:
        """What the history keeps of a run; built whatever happened to the run."""
        try:
            actor = Actor.of_session(session).label()
        except Exception:
            actor = "delegated:"
        return {
            "automation": self.automation_id,
            "actor": actor,
            "trigger": trigger,
            "started": _iso(started),
            "ended": _iso(ended),
            "result": result,
            "count": count,
        }

    def _record(self, entry: dict, completed: bool, ended: float) -> None:
        if self.automations is None:
            return
        try:
            if completed:
                self.automations.mark_done(self.automation_id, ended)
            self.automations.record_run(entry)
        except StoreError as exc:
            self.logger.warning("%s check not recorded: %s", self.subject, exc)

    def run(self, session: Session) -> SweepResult:
        raise NotImplementedError

    def signed_out(self, exc: AuthError, ended: list[dict]) -> SweepResult:
        """The session that started the check expired or signed out: stop, not completed."""
        self.logger.warning(
            "%s check stopped: the session that started it ended (%s); "
            "the next sign-in tries again",
            self.subject,
            exc.code,
        )
        return SweepResult(False, ended)

    def refused_item(self, exc: GraphError, login: str, item: object) -> None:
        """Intune refused one item to the person the check runs for (its scope may leave
        that item out): the item waits for the next sign-in, the run goes on."""
        self.logger.warning(
            "%s %s: Intune refused %s (%s); the next sign-in tries it again",
            self.subject,
            item,
            login,
            reason(exc),
        )

    def refused_run(self, exc: GraphError, login: str, ended: list[dict]) -> SweepResult:
        """Intune refused the person the check runs for: stop, not completed, nothing
        more written; the next sign-in tries again."""
        self.logger.warning(
            "%s check stopped: Intune refused %s (%s); the next sign-in tries again",
            self.subject,
            login,
            reason(exc),
        )
        return SweepResult(False, ended)
