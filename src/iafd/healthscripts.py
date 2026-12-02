"""Intune scripts that run on a schedule: detection only, or detection plus remediation.

Graph calls them ``deviceHealthScripts``. The functions here read what Graph returns
(scripts, per-device results, assignments) and build what is sent back to it; all are pure
but ``full_script``, which reads from Graph a script the list gave without its content.
"""

from __future__ import annotations

import base64
import binascii
import re
from typing import TYPE_CHECKING

from . import inventory, scriptoutput
from .appmodel import FormError
from .removal import encode_script

if TYPE_CHECKING:
    from .graph import Graph

MAX_NAME = 200
MAX_DESCRIPTION = 1500
MAX_SCRIPT_BYTES = 200 * 1024
MAX_TARGETS = 50
GUID = re.compile(r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
DATE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")

ASSIGNMENT = "#microsoft.graph.deviceHealthScriptAssignment"
TARGETS = {
    "group": "#microsoft.graph.groupAssignmentTarget",
    "exclusion": "#microsoft.graph.exclusionGroupAssignmentTarget",
    "allDevices": "#microsoft.graph.allDevicesAssignmentTarget",
    "allUsers": "#microsoft.graph.allLicensedUsersAssignmentTarget",
}
SCHEDULES = {
    "once": "#microsoft.graph.deviceHealthScriptRunOnceSchedule",
    "hourly": "#microsoft.graph.deviceHealthScriptHourlySchedule",
    "daily": "#microsoft.graph.deviceHealthScriptDailySchedule",
}


# --------------------------------------------------------------------------- reading


def full_script(graph: Graph, script: dict) -> tuple[str, dict] | None:
    """A listed script with its (valid) id and its content, or None when its id is invalid.

    The list may leave the script content out, or give it as null or empty: the script is
    then read on its own, otherwise every collector would be missed (and set up again).
    Raises GraphError when that read fails.
    """
    try:
        script_id = inventory.safe_id(script.get("id", ""))
    except ValueError:
        return None
    if not script.get("detectionScriptContent"):
        script = graph.health_script(script_id)
    return script_id, script


def decode(content: str | None) -> str:
    """Script text from the base64 Graph sends, byte order mark removed."""
    if not content:
        return ""
    try:
        data = base64.b64decode(content, validate=False)
    except (binascii.Error, ValueError):
        return ""
    return data.decode("utf-8-sig", errors="replace")


def kind(script: dict) -> str:
    """``remediation`` when the script has something to run after the detection."""
    remediation = decode(script.get("remediationScriptContent")).strip()
    return "remediation" if remediation else "detection"


def summarize(script: dict, summary: dict | None = None) -> dict:
    """A script for the list. ``summary`` None: its counts could not be read."""
    known = summary is not None
    summary = summary or {}

    def count(name: str) -> int:
        return summary.get(name) or 0

    return {
        "id": script.get("id", ""),
        "name": script.get("displayName") or "",
        "description": script.get("description") or "",
        "publisher": script.get("publisher") or "",
        "version": script.get("version") or "",
        "kind": kind(script),
        "read_only": bool(script.get("isGlobalScript")),
        "run_as": script.get("runAsAccount") or "system",
        "run_32bit": bool(script.get("runAs32Bit")),
        "signature_check": bool(script.get("enforceSignatureCheck")),
        "modified": script.get("lastModifiedDateTime") or "",
        "summary": {
            "known": known,
            "ok": count("noIssueDetectedDeviceCount"),
            "issue": count("issueDetectedDeviceCount"),
            "fixed": count("issueRemediatedDeviceCount"),
            # Devices with an issue that neither the remediation fixed nor an error explains.
            "unresolved": max(
                count("issueDetectedDeviceCount")
                - count("issueRemediatedDeviceCount")
                - count("remediationScriptErrorDeviceCount"),
                0,
            ),
            "recurred": count("issueReoccurredDeviceCount"),
            "error": count("detectionScriptErrorDeviceCount")
            + count("remediationScriptErrorDeviceCount"),
            "pending": count("detectionScriptPendingDeviceCount"),
            "last_run": summary.get("lastScriptRunDateTime") or "",
        },
    }


def device_row(state: dict) -> dict:
    """One device: its states, everything the scripts wrote, and the parsed output."""
    device = state.get("managedDevice") or {}
    state_id = state.get("id") or ""
    # The state id is "<script id>:<device id>" when the device itself is not expanded.
    device_id = device.get("id") or (state_id.split(":", 1)[1] if ":" in state_id else state_id)
    pre = state.get("preRemediationDetectionScriptOutput") or ""
    post = state.get("postRemediationDetectionScriptOutput") or ""
    # After a remediation, what the detection found the second time is the current truth.
    current = post or pre
    parsed = scriptoutput.parse(current)
    return {
        "id": state_id,
        "device_id": device_id,
        "device": device.get("deviceName") or "",
        "user": device.get("userPrincipalName") or "",
        "detection": state.get("detectionState") or "unknown",
        "remediation": state.get("remediationState") or "unknown",
        "updated": state.get("lastStateUpdateDateTime") or "",
        "synced": state.get("lastSyncDateTime") or "",
        "output": current,
        "pre_output": pre,
        "post_output": post,
        "detection_error": state.get("preRemediationDetectionScriptError") or "",
        "remediation_error": state.get("remediationScriptError") or "",
        "post_error": state.get("postRemediationDetectionScriptError") or "",
        "format": parsed["kind"],
        "fields": parsed["fields"],
        "items": parsed["items"],
    }


def _schedule_out(schedule: dict | None) -> dict | None:
    if not schedule:
        return None
    kind_ = next(
        (key for key, value in SCHEDULES.items() if value == schedule.get("@odata.type")),
        "other",
    )
    time = str(schedule.get("time") or "")[:5]
    return {
        "type": kind_,
        "interval": schedule.get("interval") or 1,
        "time": time,
        "date": str(schedule.get("date") or "")[:10],
        "utc": bool(schedule.get("useUtc")),
    }


def describe_assignment(assignment: dict) -> dict:
    target = assignment.get("target") or {}
    type_ = next((key for key, value in TARGETS.items() if value == target.get("@odata.type")), "")
    return {
        "type": type_ or "other",
        "id": target.get("groupId"),
        "filter_id": target.get("deviceAndAppManagementAssignmentFilterId"),
        "filter_type": target.get("deviceAndAppManagementAssignmentFilterType"),
        "remediate": bool(assignment.get("runRemediationScript")),
        "schedule": _schedule_out(assignment.get("runSchedule")),
    }


# --------------------------------------------------------------------------- writing


def _text(value, limit: int, key: str, required: bool = False) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise FormError(key)
    if len(text) > limit:
        raise FormError(key, str(limit))
    return text


def _script(value, key: str, required: bool) -> str:
    text = str(value or "")
    if required and not text.strip():
        raise FormError(key)
    if "\x00" in text:
        raise FormError(key)
    if len(text.encode("utf-8")) > MAX_SCRIPT_BYTES:
        raise FormError("error.script_too_large", str(MAX_SCRIPT_BYTES // 1024))
    return text


def clean_form(form: dict) -> dict:
    """What a person filled in, checked. Raises ``FormError`` with a translation key."""
    if not isinstance(form, dict):
        raise FormError("error.script_bad_form")
    run_as = form.get("run_as", "system")
    if run_as not in ("system", "user"):
        raise FormError("error.script_bad_run_as")
    return {
        "name": _text(form.get("name"), MAX_NAME, "error.script_name", required=True),
        "description": _text(form.get("description"), MAX_DESCRIPTION, "error.script_description"),
        "publisher": _text(form.get("publisher"), MAX_NAME, "error.script_publisher"),
        "detection": _script(form.get("detection"), "error.script_detection", True),
        "remediation": _script(form.get("remediation"), "error.script_remediation", False),
        "run_as": run_as,
        "run_32bit": form.get("run_32bit") is True,
        "signature_check": form.get("signature_check") is True,
    }


def script_body(clean: dict) -> dict:
    """The body of a new script."""
    return {
        "@odata.type": "#microsoft.graph.deviceHealthScript",
        "displayName": clean["name"],
        "description": clean["description"],
        "publisher": clean["publisher"] or "IntuneAppFastDeploy",
        "runAsAccount": clean["run_as"],
        "runAs32Bit": clean["run_32bit"],
        "enforceSignatureCheck": clean["signature_check"],
        "detectionScriptContent": encode_script(clean["detection"]),
        "remediationScriptContent": encode_script(clean["remediation"])
        if clean["remediation"].strip()
        else "",
        "roleScopeTagIds": ["0"],
    }


def script_patch(current: dict, clean: dict) -> dict:
    """Only what changed; ``current`` is the script as Graph returned it, content included."""
    wanted = script_body(clean)
    changes: dict = {}
    for key in (
        "displayName",
        "description",
        "publisher",
        "runAsAccount",
        "runAs32Bit",
        "enforceSignatureCheck",
    ):
        if wanted[key] != current.get(key):
            changes[key] = wanted[key]
    if clean["detection"] != decode(current.get("detectionScriptContent")):
        changes["detectionScriptContent"] = wanted["detectionScriptContent"]
    if clean["remediation"] != decode(current.get("remediationScriptContent")):
        changes["remediationScriptContent"] = wanted["remediationScriptContent"]
    return changes


def schedule_body(raw: dict | None) -> dict:
    """A run schedule from the form: once (date and time), every N hours, or every N days."""
    raw = raw or {}
    type_ = raw.get("type", "daily")
    if type_ not in SCHEDULES:
        raise FormError("error.script_bad_schedule")
    interval = raw.get("interval", 1)
    if type(interval) is not int or not 1 <= interval <= 23:
        raise FormError("error.script_bad_interval")
    body: dict = {"@odata.type": SCHEDULES[type_], "interval": interval}
    if type_ == "hourly":
        return body
    time = str(raw.get("time") or "")
    if not TIME.fullmatch(time):
        raise FormError("error.script_bad_time")
    body.update({"time": f"{time}:00", "useUtc": raw.get("utc") is True})
    if type_ == "once":
        date = str(raw.get("date") or "")
        if not DATE.fullmatch(date):
            raise FormError("error.script_bad_date")
        body["date"] = date
    return body


def with_remediation(assignments: list[dict], remediation: bool) -> list[dict]:
    """The assignments as Graph returned them, sent back with the remediation switch set."""
    result = []
    for item in assignments:
        target = item.get("target") or {}
        excluded = target.get("@odata.type") == TARGETS["exclusion"]
        copy = {key: value for key, value in item.items() if key != "id"}
        result.append({**copy, "runRemediationScript": remediation and not excluded})
    return result


def _target_body(target: object) -> tuple[dict, str]:
    """The Graph target of one target of the form, and the key that tells duplicates apart."""
    if not isinstance(target, dict) or target.get("type") not in TARGETS:
        raise FormError("error.script_bad_targets")
    type_ = target["type"]
    graph_target: dict = {"@odata.type": TARGETS[type_]}
    key = type_
    if type_ in ("group", "exclusion"):
        group_id = str(target.get("id") or "")
        if not GUID.fullmatch(group_id):
            raise FormError("error.script_bad_targets")
        graph_target["groupId"] = group_id
        key = group_id.lower()
    filter_id = target.get("filter_id")
    if filter_id and type_ != "exclusion":
        if not GUID.fullmatch(str(filter_id)) or target.get("filter_type") not in (
            "include",
            "exclude",
        ):
            raise FormError("error.script_bad_targets")
        graph_target["deviceAndAppManagementAssignmentFilterId"] = filter_id
        graph_target["deviceAndAppManagementAssignmentFilterType"] = target["filter_type"]
    return graph_target, key


def target_bodies(targets: list) -> list[dict]:
    """The Graph targets of the form's targets (group, exclusion, all devices, all users),
    each checked, none twice. Shared by the scripts and the compliance policy."""
    if not isinstance(targets, list) or len(targets) > MAX_TARGETS:
        raise FormError("error.script_bad_targets")
    result: list[dict] = []
    seen: set[str] = set()
    for target in targets:
        graph_target, key = _target_body(target)
        if key in seen:
            raise FormError("error.script_duplicate_target")
        seen.add(key)
        result.append(graph_target)
    return result


def assignments_body(targets: list, remediation: bool) -> list[dict]:
    """Every assignment of a script, from the targets of the form (each with its schedule)."""
    result: list[dict] = []
    for target, graph_target in zip(targets, target_bodies(targets), strict=True):
        type_ = target["type"]
        assignment: dict = {
            "@odata.type": ASSIGNMENT,
            "target": graph_target,
            "runRemediationScript": remediation and type_ != "exclusion",
        }
        if type_ != "exclusion":
            assignment["runSchedule"] = schedule_body(target.get("schedule"))
        result.append(assignment)
    return result
