"""Ending finished one-off removal rules, checked at the first sign-in of the day.

The tool runs nothing on a schedule and keeps no token of its own: a check uses the
delegated token of the administrator who just signed in, at most once a day.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from . import publish, removal, removalsync
from .auth import AuthError, Session
from .config import missing_permissions
from .dailycheck import CHECK_INTERVAL, DailyCheck, SweepResult, reason, refused
from .graph import Graph, GraphError
from .store import RemovalStore

__all__ = ["CHECK_INTERVAL", "Inventory", "RemovalSweeper", "SweepResult"]

log = logging.getLogger("iafd.removals")


@dataclass(frozen=True)
class Inventory:
    """The software list of the devices, and whether it covers every one of them."""

    groups: list[dict]
    owners: dict | None
    complete: bool


class RemovalSweeper(DailyCheck):
    subject = "removal"

    def __init__(
        self,
        removals: RemovalStore,
        make_graph: Callable[[Session], Graph],
        read_inventory: Callable[[Session], Inventory],
    ) -> None:
        super().__init__("device_inventory", "iafd-removal-sweep", log)
        self.removals = removals
        self.make_graph = make_graph
        self.read_inventory = read_inventory

    def run(self, session: Session) -> SweepResult:
        """One check, synchronous: end every one-off rule whose removal is done."""
        try:
            inventory = self.read_inventory(session)
        except GraphError as exc:
            log.warning("Removal rules not checked: inventory unreadable (%s)", reason(exc))
            return SweepResult(False, [])
        except AuthError as exc:
            return self.signed_out(exc, [])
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
                    reason(exc),
                )
                skipped = True
            except AuthError as exc:
                return self.signed_out(exc, ended)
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
                except AuthError as exc:  # every remaining rule would fail the same way
                    return self.signed_out(exc, ended)
                except GraphError as exc:
                    if refused(exc):  # its scope may leave only this rule out: go on
                        self.refused_item(exc, session.login, rule.get("id"))
                        skipped = True  # the rule waits for someone allowed to end it
                    else:
                        log.warning("removal rule %s not checked: %s", rule.get("id"), reason(exc))
                    continue
                except Exception as exc:  # one rule's error must not keep the others waiting
                    log.warning(
                        "removal rule %s not checked: %s",
                        rule.get("id"),
                        reason(exc),
                        exc_info=True,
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
            # An application outside this administrator's scope tags answers 404 as well.
            if not graph.app_gone(rule["app_id"]):
                log.warning(
                    "removal rule %s kept: its application exists, or is outside the scope "
                    "tags of the administrator who signed in, but its status report answers "
                    "HTTP 404",
                    rule["id"],
                )
                return False
            return True  # its application is gone: only the rule is left to clean
        try:
            found = publish.removal_devices(
                graph, inventory.groups, inventory.owners, rule["config"]
            )
        except removal.RemovalError:
            # Its devices are not known: nothing may be judged on them.
            log.warning(
                "removal rule %s kept: its software has more than %d versions whose "
                "devices would be read one by one",
                rule["id"],
                publish.MAX_VERSION_READS,
            )
            return False
        with_software = set(found)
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
        # A refusal of Intune (401, 403) is judged by ``run``: this rule waits, the others go on.
        return publish.finish_removal(graph, self.removals, current, session.login, automatic=True)
