"""A winget update rule: its settings, the device script and the Intune payloads.

Pure functions, modelled on ``removal``. The PowerShell script in
``scripts/Update-WingetPackage.ps1`` is a fixed template: the settings go in as base64
encoded JSON and the shared winget functions are pasted in, so nothing a person types
(or a device reports) is ever assembled into code.
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

from . import removal, scripttemplates, winget
from .appmodel import assignment_for

TEMPLATE = Path(__file__).parent / "scripts" / "Update-WingetPackage.ps1"
MODES = ("Install", "Detect", "Requirement")
NAME = "Update - {id} ({scope})"
NAME_PREFIX = "Update - "
PUBLISHER = removal.PUBLISHER
# First words of the description: what the rule is and when it ends. Written first so that
# a long device-reported name cut at 1000 characters never cuts it.
MARKER = (
    "Update rule by IntuneAppFastDeploy: it ends once its devices are up to date, or after 30 days."
)
# What that end depends on, right after the marker (which stays as it is, being what a
# later version reads back): the tool checks at an administrator's sign-in, from the
# config folder that holds the rule; Intune alone never ends it.
END_NOTE = (
    "The tool ends it when an administrator signs in, as long as its config folder"
    " still holds the rule."
)
NICKNAME = "iafd-update-"
GROUP_NAME = "IntuneAppFastDeploy update - "
EXPIRY_DAYS = 30
RUN_AS = {"machine": "system", "user": "user"}
DEFAULT_TIMEOUT = 1800
MIN_TIMEOUT, MAX_TIMEOUT = 60, 3600
_DAY = 24 * 3600
_DESCRIPTION_LIMIT = 1000
_NAME_LIMIT = 200
_REQUIREMENT_NAME = "IntuneAppFastDeploy: the update is still pending"
_RETURN_CODES = [
    {"returnCode": 0, "type": "success"},
    {"returnCode": 3010, "type": "softReboot"},
    {"returnCode": 1641, "type": "hardReboot"},
    {"returnCode": 1618, "type": "retry"},
]
# What Intune reports for a device of the app, as the rule shows it.
_STATES = {
    "installed": "updated",
    "notApplicable": "not_applicable",
    "failed": "failed",
    "pendingInstall": "pending",
    "notInstalled": "pending",
}
_FINISHED = ("updated", "not_applicable")


class UpdateError(ValueError):
    """Carries a translation key for the UI, and sometimes a detail."""

    detail = ""


# --------------------------------------------------------------------------- settings


def clean_config(raw: dict) -> dict:
    """Validate the settings of a rule and return exactly what the script needs."""
    try:
        package = winget.package_id(raw.get("package_id"))
    except ValueError as exc:
        raise UpdateError("error.updates_bad_id") from exc
    scope = raw.get("scope")
    if not isinstance(scope, str) or scope not in winget.SCOPES:
        raise UpdateError("error.updates_bad_scope")
    target = raw.get("target")
    if not winget.is_version(target):
        raise UpdateError("error.updates_bad_target")
    return {
        "package_id": package,
        "scope": scope,
        "target": target,
        "slug": removal.slug(package),
        "timeout_seconds": timeout(raw.get("timeout_seconds")),
    }


def timeout(value: object) -> int:
    """The time-out a device script runs winget with, clamped to 60-3600 seconds."""
    if isinstance(value, bool):
        return DEFAULT_TIMEOUT
    try:
        seconds = int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    return min(max(seconds, MIN_TIMEOUT), MAX_TIMEOUT) if seconds > 0 else DEFAULT_TIMEOUT


def render_script(config: dict, mode: str) -> str:
    """The script for one mode, with the settings embedded as data."""
    if mode not in MODES:
        raise UpdateError("error.updates_bad_mode")
    payload = json.dumps(clean_config(config), ensure_ascii=False, separators=(",", ":"))
    encoded = base64.b64encode(payload.encode("utf-8")).decode("ascii")
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count("'@@CONFIG@@'") != 1 or template.count("'@@MODE@@'") != 1:
        raise RuntimeError("the update script template is damaged")
    # The settings go in first, so nothing in the shared functions is ever replaced.
    script = template.replace("'@@CONFIG@@'", f"'{encoded}'").replace("'@@MODE@@'", f"'{mode}'")
    return scripttemplates.include_winget_package(script)


def script_file_name(config: dict) -> str:
    return f"Update-{clean_config(config)['slug']}.ps1"


# --------------------------------------------------------------------------- Intune objects


def description(config: dict, reported_name: str) -> str:
    config = clean_config(config)
    text = (
        f"{MARKER} {END_NOTE} Brings {config['package_id']} to {config['target']} or later "
        f"({config['scope']} scope)."
    )
    name = winget.clean_text(str(reported_name), _NAME_LIMIT)
    if name:
        text += f" Name reported by the devices: {name}"
    return text[:_DESCRIPTION_LIMIT]


def detection_rule(config: dict) -> dict:
    return {
        "@odata.type": removal.SCRIPT_RULE,
        "ruleType": "detection",
        "enforceSignatureCheck": False,
        "runAs32Bit": False,
        "scriptContent": removal.encode_script(render_script(config, "Detect")),
        "operationType": "notConfigured",
        "operator": "notConfigured",
        "comparisonValue": None,
    }


def requirement_rule(config: dict) -> dict:
    """Intune only installs where the script answers "present" (an update is pending)."""
    config = clean_config(config)
    return {
        "@odata.type": removal.SCRIPT_RULE,
        "ruleType": "requirement",
        "displayName": _REQUIREMENT_NAME,
        "enforceSignatureCheck": False,
        "runAs32Bit": False,
        "runAsAccount": RUN_AS[config["scope"]],
        "scriptContent": removal.encode_script(render_script(config, "Requirement")),
        "operationType": "string",
        "operator": "equal",
        "comparisonValue": "present",
    }


def content_patch(config: dict, reported_name: str) -> dict:
    """The description and rules: sent alone to extend a rule without uploading again."""
    return {
        "description": description(config, reported_name),
        "rules": [requirement_rule(config), detection_rule(config)],
    }


def app_body(config: dict, reported_name: str) -> dict:
    config = clean_config(config)
    file_name = script_file_name(config)
    body = {
        "@odata.type": removal.WIN32,
        "displayName": NAME.format(id=config["package_id"], scope=config["scope"])[:200],
        "publisher": PUBLISHER,
        "displayVersion": config["target"],
        "isFeatured": False,
        "applicableArchitectures": "x86,x64",
        "minimumSupportedWindowsRelease": "1607",
        "returnCodes": [dict(code) for code in _RETURN_CODES],
        "fileName": file_name.rsplit(".", 1)[0] + ".intunewin",
        "setupFilePath": file_name,
        "installCommandLine": (
            "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass "
            f'-File "{file_name}" -Mode Install'
        ),
        "uninstallCommandLine": "cmd.exe /c exit 0",
        "installExperience": {
            "runAsAccount": RUN_AS[config["scope"]],
            "deviceRestartBehavior": "suppress",
        },
    }
    body.update(content_patch(config, reported_name))
    return body


def is_update_app(app: dict) -> bool:
    """An application summary (``appmodel.summarize``) that looks like an update rule."""
    return app.get("publisher") == PUBLISHER and str(app.get("name") or "").startswith(NAME_PREFIX)


def assignments(group: dict) -> list[dict]:
    """One Required assignment to the rule's group, without notifications."""
    return [assignment_for({"type": "group", "id": group["id"]}, "required", "hideAll")]


def nickname(config: dict, app_id: str) -> str:
    return f"{NICKNAME}{clean_config(config)['slug']}-{app_id[:8]}"


def group_name(config: dict) -> str:
    config = clean_config(config)
    return f"{GROUP_NAME}{config['package_id']} ({config['scope']})"


# --------------------------------------------------------------------------- results


def _latest_status(statuses: list[dict]) -> dict[str, dict]:
    """The most recently synced status of each device, by lower-cased device id."""
    latest: dict[str, dict] = {}
    for status in statuses:
        key = str(status.get("deviceId") or "").casefold()
        sync = str(status.get("lastSyncDateTime") or "")
        if key and (key not in latest or sync >= str(latest[key].get("lastSyncDateTime") or "")):
            latest[key] = status
    return latest


def _state_of(status: dict | None) -> str:
    if status is None:
        return "waiting"
    return _STATES.get(str(status.get("installState") or ""), "unknown")


def status_rows(statuses: list[dict], devices: list[dict]) -> dict:
    """Per-device result of an update, for the devices stored in the rule only.

    A status for a device that is not in the rule is ignored; a rule device Intune
    lists no status for is ``waiting``.
    """
    latest = _latest_status(statuses)
    rows = []
    for device in devices:
        status = latest.get(str(device.get("id") or "").casefold())
        code = (status or {}).get("errorCode")
        has_code = isinstance(code, int) and not isinstance(code, bool) and code != 0
        rows.append(
            {
                "device": (status or {}).get("deviceName") or device.get("name") or "",
                "user": (status or {}).get("userPrincipalName") or "",
                "state": _state_of(status),
                "error": f"0x{code & 0xFFFFFFFF:08X}" if has_code else "",
                "last_sync": (status or {}).get("lastSyncDateTime") or "",
            }
        )
    rows.sort(key=lambda row: (row["state"] != "failed", row["device"].casefold()))
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["state"]] = counts.get(row["state"], 0) + 1
    waiting_for = [row["device"] for row in rows if row["state"] not in _FINISHED]
    return {"rows": rows, "counts": counts, "waiting_for": waiting_for}


def _states(statuses: list[dict], devices: list[dict]) -> list[str]:
    latest = _latest_status(statuses)
    return [_state_of(latest.get(str(d.get("id") or "").casefold())) for d in devices]


def done(statuses: list[dict], devices: list[dict]) -> bool:
    """True when every device stored in the rule is updated or not applicable."""
    states = _states(statuses, devices)
    return bool(states) and all(state in _FINISHED for state in states)


def pending_count(statuses: list[dict], devices: list[dict]) -> int:
    """Devices of the rule not finished yet: waiting, pending, failed or unknown."""
    return sum(1 for state in _states(statuses, devices) if state not in _FINISHED)


def expired(rule: dict, now: float) -> bool:
    """True once 30 days have passed since the later of ``created_at`` and ``extended_at``."""
    created = removal.moment(rule.get("created_at"))
    if created is None:
        return False
    extended = removal.moment(rule.get("extended_at"))
    since = created if extended is None else max(created, extended)
    return now >= since + EXPIRY_DAYS * _DAY


def main(argv: list[str]) -> int:
    """``python -m iafd.updaterule <settings.json> <mode> <out.ps1>``: for the Windows tests."""
    if len(argv) != 3:
        print("usage: python -m iafd.updaterule <settings.json> <mode> <out.ps1>", file=sys.stderr)
        return 2
    settings_path, mode, out_path = argv
    config = json.loads(Path(settings_path).read_text(encoding="utf-8-sig"))
    # Windows PowerShell 5.1 reads a script without a byte order mark as ANSI.
    Path(out_path).write_text(render_script(config, mode), encoding="utf-8-sig")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
