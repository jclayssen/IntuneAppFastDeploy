"""Removal of software from the devices: settings and the script that applies them.

Pure functions. The PowerShell script in ``scripts/Remove-Software.ps1`` is a
fixed template; the settings chosen in the tool are passed to it as base64
encoded JSON, so nothing typed by a person is ever assembled into code.
"""

from __future__ import annotations

import base64
import calendar
import json
import re
import sys
import time
import unicodedata
from pathlib import Path

TEMPLATE = Path(__file__).parent / "scripts" / "Remove-Software.ps1"
MODES = ("Detect", "Requirement", "Uninstall")
# auto: the script finds the program in Programs and features or in the Store by itself.
KINDS = ("auto", "machine", "user", "store")
MAX_NAMES = 50
# The settings travel base64-encoded in the detection script, and are read back from
# Intune only up to a set length (_CONFIG_LINE): with every name, version and the command
# at their limits, in four-byte characters, they stay well under it.
MAX_VERSIONS = 100
MAX_VERSION_LENGTH = 100
_VERSION = re.compile(r"^\d+(\.\d+){0,3}$")


class RemovalError(ValueError):
    """Carries a translation key for the UI, and sometimes a detail."""

    detail = ""


def slug(text: str) -> str:
    """A short, file-name-safe label used for the log file on the devices."""
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return cleaned[:40] or "software"


# Unicode default-ignorable code points outside categories C and Z (those are refused
# by category): they show nothing either.
_IGNORABLE_RANGES = (
    (0x034F, 0x034F),  # combining grapheme joiner
    (0x115F, 0x1160),  # Hangul fillers
    (0x17B4, 0x17B5),  # Khmer inherent vowels
    (0x180B, 0x180F),  # Mongolian variation selectors
    (0x3164, 0x3164),  # Hangul filler
    (0xFE00, 0xFE0F),  # variation selectors
    (0xFFA0, 0xFFA0),  # half-width Hangul filler
    (0xE0100, 0xE01EF),  # variation selectors supplement
)


def _invisible(char: str) -> bool:
    if char == " ":
        return False
    if unicodedata.category(char)[0] in "CZ":
        return True
    point = ord(char)
    return any(low <= point <= high for low, high in _IGNORABLE_RANGES)


def plain_name(name: str) -> bool:
    """A name made of visible characters and ordinary spaces only.

    Invisible characters (soft hyphen, zero-width space, direction marks, variation
    selectors, Hangul fillers) can make two names compare as different in Python and
    as equal in Windows PowerShell, whose comparison depends on the culture: a
    protected program could slip through. The script on the devices also compares
    names ordinally; this refuses them before they get there.
    """
    return not any(_invisible(char) for char in name)


def clean_config(raw: dict) -> dict:
    """Validate what the UI sends and return exactly what the script needs."""
    if not isinstance(raw, dict):
        raise RemovalError("error.removal_no_name")
    listed = raw.get("names") or []
    # A text, not a list: each of its letters would become a name.
    if not isinstance(listed, list):
        raise RemovalError("error.removal_bad_name")
    names: list[str] = []
    for name in listed:
        name = str(name).strip()
        if name and name.casefold() not in {existing.casefold() for existing in names}:
            names.append(name)
    if not names:
        raise RemovalError("error.removal_no_name")
    if len(names) > MAX_NAMES or any(len(name) > 300 or not plain_name(name) for name in names):
        raise RemovalError("error.removal_bad_name")

    kind = raw.get("kind") or "auto"
    if kind not in KINDS:
        raise RemovalError("error.removal_bad_kind")

    versions = raw.get("versions") or {"mode": "any"}
    if not isinstance(versions, dict):
        raise RemovalError("error.removal_bad_versions")
    mode = versions.get("mode", "any")
    if mode == "any":
        rule: dict = {"mode": "any"}
    elif mode == "list":
        listed = versions.get("values") or []
        # A text, not a list: each of its letters would become a version.
        if not isinstance(listed, list) or not all(isinstance(value, str) for value in listed):
            raise RemovalError("error.removal_bad_versions")
        values = [value.strip() for value in listed if value.strip()]
        if not values:
            raise RemovalError("error.removal_bad_versions")
        if len(values) > MAX_VERSIONS or any(len(value) > MAX_VERSION_LENGTH for value in values):
            raise RemovalError("error.removal_versions_limit")
        rule = {"mode": "list", "values": values}
    elif mode == "below":
        value = str(versions.get("value") or "").strip()
        if not _VERSION.fullmatch(value):
            raise RemovalError("error.removal_bad_versions")
        rule = {"mode": "below", "value": value}
    else:
        raise RemovalError("error.removal_bad_versions")

    command = str(raw.get("command") or "").strip()
    if kind == "store":
        command = ""  # Store apps are removed by Windows itself
    if len(command) > 1000 or "\n" in command or "\r" in command or "\x00" in command:
        raise RemovalError("error.removal_bad_command")

    return {
        "names": names,
        "kind": kind,
        "versions": rule,
        "command": command,
        "slug": slug(names[0]),
        "timeout_seconds": _seconds(raw.get("timeout_seconds"), 1800, 5, 7200),
        "settle_seconds": _seconds(raw.get("settle_seconds"), 120, 1, 600),
    }


def confirmation(names: list[str]) -> str:
    """What a person types to confirm a rule: its first name, then ``+`` and how many
    others it holds (``7-Zip +2``), so a name after the first is never confirmed unseen."""
    return names[0] if len(names) == 1 else f"{names[0]} +{len(names) - 1}"


def confirmed(names: list[str], typed: object) -> bool:
    """Whether the text typed is the confirmation of these names, ignoring case."""
    return str(typed or "").strip().casefold() == confirmation(names).casefold()


def _seconds(value, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):  # OverflowError: JSON's Infinity
        return default
    return min(max(number, low), high) if number > 0 else default


def render_script(config: dict, mode: str) -> str:
    """The script for one mode, with the settings embedded as data."""
    if mode not in MODES:
        raise RemovalError("error.removal_bad_mode")
    payload = json.dumps(clean_config(config), ensure_ascii=False, separators=(",", ":"))
    encoded = base64.b64encode(payload.encode("utf-8")).decode("ascii")
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count("'@@CONFIG@@'") != 1 or template.count("'@@MODE@@'") != 1:
        raise RuntimeError("the removal script template is damaged")
    return template.replace("'@@CONFIG@@'", f"'{encoded}'").replace("'@@MODE@@'", f"'{mode}'")


def script_file_name(config: dict) -> str:
    return f"Remove-{clean_config(config)['slug']}.ps1"


# --------------------------------------------------------------------------- inventory


def version_key(version: str) -> tuple[int, ...] | None:
    """Same reading of a version as the script: leading numbers, nothing else.

    "8.0.2010.9" -> (8, 0, 2010, 9); "1.2 beta" -> (1, 2, 0, 0); "beta" -> None.
    Read character by character: the text comes from the inventory, and a
    regular expression here would be one more thing to prove harmless.
    """
    text = (version or "").lstrip()
    parts: list[int] = []
    position = 0
    while len(parts) < 4:
        end = position
        while end < len(text) and text[end] in "0123456789":
            end += 1
        if end == position:
            break
        if end - position > 9:
            return None  # not a version number
        parts.append(int(text[position:end]))
        if end < len(text) and text[end] == ".":
            position = end + 1
        else:
            break
    if not parts:
        return None
    return tuple(parts + [0] * (4 - len(parts)))


def version_wanted(rule: dict, version: str) -> bool:
    """Mirror of ``Test-VersionWanted`` in the script, to count devices before publishing."""
    mode = rule.get("mode", "any")
    if mode == "any":
        return True
    if mode == "list":
        return version in rule.get("values", [])
    if mode == "below":
        installed, limit = version_key(version), version_key(str(rule.get("value", "")))
        return installed is not None and limit is not None and installed < limit
    return False


def matching_installs(groups: list[dict], config: dict) -> list[dict]:
    """Inventory rows a rule would act on: ``[{name, version, devices}]``."""
    wanted = {name.casefold() for name in config["names"]}
    rows = []
    for group in groups:
        if group["name"].casefold() not in wanted:
            continue
        for entry in group["versions"]:
            if version_wanted(config["versions"], entry["version"]):
                rows.append(
                    {
                        "name": group["name"],
                        "version": entry["version"],
                        "devices": entry["devices"],
                    }
                )
    return rows


# --------------------------------------------------------------------------- Intune objects

WIN32 = "#microsoft.graph.win32LobApp"
SCRIPT_RULE = "#microsoft.graph.win32LobAppPowerShellScriptRule"
NAME_PREFIX = "Removal - "
PUBLISHER = "IntuneAppFastDeploy"
# First words of the description of a removal application: how long the rule lasts.
# Written first so that a long list of names cut at 1000 characters never cuts it.
DURATIONS = {
    False: "One-off removal by IntuneAppFastDeploy: it ends once the software is gone.",
    True: "Permanent removal by IntuneAppFastDeploy: it stays until someone ends it.",
}
_CONFIG_LINE = re.compile(r"^\$ConfigBase64 = '([A-Za-z0-9+/=]{1,200000})'\r?$", re.MULTILINE)
_GRAPH_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


def encode_script(script: str) -> str:
    # Windows PowerShell 5.1 needs the byte order mark to read accents correctly.
    return base64.b64encode(script.encode("utf-8-sig")).decode("ascii")


def detection_rule(config: dict) -> dict:
    return {
        "@odata.type": SCRIPT_RULE,
        "ruleType": "detection",
        "enforceSignatureCheck": False,
        "runAs32Bit": False,
        "scriptContent": encode_script(render_script(config, "Detect")),
        "operationType": "notConfigured",
        "operator": "notConfigured",
        "comparisonValue": None,
    }


def description(config: dict, permanent: bool | None) -> str:
    """Says what the rule removes and, for a known duration, how long it lasts.

    The duration is the one thing about a rule that Intune holds nowhere else: another
    instance of the tool reads it back from here (``duration_of``).
    """
    listed = ", ".join(config["names"])
    text = f"Removes this software from the devices: {listed}. "
    if permanent is True or permanent is False:
        text = f"{DURATIONS[permanent]} {text}Assign it with the Uninstall intent only."
    else:
        text += "Created by IntuneAppFastDeploy; assign it with the Uninstall intent only."
    return text[:1000]


def content_fields(config: dict, permanent: bool | None) -> dict:
    """What depends on the settings: sent when creating the app and when changing a rule."""
    config = clean_config(config)
    file_name = script_file_name(config)
    return {
        "description": description(config, permanent),
        "fileName": file_name.rsplit(".", 1)[0] + ".intunewin",
        "setupFilePath": file_name,
        # Installing does nothing: this application only exists to uninstall.
        "installCommandLine": "cmd.exe /c exit 0",
        "uninstallCommandLine": (
            "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass "
            f'-File "{file_name}" -Mode Uninstall'
        ),
        "installExperience": {
            "runAsAccount": "user" if config["kind"] == "user" else "system",
            "deviceRestartBehavior": "suppress",
        },
        "rules": [detection_rule(config)],
    }


def app_body(config: dict, permanent: bool) -> dict:
    config = clean_config(config)
    body = {
        "@odata.type": WIN32,
        "displayName": (NAME_PREFIX + config["names"][0])[:200],
        "publisher": PUBLISHER,
        "displayVersion": "1",
        "isFeatured": False,
        "applicableArchitectures": "x86,x64",
        "minimumSupportedWindowsRelease": "1607",
        "returnCodes": [
            {"returnCode": 0, "type": "success"},
            {"returnCode": 3010, "type": "softReboot"},
            {"returnCode": 1641, "type": "hardReboot"},
        ],
    }
    body.update(content_fields(config, permanent))
    return body


# --------------------------------------------------------------------------- reading them back


def is_removal_app(app: dict) -> bool:
    """An application summary (``appmodel.summarize``) that looks like a removal rule."""
    return app.get("publisher") == PUBLISHER and str(app.get("name") or "").startswith(NAME_PREFIX)


# The Entra group of the devices picked one by one for a rule, as the tool creates it.
GROUP_NAME = "IntuneAppFastDeploy removal - "  # start of its display name
GROUP_NICKNAME = "iafd-removal-"  # start of its mail nickname, which ends with "-<app id[:8]>"
GROUP_DESCRIPTION = (
    "Devices picked one by one for a software removal. Created by IntuneAppFastDeploy; "
    "deleted when the removal rule ends."
)


def group_nickname(label: str, app_id: str) -> str:
    return GROUP_NICKNAME + slug(label)[:30] + "-" + app_id[:8]


def is_device_group(details: dict, app_id: str) -> bool:
    """The group the tool created for the devices of this application's rule.

    ``details`` as ``graph.group_details`` returns them. Its name, nickname and
    description must be the ones the tool sets, and it must still be the kind of group
    the tool creates: security, not mail-enabled, members added one by one (not a
    dynamic or Microsoft 365 group). Any of them changed in Entra ID makes it another
    group: it is not taken up, and not deleted when the rule ends.
    """
    nickname = str(details.get("mailNickname") or "").casefold()
    return (
        nickname.startswith(GROUP_NICKNAME)
        and nickname.endswith("-" + app_id[:8].casefold())
        and str(details.get("displayName") or "").startswith(GROUP_NAME)
        and details.get("description") == GROUP_DESCRIPTION
        and details.get("securityEnabled") is True
        and details.get("mailEnabled") is False
        and not details.get("groupTypes")
    )


def duration_of(text: object) -> bool | None:
    """True (permanent), False (one-off) or None when the description does not say.

    Applications published before the duration was written, or whose description
    someone changed in the portal, say nothing: their duration is unknown.
    """
    if not isinstance(text, str):
        return None
    for permanent, marker in DURATIONS.items():
        if text.startswith(marker):
            return permanent
    return None


def config_from_rules(rules: list[dict]) -> dict | None:
    """The settings embedded in the detection script, validated; None when unreadable.

    The script comes from Intune, where anyone with the rights can change it: it is
    read as data, and its settings go through ``clean_config`` like any other input.
    """
    scripts = [
        rule
        for rule in rules
        if rule.get("@odata.type") == SCRIPT_RULE and rule.get("ruleType") == "detection"
    ]
    if len(scripts) != 1:
        return None
    try:
        script = base64.b64decode(scripts[0].get("scriptContent") or "", validate=True)
        found = _CONFIG_LINE.findall(script.decode("utf-8-sig"))
        if len(found) != 1:
            return None
        raw = json.loads(base64.b64decode(found[0], validate=True).decode("utf-8"))
        if not isinstance(raw, dict):
            return None
        return clean_config(raw)
    except (ValueError, UnicodeDecodeError, AttributeError, TypeError):
        return None


def stamp_of(value: object) -> str | None:
    """A Graph date ("2026-11-28T23:10:54.1234567Z") written like the rules write theirs."""
    if not isinstance(value, str) or not _GRAPH_TIME.match(value):
        return None
    stamp = value[:19] + "Z"
    return stamp if moment(stamp) is not None else None


# --------------------------------------------------------------------------- older versions

REPLACE_TEMPLATE = Path(__file__).parent / "scripts" / "Replace-Software.ps1"
REQUIREMENT_NAME = "IntuneAppFastDeploy: an older version is installed"
REPLACE_MODES = ("upgrade", "reinstall")


def clean_replace(raw: dict | None, new_version: str) -> dict | None:
    """Settings of "replace an older version", or ``None`` when it is not used.

    ``upgrade``: the new installer upgrades over the old version; the app is only
    offered to devices that have an older version. ``reinstall``: the old version
    is removed first, by the removal script shipped in the package.
    """
    if not raw or not raw.get("enabled"):
        return None
    mode = raw.get("mode", "upgrade")
    if mode not in REPLACE_MODES:
        raise RemovalError("error.replace_bad_mode")
    below = str(raw.get("below") or new_version or "").strip()
    config = clean_config(
        {
            "names": raw.get("names"),
            "kind": "machine",
            "versions": {"mode": "below", "value": below},
            "command": raw.get("command") if mode == "reinstall" else "",
        }
    )
    return {"mode": mode, "config": config}


def requirement_rule(config: dict) -> dict:
    """Intune only installs the app where the script answers "present"."""
    return {
        "@odata.type": SCRIPT_RULE,
        "ruleType": "requirement",
        "displayName": REQUIREMENT_NAME,
        "enforceSignatureCheck": False,
        "runAs32Bit": False,
        "runAsAccount": "system",
        "scriptContent": encode_script(render_script(config, "Requirement")),
        "operationType": "string",
        "operator": "equal",
        "comparisonValue": "present",
    }


def is_tool_requirement(rule: dict) -> bool:
    return rule.get("ruleType") == "requirement" and rule.get("displayName") == REQUIREMENT_NAME


def replace_script_name(config: dict) -> str:
    return f"Replace-{clean_config(config)['slug']}.ps1"


def render_replace_script(config: dict, install_command: str) -> str:
    """The wrapper used as install command: remove the old version, then install."""
    install_command = install_command.strip()
    if not install_command or "\n" in install_command or "\r" in install_command:
        raise RemovalError("error.replace_bad_install")
    payload = json.dumps(
        {"remove_script": script_file_name(config), "install_command": install_command},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    template = REPLACE_TEMPLATE.read_text(encoding="utf-8")
    if template.count("'@@CONFIG@@'") != 1:
        raise RuntimeError("the replacement script template is damaged")
    encoded = base64.b64encode(payload.encode("utf-8")).decode("ascii")
    return template.replace("'@@CONFIG@@'", f"'{encoded}'")


def replace_install_command(config: dict) -> str:
    return (
        "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass "
        f'-File "{replace_script_name(config)}"'
    )


STATES = {
    "notInstalled": "removed",
    "installed": "pending",
    "pendingInstall": "pending",
    "uninstallFailed": "failed",
    "failed": "failed",
    "notApplicable": "not_applicable",
}


def status_rows(statuses: list[dict]) -> dict:
    """Per-device result of a removal, from the app's device statuses in Intune."""
    rows = []
    for status in statuses:
        code = status.get("errorCode") or 0
        rows.append(
            {
                "device": status.get("deviceName") or "",
                "user": status.get("userPrincipalName") or status.get("userName") or "",
                "state": STATES.get(status.get("installState", ""), "unknown"),
                "error": f"0x{code & 0xFFFFFFFF:08X}" if code else "",
                "last_sync": status.get("lastSyncDateTime") or "",
            }
        )
    rows.sort(key=lambda row: (row["state"] != "failed", row["device"].casefold()))
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["state"]] = counts.get(row["state"], 0) + 1
    return {"rows": rows, "counts": counts}


MIN_RULE_AGE = 24 * 3600  # seconds a one-off rule must exist before it may end by itself
STAMP = "%Y-%m-%dT%H:%M:%SZ"  # UTC, how ``created_at`` and ``changed_at`` are written
# Targets that reach every device with the software, whether Intune lists it or not.
# All users is treated like All devices: a device used by a licensed user is reached.
EVERYONE = ("allDevices", "allUsers")


def moment(value: object) -> float | None:
    """Seconds since the epoch of a stored stamp; None when it is missing or malformed."""
    if not isinstance(value, str):
        return None
    try:
        return float(calendar.timegm(time.strptime(value, STAMP)))
    except (ValueError, OverflowError):
        return None


def auto_end_eligible(rule: dict, now: float) -> bool:
    """True for a one-off, non-remediation rule left unchanged for at least MIN_RULE_AGE.

    The age counts from the later of ``created_at`` and ``changed_at`` (targets, picked
    devices or settings changed). A malformed ``changed_at`` is ignored; a malformed
    ``created_at`` makes the rule not eligible. A rule read back from Intune without
    its groups (``incomplete``) is not eligible: the devices it targets are not known.
    """
    if rule.get("permanent") is not False or rule.get("mechanism") == "remediation":
        return False
    if rule.get("incomplete"):
        return False
    created = moment(rule.get("created_at"))
    if created is None:
        return False
    changed = moment(rule.get("changed_at"))
    since = created if changed is None else max(created, changed)
    return now - since >= MIN_RULE_AGE


def known_target_has_software(rule: dict, with_software: set[str]) -> bool:
    """True when a device the rule is known to target still has the software.

    Intune may not list such a device yet: a device picked one by one can take up to an
    hour to count as a member of the rule's group, and under All devices or All users
    every device with the software is targeted, checked in since or not.
    """
    if not with_software:
        return False
    if any(target.get("type") in EVERYONE for target in rule.get("targets") or []):
        return True
    still_there = {device_id.casefold() for device_id in with_software}
    picked = (rule.get("device_group") or {}).get("devices") or []
    return any(str(device.get("id") or "").casefold() in still_there for device in picked)


def _target_keys(rule: dict) -> set[tuple[str, str]]:
    return {
        (str(target.get("type") or ""), str(target.get("id") or "").casefold())
        for target in rule.get("targets") or []
    }


def _group_keys(group: dict | None) -> tuple[str, frozenset[str]] | None:
    if not group:
        return None
    devices = frozenset(
        str(device.get("id") or "").casefold() for device in group.get("devices") or []
    )
    return str(group.get("id") or "").casefold(), devices


def same_for_ending(stored: dict, fresh: dict) -> bool:
    """Whether a rule read again from Intune (``fresh``) is the one that was judged.

    Settings, targets and the devices picked one by one must be the same. A duration
    Intune does not state is not a change: rules published before it was written there
    keep the one this instance stored. Without its groups, a rule that has a device
    group cannot be checked.
    """
    if fresh.get("config") != stored.get("config"):
        return False
    if fresh.get("permanent") is not None and fresh.get("permanent") != stored.get("permanent"):
        return False
    if _target_keys(fresh) != _target_keys(stored):
        return False
    if fresh.get("incomplete"):
        return not stored.get("device_group")
    return _group_keys(fresh.get("device_group")) == _group_keys(stored.get("device_group"))


def finished_on_devices(statuses: list[dict], with_software: set[str]) -> bool:
    """True when every listed device reports the removal done and none still has the software."""
    if not statuses:
        return False
    # Graph resources do not always write an identifier in the same case.
    still_there = {device_id.casefold() for device_id in with_software}
    for status in statuses:
        device_id = status.get("deviceId")
        if not device_id or device_id.casefold() in still_there:
            return False
        if STATES.get(status.get("installState", ""), "unknown") not in (
            "removed",
            "not_applicable",
        ):
            return False
    return True


def main(argv: list[str]) -> int:
    """``python -m iafd.removal <mode> <config.json> <out>`` - used by the Windows tests."""
    if len(argv) != 3:
        print("usage: python -m iafd.removal <mode> <config.json> <out.ps1>", file=sys.stderr)
        return 2
    mode, config_path, out_path = argv
    config = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    if mode == "Package":
        # {"removal": <removal settings>, "install_command": "..."} -> both scripts of a
        # "remove the older version, then install" package, written into a folder.
        removal_config = clean_config(config["removal"])
        folder = Path(out_path)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / script_file_name(removal_config)).write_text(
            render_script(removal_config, "Uninstall"), encoding="utf-8-sig"
        )
        wrapper = folder / replace_script_name(removal_config)
        wrapper.write_text(
            render_replace_script(removal_config, config["install_command"]), encoding="utf-8-sig"
        )
        print(wrapper.name)
        return 0
    # Windows PowerShell 5.1 reads a script without a byte order mark as ANSI:
    # write one so names with accents survive.
    Path(out_path).write_text(render_script(config, mode), encoding="utf-8-sig")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
