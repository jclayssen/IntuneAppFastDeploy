"""Entra security groups that hold the devices a rule aims at.

Intune only targets groups, so removal and update rules each keep one group and put
the devices they aim at in it. These helpers know nothing of either rule store: they
take and return plain group dicts ``{"id", "name", "devices": [{"id", "name"}]}``.
"""

from __future__ import annotations

import logging

from .graph import Graph, GraphError

log = logging.getLogger(__name__)

# Graph accepts at most 20 members in one ``members@odata.bind`` request.
MEMBER_BATCH = 20


class ObjectIds:
    """Entra object ids of devices, looked up once per job."""

    def __init__(self, graph: Graph) -> None:
        self._graph = graph
        self._found: dict[str, str | None] = {}

    def of(self, azure_ad_device_id: str | None) -> str | None:
        if not azure_ad_device_id:
            return None
        if azure_ad_device_id not in self._found:
            self._found[azure_ad_device_id] = self._graph.entra_device_object_id(azure_ad_device_id)
        return self._found[azure_ad_device_id]


def ensure_group(
    graph: Graph, group: dict | None, name: str, description: str, nickname: str
) -> dict:
    """The rule's group, created when it has none yet."""
    if group is not None:
        return group
    return {
        "id": graph.create_security_group(name, description, nickname),
        "name": name,
        "devices": [],
    }


def add_devices(
    graph: Graph, group: dict, devices: list[dict], ids: ObjectIds, batch_size: int = 1
) -> tuple[dict, list[str]]:
    """Put managed devices in the group.

    ``devices`` are managed devices as Intune returns them (``id``, ``deviceName``,
    ``azureADDeviceId``); those already in the group are skipped. Members go in
    ``batch_size`` at a time (1: one request each, up to 20: one request per batch).
    Returns a new group dict (the input is not changed) and the names of devices that
    have no Entra object, which cannot be put in a group.
    """
    known = {device["id"] for device in group["devices"]}
    missing: list[str] = []
    added: list[tuple[dict, str]] = []  # (device entry, object id)
    for device in devices:
        if device["id"] in known:
            continue
        known.add(device["id"])
        name = device.get("deviceName") or device["id"]
        object_id = ids.of(device.get("azureADDeviceId"))
        if object_id is None:
            missing.append(name)
            continue
        added.append(({"id": device["id"], "name": name}, object_id))
    size = max(1, min(batch_size, MEMBER_BATCH))
    members = list(group["devices"])
    for start in range(0, len(added), size):
        chunk = added[start : start + size]
        if size == 1:
            graph.add_group_member(group["id"], chunk[0][1])
        else:
            graph.add_group_members(group["id"], [object_id for _, object_id in chunk])
        members.extend(entry for entry, _ in chunk)
    return {**group, "devices": members}, missing


def delete_group(graph: Graph, group: dict | None, rule_id: str) -> str:
    """Delete a rule's group. ``""`` when it is gone (or there was none), else its name.

    A group that cannot be deleted does not stop the rule from ending: the caller notes
    its name instead.
    """
    if not group:
        return ""
    try:
        graph.delete_group(group["id"])
    except GraphError as exc:
        if exc.status == 404:
            return ""
        log.warning(
            "Group %s of the ended rule %s was not deleted (HTTP %s)",
            group["id"],
            rule_id,
            exc.status,
        )
        return group.get("name") or group["id"]
    return ""
