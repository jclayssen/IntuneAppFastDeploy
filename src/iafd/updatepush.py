"""Pushing a winget update: one Intune app and one device group per package and scope.

Each package of a push is handled on its own, one after the other. A package that
already has an active rule gets its devices added to that rule (and its target raised
when the new one is higher and backed by two devices) instead of a second app.
Everything that changes a rule runs under a lock per package and scope, so two pushes
of the same package cannot make two apps, and a rule cannot be ended while it is being
extended.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import appmodel, devicegroups, intunewin, jobs, removal, updaterule, winget
from .auth import AuthError
from .graph import Graph, GraphError
from .store import UpdateStore

log = logging.getLogger("iafd.updates")

Step = Callable[[str], None]
Progress = Callable[[int, int], None]

REASONS = ("manual", "done", "expired", "app_gone")
GROUP_DESCRIPTION = (
    "Devices picked for a winget update. Created by IntuneAppFastDeploy; "
    "deleted when the update rule ends."
)

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


@dataclass(frozen=True)
class PushItem:
    """One package of a push; ``devices`` are managed devices (id, deviceName, azureADDeviceId).

    ``ceiling``: None in the machine scope, whose collector runs as SYSTEM. In the user
    scope, where a report is the user's own and may be inflated, the highest version that
    at least two devices reach, or "" when no second device reports the package; the
    target is never above it. Only a target with a ceiling changes an existing rule.
    """

    package_id: str
    scope: str
    target: str
    name: str
    devices: tuple[dict, ...]
    ceiling: str | None = None


def lock_for(package_id: str, scope: str) -> threading.Lock:
    """The lock of one package and scope; package ids compare case-insensitively."""
    key = f"{scope}|{package_id.casefold()}"
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _stamp() -> str:
    return datetime.now(UTC).strftime(removal.STAMP)


# --------------------------------------------------------------------------- push


def push_package(
    graph: Graph,
    store: UpdateStore,
    item: PushItem,
    user: str,
    work_dir: Path,
    ids: devicegroups.ObjectIds,
    step: Step,
    progress: Progress,
) -> dict:
    """Create the rule of a package, or extend its active rule.

    Returns ``{"rule_id", "extended", "added", "missing"}``: ``missing`` names the
    devices that have no Entra object and could not be put in the group.
    """
    config = updaterule.clean_config(
        {"package_id": item.package_id, "scope": item.scope, "target": item.target}
    )
    with lock_for(config["package_id"], config["scope"]):
        rule = store.active_for(config["package_id"], config["scope"])
        if rule is not None:
            if not graph.app_gone(rule["app_id"]):
                return _extend(graph, store, rule, item, ids, step)
            # Deleted in the portal: the rule is over, a new one takes its place.
            _finish(graph, store, rule, user, "app_gone", 0)
        return _create(graph, store, config, item, user, work_dir, ids, step, progress)


def _package(config: dict, work_dir: Path) -> intunewin.Package:
    work_dir.mkdir(parents=True, exist_ok=True)
    script = work_dir / updaterule.script_file_name(config)
    # Windows PowerShell 5.1 reads a script without a byte order mark as ANSI.
    script.write_text(updaterule.render_script(config, "Install"), encoding="utf-8-sig")
    return intunewin.build_package(script, work_dir / "pkg")


def _create(
    graph: Graph,
    store: UpdateStore,
    config: dict,
    item: PushItem,
    user: str,
    work_dir: Path,
    ids: devicegroups.ObjectIds,
    step: Step,
    progress: Progress,
) -> dict:
    # Nothing is made for devices none of which can go in a group.
    object_ids = [ids.of(device.get("azureADDeviceId")) for device in item.devices]
    if not any(object_ids):
        raise updaterule.UpdateError("error.updates_no_device")
    step("step.package")
    package = _package(config, work_dir)
    step("step.create")
    app_id = graph.create_app(updaterule.app_body(config, item.name))["id"]
    group = None
    try:
        step("step.upload")
        version = graph.upload_content(app_id, package, progress)
        step("step.commit")
        graph.patch_app(app_id, {"@odata.type": removal.WIN32, "committedContentVersion": version})
        rule = store.save(
            {
                "id": app_id,
                "app_id": app_id,
                "package_id": config["package_id"],
                "scope": config["scope"],
                "name": item.name,
                "target": config["target"],
                "config": config,
                "devices": [],
                "device_group": None,
                "created_at": _stamp(),
                "created_by": user,
            }
        )
        step("step.assign")
        group = devicegroups.ensure_group(
            graph,
            None,
            updaterule.group_name(config),
            GROUP_DESCRIPTION,
            updaterule.nickname(config, app_id),
        )
        group, missing = devicegroups.add_devices(
            graph, group, list(item.devices), ids, batch_size=devicegroups.MEMBER_BATCH
        )
        rule = store.save({**rule, "devices": list(group["devices"]), "device_group": group})
        graph.assign(app_id, updaterule.assignments(group))
    except Exception:
        _discard(graph, store, app_id, group)
        raise
    return {
        "rule_id": app_id,
        "extended": False,
        "added": len(group["devices"]),
        "missing": missing,
    }


def _discard(graph: Graph, store: UpdateStore, app_id: str, group: dict | None) -> None:
    """Remove a half-made rule so a failed push leaves nothing behind.

    An application that cannot be deleted keeps its rule: dropped here, it would stay in
    Intune (perhaps assigned) with nothing to end it. See ``_keep``.
    """
    app_gone = True
    try:
        graph.delete_app(app_id)
    except Exception as exc:  # noqa: BLE001 - the original error matters more
        app_gone = isinstance(exc, GraphError) and exc.status == 404
        if not app_gone:
            log.warning("update app %s of a failed push was not deleted: its rule is kept", app_id)
    try:
        devicegroups.delete_group(graph, group, app_id)
    except Exception:  # noqa: BLE001 - the original error matters more
        log.warning("group of the failed update push %s was not deleted", app_id)
    try:
        if app_gone:
            store.delete(app_id)
        else:
            _keep(store, app_id)
    except Exception:  # noqa: BLE001 - the original error matters more
        log.warning("update rule %s of a failed push was not changed in the store", app_id)


def _keep(store: UpdateStore, app_id: str) -> None:
    """Keep the rule as a push that stopped half-way leaves it: its application, without a
    group or a device. It is listed in Updates; a later push of the package completes it (a
    group, its devices, the assignment), and ending it deletes the application. A rule not
    saved yet (the push failed before) has an application that targets nobody: only logged.
    """
    rule = store.get(app_id)
    if rule is not None:
        store.replace(rule, {**rule, "devices": [], "device_group": None})


def _extend(
    graph: Graph,
    store: UpdateStore,
    rule: dict,
    item: PushItem,
    ids: devicegroups.ObjectIds,
    step: Step,
) -> dict:
    """Add the devices not in the rule yet; raise the target when the new one is higher.

    In the user scope (see PushItem) only with a ceiling, which also brings down a rule
    whose target is above it: one started from a version only its own device reported.

    The devices are saved as soon as they are in the group, so a refused PATCH of the
    target afterwards leaves them recorded.
    """
    step("step.assign")
    known = {device["id"] for device in rule["devices"]}
    new = [device for device in item.devices if device["id"] not in known]
    # A rule always has its group, unless the push that made it stopped half-way.
    new_group = rule.get("device_group") is None
    before = devicegroups.ensure_group(
        graph,
        rule.get("device_group"),
        updaterule.group_name(rule["config"]),
        GROUP_DESCRIPTION,
        updaterule.nickname(rule["config"], rule["app_id"]),
    )
    group, missing = devicegroups.add_devices(
        graph, before, new, ids, batch_size=devicegroups.MEMBER_BATCH
    )
    added = len(group["devices"]) - len(before["devices"])
    if added:
        rule = _replace(
            store,
            rule,
            {
                **rule,
                "devices": list(group["devices"]),
                "device_group": group,
                "extended_at": _stamp(),
            },
        )
    if new_group:
        # The group was only just made: the application must target it.
        if rule.get("device_group") is None:
            rule = _replace(store, rule, {**rule, "device_group": group})
        # Groups left out in the portal stay left out: the call replaces every assignment.
        kept = appmodel.exclusions(graph.assignments(rule["app_id"]))
        graph.assign(
            rule["app_id"], appmodel.keeping_exclusions(updaterule.assignments(group), kept)
        )
    target = _new_target(rule["target"], item)
    if target != rule["target"]:
        config = updaterule.clean_config({**rule["config"], "target": target})
        name = item.name or rule.get("name", "")
        graph.patch_app(
            rule["app_id"],
            {
                "@odata.type": removal.WIN32,
                "displayVersion": config["target"],
                **updaterule.content_patch(config, name),
            },
        )
        rule = _replace(
            store,
            rule,
            {**rule, "target": config["target"], "config": config, "extended_at": _stamp()},
        )
    return {"rule_id": rule["id"], "extended": True, "added": added, "missing": missing}


def _new_target(current: str, item: PushItem) -> str:
    """The target of an extended rule (see _extend)."""
    if item.ceiling == "":
        return current  # no second device backs the version: the rule keeps its own
    if item.ceiling and winget.compare_versions(current, item.ceiling) > 0:
        current = item.ceiling
    if winget.compare_versions(item.target, current) > 0:
        return item.target
    return current


def _replace(store: UpdateStore, expected: dict, rule: dict) -> dict:
    if not store.replace(expected, rule):
        raise updaterule.UpdateError("error.updates_rule_changed")
    return rule


def push_all(
    graph: Graph,
    store: UpdateStore,
    items: list[PushItem],
    user: str,
    work_dir: Path,
    on_result: Callable[[list[dict]], None],
    step: Step,
    progress: Progress,
) -> list[dict]:
    """Push each package in turn; one result per package.

    A failure goes on with the next package. An expired session cannot do anything
    more: the packages after it are ``not_attempted``. ``on_result`` receives the
    results so far after each package.
    """
    ids = devicegroups.ObjectIds(graph)
    results: list[dict] = []
    for index, item in enumerate(items):
        base = {"id": item.package_id, "scope": item.scope}
        try:
            outcome = push_package(
                graph, store, item, user, work_dir / f"package-{index + 1}", ids, step, progress
            )
        except AuthError as exc:
            results.append({**base, "state": "failed", "error": jobs.describe_error(exc)})
            results.extend(
                {"id": rest.package_id, "scope": rest.scope, "state": "not_attempted"}
                for rest in items[index + 1 :]
            )
            on_result([dict(result) for result in results])
            break
        except Exception as exc:  # noqa: BLE001 - reported per package
            error = jobs.describe_error(exc)
            if error["code"] == "error.unexpected":
                log.exception("update push of a package failed")
            results.append({**base, "state": "failed", "error": error})
        else:
            results.append(
                {
                    **base,
                    "state": "done",
                    "rule_id": outcome["rule_id"],
                    "missing": outcome["missing"],
                }
            )
        on_result([dict(result) for result in results])
    return results


# --------------------------------------------------------------------------- finish


def finish_update(
    graph: Graph, store: UpdateStore, rule: dict, ended_by: str, reason: str, pending: int = 0
) -> dict | None:
    """End a rule: its app and group go, and it moves to the history.

    A failure on the application stops everything and leaves the rule as it was (a
    refused deletion puts the Required assignment back). Once the application is gone,
    a group that cannot be deleted is noted in the history entry instead. Returns that
    entry, or None when the rule was already gone from the store.

    ``rule`` is the copy the caller judged: a rule stored differently by now (a push
    extended it meanwhile) is kept, and None is returned; the caller judges it again
    next time. Callers must not hold ``lock_for`` of the rule: it is not reentrant.
    """
    if reason not in REASONS:
        raise ValueError(f"unknown reason {reason!r}")
    with lock_for(str(rule.get("package_id", "")), str(rule.get("scope", ""))):
        current = store.get(rule["id"])
        if current is None:
            return None
        if current != rule:
            log.info("update rule %s changed since it was judged: it is kept", rule["id"])
            return None
        return _finish(graph, store, current, ended_by, reason, pending)


def _finish(
    graph: Graph, store: UpdateStore, rule: dict, ended_by: str, reason: str, pending: int
) -> dict | None:
    _delete_app(graph, rule)
    group_left = devicegroups.delete_group(graph, rule.get("device_group"), rule["id"])
    entry = {
        "id": rule["id"],
        "package_id": rule.get("package_id", ""),
        "scope": rule.get("scope", ""),
        "name": rule.get("name", ""),
        "target": rule.get("target", ""),
        "devices": len(rule.get("devices") or []),
        "created_at": rule.get("created_at", ""),
        "created_by": rule.get("created_by", ""),
        "ended_at": _stamp(),
        "ended_by": ended_by,
        "reason": reason,
        "pending": pending,
        "group_left": group_left,
    }
    return entry if store.end(rule["id"], entry) else None


def _delete_app(graph: Graph, rule: dict) -> None:
    """Unassign and delete a rule's application; an application already gone is fine."""
    try:
        kept = appmodel.exclusions(graph.assignments(rule["app_id"]))
        graph.assign(rule["app_id"], [])
    except GraphError as exc:
        # Out of this administrator's scope tags, it answers 404 as well: it stays.
        if exc.status != 404 or not graph.app_gone(rule["app_id"]):
            raise
        return
    try:
        graph.delete_app(rule["app_id"])
    except Exception as exc:
        if isinstance(exc, GraphError) and exc.status == 404:
            return
        # The rule stays: its application must target its group again.
        _put_assignment_back(graph, rule, kept)
        raise


def _put_assignment_back(graph: Graph, rule: dict, kept: list[dict]) -> None:
    """Assign a rule's application to its group again, with the exclusions ``kept`` it had."""
    group = rule.get("device_group")
    wanted = updaterule.assignments(group) if group else []
    try:
        graph.assign(rule["app_id"], appmodel.keeping_exclusions(wanted, kept))
    except Exception as exc:  # noqa: BLE001 - the refused deletion is the error to report
        log.warning(
            "update rule %s: its application was not deleted and its assignment could not "
            "be put back (%s): it targets no device until the rule is ended",
            rule["id"],
            f"HTTP {exc.status} {exc.code}" if isinstance(exc, GraphError) else type(exc).__name__,
        )
