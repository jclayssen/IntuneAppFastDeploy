"""Ending finished one-off removal rules, checked at the first sign-in of the day.

The tool runs nothing on a schedule and keeps no token of its own: a check uses the
delegated token of the administrator who just signed in, at most once a day.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from . import publish, removal, removalsync
from .auth import AuthError, Session
from .config import missing_permissions
from .graph import Graph, GraphError
from .store import RemovalStore

log = logging.getLogger("iafd.removals")

CHECK_INTERVAL = 24 * 3600  # seconds between two completed checks


@dataclass(frozen=True)
class Inventory:
    """The software list of the devices, and whether it covers every one of them."""

    groups: list[dict]
    owners: dict | None
    complete: bool


@dataclass(frozen=True)
class SweepResult:
    """``completed`` is False when the check must be tried again at the next sign-in."""

    completed: bool
    ended: list[dict]


class _Refused(Exception):
    """Intune refused to delete a rule's application: someone with more rights must act."""


def _in_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="iafd-removal-sweep", daemon=True).start()


def _app_exists(graph: Graph, app_id: str) -> bool:
    """False only when Intune answers that the application is not found."""
    try:
        graph.get_app(app_id)
    except GraphError as exc:
        if exc.status == 404:
            return False
        raise
    return True


def _reason(exc: Exception) -> str:
    """What a log line may say about an error: Graph codes, never a token."""
    if isinstance(exc, GraphError):
        return f"HTTP {exc.status} {exc.code}"
    return type(exc).__name__


def _signed_out(exc: AuthError, ended: list[dict]) -> SweepResult:
    """The session that started the check expired or signed out: stop, not completed."""
    log.warning(
        "removal check stopped: the session that started it ended (%s); "
        "the next sign-in tries again",
        exc.code,
    )
    return SweepResult(False, ended)


class RemovalSweeper:
    def __init__(
        self,
        removals: RemovalStore,
        make_graph: Callable[[Session], Graph],
        read_inventory: Callable[[Session], Inventory],
    ) -> None:
        self.removals = removals
        self.make_graph = make_graph
        self.read_inventory = read_inventory
        self.clock: Callable[[], float] = time.time
        self.start: Callable[[Callable[[], None]], None] = _in_thread
        self.running = False
        self.last_done: float | None = None
        self._lock = threading.Lock()

    def on_sign_in(self, session: Session) -> bool:
        """Start a check for this new session when one is due; True when it started."""
        if missing_permissions("device_inventory", session.permissions):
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
            log.exception("The check of the removal rules stopped on an unexpected error")
        finally:
            with self._lock:
                if completed:
                    self.last_done = self.clock()
                self.running = False

    def run(self, session: Session) -> SweepResult:
        """One check, synchronous: end every one-off rule whose removal is done."""
        try:
            inventory = self.read_inventory(session)
        except GraphError as exc:
            log.warning("Removal rules not checked: inventory unreadable (%s)", _reason(exc))
            return SweepResult(False, [])
        except AuthError as exc:
            return _signed_out(exc, [])
        if not inventory.complete or not inventory.groups:
            log.warning(
                "removal check not completed: the inventory is %s; the next sign-in tries again",
                "empty" if inventory.complete else "incomplete (device scan limit reached)",
            )
            return SweepResult(False, [])
        can_groups = not missing_permissions("device_groups", session.permissions)
        skipped = False
        ended: list[dict] = []
        now = self.clock()
        graph = self.make_graph(session)
        try:
            # Rules made by another instance are judged too, once read back (a day later:
            # a rule read back counts as changed now).
            try:
                removalsync.recover(graph, self.removals, can_groups)
            except GraphError as exc:
                log.warning(
                    "removal rules not read back from Intune (%s); the next sign-in tries again",
                    _reason(exc),
                )
                skipped = True
            except AuthError as exc:
                return _signed_out(exc, ended)
            for rule in self.removals.all():
                if not removal.auto_end_eligible(rule, now):
                    continue
                try:
                    if not self._finished(graph, rule, inventory):
                        continue
                    if rule.get("device_group") and not can_groups:
                        skipped = True  # its group may only be deleted by someone allowed to
                        continue
                    # Another instance may have changed it since it was stored here.
                    if not removalsync.still_as_stored(graph, self.removals, rule, can_groups):
                        continue
                    entry = self._end(graph, session, rule)
                except _Refused:
                    return SweepResult(False, ended)
                except AuthError as exc:  # every remaining rule would fail the same way
                    return _signed_out(exc, ended)
                except Exception as exc:  # one rule's error must not keep the others waiting
                    log.warning(
                        "removal rule %s not checked: %s",
                        rule.get("id"),
                        _reason(exc),
                        exc_info=not isinstance(exc, GraphError),
                    )
                    continue
                if entry is not None:
                    log.info(
                        "removal rule %s (%s) ended automatically: gone from its devices; "
                        "check started at the sign-in of %s",
                        entry["id"],
                        entry["label"],
                        session.login,
                    )
                    ended.append(entry)
        finally:
            graph.close()
        return SweepResult(not skipped, ended)

    def _finished(self, graph: Graph, rule: dict, inventory: Inventory) -> bool:
        """Every device Intune lists for the rule is done, and no device it targets still
        has the software: listed ones, picked ones, and any under All devices or All users.
        """
        try:
            statuses = graph.device_statuses(rule["app_id"])
        except GraphError as exc:
            if exc.status != 404:
                raise
            # A report that cannot be read never ends a rule: only a missing application does.
            if _app_exists(graph, rule["app_id"]):
                log.warning(
                    "removal rule %s kept: its application exists but its status report "
                    "answers HTTP 404",
                    rule["id"],
                )
                return False
            return True  # its application is gone: only the rule is left to clean
        with_software = set(
            publish.removal_devices(graph, inventory.groups, inventory.owners, rule["config"])
        )
        # Intune only lists the devices it has heard from: wait for the ones the tool knows.
        if removal.known_target_has_software(rule, with_software):
            return False
        return removal.finished_on_devices(statuses, with_software)

    def _end(self, graph: Graph, session: Session, rule: dict) -> dict | None:
        """End a rule; None when an administrator ended or changed it meanwhile."""
        current = self.removals.get(rule["id"])
        if current is None:
            return None
        if current != rule:
            # What was judged is no longer what is stored: the next check judges it again.
            log.info("removal rule %s changed during the check: kept", rule["id"])
            return None
        try:
            return publish.finish_removal(
                graph, self.removals, current, session.login, automatic=True
            )
        except GraphError as exc:
            if exc.status != 403:
                raise
            log.warning(
                "removal rule %s: Intune refused to delete its application (%s); "
                "the check stops until someone allowed to signs in",
                rule["id"],
                _reason(exc),
            )
            raise _Refused from exc
