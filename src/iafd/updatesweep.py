"""Ending winget update rules, checked at the first sign-in of the day.

A rule ends once every device it holds is updated or not applicable, when its
application is gone from Intune, or 30 days after it was created or last extended.
The tool runs nothing on a schedule and keeps no token of its own: a check uses the
delegated token of the administrator who just signed in, at most once a day.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from . import updatepush, updaterule
from .auth import AuthError, Session
from .config import missing_permissions
from .dailycheck import CHECK_INTERVAL, DailyCheck, SweepResult, reason
from .graph import Graph, GraphError
from .store import UpdateStore

__all__ = ["CHECK_INTERVAL", "SweepResult", "UpdateSweeper"]

log = logging.getLogger("iafd.updates")


def _app_exists(graph: Graph, app_id: str) -> bool:
    """False only when Intune answers that the application is not found."""
    try:
        graph.get_app(app_id)
    except GraphError as exc:
        if exc.status == 404:
            return False
        raise
    return True


class UpdateSweeper(DailyCheck):
    subject = "update"

    def __init__(self, store: UpdateStore, make_graph: Callable[[Session], Graph]) -> None:
        super().__init__("updates", "iafd-update-sweep", log)
        self.store = store
        self.make_graph = make_graph

    def run(self, session: Session) -> SweepResult:
        """One check, synchronous: end every rule that is done, gone or expired."""
        can_groups = not missing_permissions("device_groups", session.permissions)
        skipped = False
        ended: list[dict] = []
        now = self.clock()
        graph = self.make_graph(session)
        try:
            for rule in self.store.all():
                if rule.get("device_group") and not can_groups:
                    skipped = True  # its group may only be deleted by someone allowed to
                    continue
                try:
                    verdict = self._verdict(graph, rule, now)
                    if verdict is None:
                        continue
                    why, pending = verdict
                    entry = updatepush.finish_update(
                        graph, self.store, rule, session.login, why, pending
                    )
                except AuthError as exc:  # every remaining rule would fail the same way
                    return self.signed_out(exc, ended)
                except GraphError as exc:
                    if exc.status == 403:
                        log.warning(
                            "update rule %s: Intune refused (%s); the check stops until "
                            "someone allowed to signs in",
                            rule.get("id"),
                            reason(exc),
                        )
                        return SweepResult(False, ended)
                    log.warning("update rule %s not checked: %s", rule.get("id"), reason(exc))
                    continue
                except Exception as exc:  # one rule's error must not keep the others waiting
                    log.warning(
                        "update rule %s not checked: %s",
                        rule.get("id"),
                        reason(exc),
                        exc_info=True,
                    )
                    continue
                if entry is not None:
                    log.info(
                        "update rule %s (%s) ended automatically: %s; "
                        "check started at the sign-in of %s",
                        entry["id"],
                        entry["name"],
                        why,
                        session.login,
                    )
                    ended.append(entry)
        finally:
            graph.close()
        return SweepResult(not skipped, ended)

    def _verdict(self, graph: Graph, rule: dict, now: float) -> tuple[str, int] | None:
        """Why the rule ends (reason, devices still pending), or None to keep it."""
        devices = rule.get("devices") or []
        try:
            statuses: list[dict] | None = graph.device_statuses(rule["app_id"])
        except GraphError as exc:
            if exc.status == 403:
                raise
            statuses = None
            unreadable = exc
        if updaterule.expired(rule, now):
            # Expiry never depends on the report: only the pending count does.
            pending = (
                len(devices) if statuses is None else updaterule.pending_count(statuses, devices)
            )
            return "expired", pending
        if statuses is None:
            if unreadable.status != 404:
                raise unreadable
            if not _app_exists(graph, rule["app_id"]):
                return "app_gone", 0
            # A report that cannot be read never ends a rule: only a missing application does.
            log.warning(
                "update rule %s kept: its application exists but its status report "
                "answers HTTP 404",
                rule["id"],
            )
            return None
        if updaterule.done(statuses, devices):
            return "done", 0
        return None
