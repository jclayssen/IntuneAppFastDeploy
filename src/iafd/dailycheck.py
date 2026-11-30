"""The once-a-day gate shared by the rule sweeps.

The tool runs nothing on a schedule and keeps no token of its own: a check uses the
delegated token of the administrator who just signed in, at most once a day.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from .auth import AuthError, Session
from .config import missing_permissions
from .graph import GraphError

CHECK_INTERVAL = 24 * 3600  # seconds between two completed checks


@dataclass(frozen=True)
class SweepResult:
    """``completed`` is False when the check must be tried again at the next sign-in."""

    completed: bool
    ended: list[dict]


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
        self._lock = threading.Lock()

    def on_sign_in(self, session: Session) -> bool:
        """Start a check for this new session when one is due; True when it started."""
        if missing_permissions(self.feature, session.permissions):
            return False
        with self._lock:
            if self.running:
                return False
            if self.last_done is not None and self.clock() - self.last_done < CHECK_INTERVAL:
                return False
            self.running = True
        try:
            self.start(lambda: self._check(session))
        except Exception:
            with self._lock:
                self.running = False
            raise
        return True

    def _check(self, session: Session) -> None:
        completed = False
        try:
            completed = self.run(session).completed
        except Exception:
            self.logger.exception(
                "The check of the %s rules stopped on an unexpected error", self.subject
            )
        finally:
            with self._lock:
                if completed:
                    self.last_done = self.clock()
                self.running = False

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
