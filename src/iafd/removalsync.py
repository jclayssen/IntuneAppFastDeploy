"""Reading back from Intune the removal rules this instance does not know.

The rules are kept in ``config/removals.json``. An instance started with an empty
folder (a new container, another server) would show none of them while their
applications go on removing software. Intune holds everything a rule needs but the
account that created it:

- the application: publisher IntuneAppFastDeploy, name "Removal - ...";
- its settings, embedded in its detection script;
- how long it lasts, at the start of its description (unknown for applications
  published before the tool wrote it there);
- its targets, from its Uninstall assignments;
- the group of the devices picked one by one, recognised by its mail nickname, name,
  description and kind of group (see is_device_group in removal.py), never one of two alike.

A rule read back counts as changed at that moment: the tool cannot tell when its
targets last changed, so a one-off rule waits a full day before it may end by itself.
Since another instance may change a rule afterwards, a rule is read again from Intune
just before it ends by itself (``still_as_stored``).
"""

from __future__ import annotations

import calendar
import logging
import re
import time
from dataclasses import dataclass

from . import appmodel, inventory, protected, publish, removal
from .graph import Graph, GraphError, app_not_found
from .store import RemovalStore

log = logging.getLogger("iafd.removals")

# An application younger than this may be in the middle of its publication: the
# instance publishing it stores the rule once it is assigned, or deletes it on failure.
SETTLING_SECONDS = 10 * 60
_GUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


@dataclass(frozen=True)
class Recovery:
    """Rules stored by this pass, and removal applications whose script is not the tool's."""

    adopted: list[dict]
    unreadable: list[str]


# What Intune runs for a removal application, as the tool sets it. The script file is
# named after the first name of the rule (removal.script_file_name); a rule whose names
# changed may keep the name it was given first, so any such name is accepted, the same in
# both fields.
_INSTALL = "cmd.exe /c exit 0"
_UNINSTALL = re.compile(
    r"powershell\.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass "
    r'-File "(Remove-[a-z0-9-]{1,40}\.ps1)" -Mode Uninstall'
)


def _runs_the_tools_script(app: dict) -> bool:
    """Whether Intune runs, for this application, the commands the tool sets."""
    uninstall = _UNINSTALL.fullmatch(str(app.get("uninstallCommandLine") or ""))
    return (
        app.get("installCommandLine") == _INSTALL
        and uninstall is not None
        and app.get("setupFilePath") == uninstall.group(1)
    )


class _NotTheToolsScript(Exception):
    """The application looks like a removal rule, but its script holds no readable settings."""


class _Devices:
    """Managed devices by Entra device id, read once per pass and only if needed.

    A device enrolled again keeps its Entra id and can have two Intune records: both are
    kept, since the inventory may report the software under either of them.
    """

    def __init__(self, graph: Graph) -> None:
        self._graph = graph
        self._found: dict[str, list[dict]] | None = None

    def by_entra_id(self, entra_id: object) -> list[dict]:
        if self._found is None:
            found: dict[str, list[dict]] = {}
            for device in self._graph.managed_devices():
                key = str(device.get("azureADDeviceId") or "").casefold()
                if key and device.get("id"):
                    found.setdefault(key, []).append(device)
            self._found = found
        return self._found.get(str(entra_id or "").casefold(), [])


def _now() -> str:
    return time.strftime(removal.STAMP, time.gmtime())


def recover(graph: Graph, store: RemovalStore, can_groups: bool) -> Recovery:
    """Store the rules whose applications exist in Intune but not in this folder.

    ``can_groups``: the session may read groups and their devices. Without it, a rule
    aimed at groups is stored ``incomplete`` (it never ends by itself) and is completed
    by a later pass made by someone who may.
    """
    known = store.known_ids()
    devices = _Devices(graph)
    adopted: list[dict] = []
    unreadable: list[str] = []
    for app in graph.list_apps():
        if not removal.is_removal_app(app) or app.get("id") in known:
            continue
        try:
            rule = _read_rule(graph, str(app.get("id") or ""), can_groups, devices)
        except _NotTheToolsScript:
            unreadable.append(app.get("name") or "")
            continue
        if rule is None:
            continue  # being published, gone meanwhile, or no answer: the next pass tries again
        # A rule is made only for software the protected list lets go: one that names
        # protected software was not made by the tool as it is now set, and is not taken up.
        if protected.blocked(rule["config"]["names"], protected.load_extra(store.path.parent)):
            log.warning(
                "removal application %s not read back: it names protected software", rule["id"]
            )
            unreadable.append(app.get("name") or "")
            continue
        if store.adopt(rule):
            log.info("removal rule %s (%s) read back from Intune", rule["id"], rule["label"])
            adopted.append(rule)
    if can_groups:
        _complete(graph, store, devices)
    return Recovery(adopted, unreadable)


def complete(graph: Graph, store: RemovalStore) -> None:
    """Read the groups of the rules stored without them (needs the group permissions)."""
    _complete(graph, store, _Devices(graph))


def _complete(graph: Graph, store: RemovalStore, devices: _Devices) -> None:
    for stored in store.all():
        if not stored.get("incomplete"):
            continue
        try:
            fresh = _read_rule(graph, stored["id"], True, devices)
        except _NotTheToolsScript:
            continue
        if fresh is None or fresh.get("incomplete"):
            continue
        fresh = {
            **fresh,
            "created_at": stored.get("created_at", fresh["created_at"]),
            "created_by": stored.get("created_by", ""),
            "recovered_at": stored.get("recovered_at", fresh["recovered_at"]),
        }
        group = _kept_device_group(stored, fresh)
        if group is not None:
            fresh = {**fresh, "device_group": group}
        if store.replace(stored, fresh):
            log.info("removal rule %s: its groups were read from Intune", stored["id"])


def still_as_stored(graph: Graph, store: RemovalStore, rule: dict, can_groups: bool) -> bool:
    """Read a rule again from Intune just before it ends by itself.

    Another instance may have changed it since this one stored it: other targets, more
    devices picked one by one, other settings. True when what decides the end is the same,
    or when its application is gone (ending it then only cleans up). Otherwise False: the
    stored rule takes what Intune holds and counts as changed now. Raises ``GraphError``
    when Intune does not answer.
    """
    try:
        fresh = _fetch_rule(graph, rule["app_id"], can_groups, _Devices(graph))
    except GraphError as exc:
        # Out of this administrator's scope tags, it answers 404 as well: not gone.
        if app_not_found(exc):
            return True
        raise
    except _NotTheToolsScript:
        return False  # its script was changed outside the tool: never ended on a guess
    if fresh is None:
        return False
    if removal.same_for_ending(rule, fresh):
        return True
    if fresh.get("incomplete"):
        log.info("removal rule %s: its groups could not be read again: kept", rule["id"])
        return False
    updated = {
        **rule,
        "config": fresh["config"],
        "label": fresh["label"],
        "targets": fresh["targets"],
        "changed_at": fresh["changed_at"],
    }
    if fresh["permanent"] is not None:
        updated["permanent"] = fresh["permanent"]
    group = _kept_device_group(rule, fresh)
    if group is not None:
        updated["device_group"] = group
    if store.replace(rule, updated):
        log.info("removal rule %s was changed in Intune since it was stored: kept", rule["id"])
    return False


def _kept_device_group(stored: dict, fresh: dict) -> dict | None:
    """The device group a stored rule keeps once read again from Intune.

    The one read back when it is the stored one (with its members as they are now), or
    when the rule stored none. A stored group the read-back no longer recognises (changed
    in Entra ID, or another group now looks like it) stays on the rule: ending the rule
    reads it again, and leaves it named in the history if it is still not the tool's.
    Dropping it would leave it targeted, never deleted and named nowhere.
    """
    kept = stored.get("device_group")
    found = fresh.get("device_group")
    if not kept:
        return found
    if found and str(found.get("id") or "").casefold() == str(kept.get("id") or "").casefold():
        return found
    log.warning(
        "removal rule %s: its device group %s is no longer recognised in Intune (changed "
        "in Entra ID, or another group looks like it): kept on the rule, and read again "
        "before it is deleted",
        stored["id"],
        kept.get("id"),
    )
    return kept


def _read_rule(graph: Graph, app_id: str, can_groups: bool, devices: _Devices) -> dict | None:
    """``_fetch_rule``, with None when Intune does not answer or the application is gone."""
    try:
        return _fetch_rule(graph, app_id, can_groups, devices)
    except GraphError as exc:
        if exc.status != 404:
            log.warning(
                "removal application %s not read back (HTTP %s %s)", app_id, exc.status, exc.code
            )
        return None


def _settling(app: dict) -> bool:
    """Not committed yet, or created moments ago: its publication may still be running."""
    if not app.get("committedContentVersion"):
        return True
    created = removal.stamp_of(app.get("createdDateTime"))
    if created is None:
        return False
    return time.time() - calendar.timegm(time.strptime(created, removal.STAMP)) < SETTLING_SECONDS


def _fetch_rule(graph: Graph, app_id: str, can_groups: bool, devices: _Devices) -> dict | None:
    """The rule an application stands for; None while it may still be being published.

    Raises ``GraphError`` (404 when it is gone) and ``_NotTheToolsScript`` when its
    detection script holds no readable settings.
    """
    try:
        app_id = inventory.safe_id(app_id)
    except ValueError:
        return None
    app = graph.get_app(app_id)
    if _settling(app):
        return None
    config = removal.config_from_rules(appmodel.app_rules(app))
    if config is None:
        log.warning("removal application %s not read back: its script is not the tool's", app_id)
        raise _NotTheToolsScript(app_id)
    # What Intune runs must be what the tool sets for these settings: the script alone
    # can be copied into an application that runs something else.
    if not _runs_the_tools_script(app):
        log.warning("removal application %s not read back: its commands are not the tool's", app_id)
        raise _NotTheToolsScript(app_id)
    assignments = graph.assignments(app_id)
    targets, device_group, incomplete = _targets(graph, app_id, assignments, can_groups, devices)
    now = _now()
    rule = {
        "id": app_id,
        "app_id": app_id,
        "label": config["names"][0],
        "config": config,
        "targets": targets,
        "permanent": removal.duration_of(app.get("description")),
        "created_at": removal.stamp_of(app.get("createdDateTime")) or now,
        "created_by": "",
        "changed_at": now,
        "recovered_at": now,
    }
    if device_group is not None:
        rule["device_group"] = device_group
    if incomplete:
        rule["incomplete"] = True
    return rule


def _targets(
    graph: Graph, app_id: str, assignments: list[dict], can_groups: bool, devices: _Devices
) -> tuple[list[dict], dict | None, bool]:
    """Targets of the Uninstall assignments, the tool's device group, and whether a
    group could not be read."""
    targets: list[dict] = []
    lookalikes: list[dict] = []  # targets that are groups the tool made for this rule
    incomplete = False
    for assignment in assignments:
        if assignment.get("intent") != "uninstall":
            continue
        item = appmodel.describe_assignment(assignment)
        if item["type"] in ("allDevices", "allUsers"):
            targets.append({"type": item["type"]})
            continue
        group_id = str(item.get("id") or "").lower()
        if item["type"] != "group" or not _GUID.fullmatch(group_id):
            continue
        target = {"type": "group", "id": group_id, "name": ""}
        targets.append(target)
        if not can_groups:
            incomplete = True
            continue
        try:
            details = graph.group_details(group_id)
        except GraphError as exc:
            # A deleted group targets nobody; any other answer leaves the group unknown.
            incomplete = incomplete or exc.status != 404
            continue
        target["name"] = str(details.get("displayName") or "")[:200]
        if removal.is_device_group(details, app_id):
            lookalikes.append(target)
    device_group: dict | None = None
    if len(lookalikes) > 1:
        # The tool makes one per rule: which one it made cannot be told, so none is taken
        # up (and none is deleted when the rule ends).
        log.warning(
            "removal application %s: several groups look like its device group: none taken",
            app_id,
        )
    elif lookalikes:
        try:
            device_group = _device_group(graph, lookalikes[0]["id"], lookalikes[0]["name"], devices)
        except GraphError:
            incomplete = True
    return publish.removal_targets(targets), device_group, incomplete


def _device_group(graph: Graph, group_id: str, name: str, devices: _Devices) -> dict:
    """The group as a rule stores it: its members as Intune managed devices.

    A member Intune does not manage (as a Windows device) cannot have software in the
    inventory, so leaving it out changes nothing to when the rule may end.
    """
    picked: list[dict] = []
    seen: set[str] = set()
    for member in graph.group_devices(group_id):
        for managed in devices.by_entra_id(member.get("deviceId")):
            if managed["id"] not in seen:
                seen.add(managed["id"])
                picked.append(
                    {"id": managed["id"], "name": managed.get("deviceName") or managed["id"]}
                )
    return {"id": group_id, "name": name, "devices": picked}
