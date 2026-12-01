"""Raising the Windows build thresholds automatically, checked at the first sign-in of the day.

Only in automatic mode, and only with the delegated token of the administrator who just
signed in (the history names them). The check only raises ranges the marked policy already
has; ``windowsbuildflow.apply`` holds those rules. There is no route to it: it starts at
sign-in and nowhere else.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from . import windowsbuildflow
from .auth import AuthError, Session
from .dailycheck import DailyCheck, SweepResult, reason
from .graph import Graph, GraphError
from .store import WindowsBuildStore

log = windowsbuildflow.log


class WindowsBuildCheck(DailyCheck):
    subject = "Windows build"

    def __init__(self, store: WindowsBuildStore, make_graph: Callable[[Session], Graph]) -> None:
        super().__init__("windows_build", "iafd-windows-build-check", log)
        self.store = store
        self.make_graph = make_graph

    def run(self, session: Session) -> SweepResult:
        """One check, synchronous: raise the ranges of the policy when it is behind."""
        if self.store.settings()["mode"] != "automatic":
            return SweepResult(True, [])
        now = datetime.fromtimestamp(self.clock(), UTC)
        graph = self.make_graph(session)
        try:
            entry = windowsbuildflow.apply(
                graph, self.store, session.login, True, now, False, expected=None
            )
        except AuthError as exc:
            return self.signed_out(exc, [])
        except GraphError as exc:
            log.warning("Windows build check not done: %s", reason(exc))
            return SweepResult(False, [])
        finally:
            graph.close()
        if entry is None:
            return SweepResult(True, [])
        log.info("Windows build ranges raised automatically at the sign-in of %s", session.login)
        return SweepResult(True, [entry])
