"""The form of a new version of an automated application, filled without a person.

The same form the review screen shows, built in three layers:

1. ``appmodel.propose_form``: what the installer says, and what the application in Intune
   already has (its commands, its detection moved to the new version);
2. what the source says (winget's manifest): silent switches, scope, the MSI product code,
   the uninstall entry of an EXE for a registry detection; only where the first layer left
   a field empty, and never over an application that already exists;
3. what a person set once for every version (``overrides``); a detection on the version is
   then moved to this version.

``appmodel.missing_fields`` then says what is still missing.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping

from . import appmodel

UNINSTALL_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
# In a command a person set, the installer's file name, replaced by each version's.
INSTALLER = "{installer}"
_GUID = re.compile(r"\{[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\}", re.ASCII)
# A key name in the Uninstall key: no path, no wildcard, printable.
_KEY_NAME = re.compile(r"[^\\/*?\x00-\x1f]{1,200}")
# Switches of a community manifest go into a command run as SYSTEM: letters, digits and
# the signs switches use, nothing a shell reads (& | < > ^ % " ` or a new line).
_SWITCHES = re.compile(r"[A-Za-z0-9 /\\:=._,+{}-]{1,300}", re.ASCII)


def _hinted(form: dict, analysis: dict, hints: Mapping) -> None:
    """Fill what the installer left empty from the manifest of a new application; a
    switch with any other sign is not used (the command is then missing)."""
    file_name = analysis.get("file_name", "")
    given = hints.get("switches") or {}
    switches = {
        key: value
        for key, value in given.items()
        if isinstance(value, str) and _SWITCHES.fullmatch(value)
    }
    silent = switches.get("silent") or switches.get("silent_progress") or ""
    if not form.get("install_command") and silent and file_name:
        custom = switches.get("custom") or ""
        form["install_command"] = f'"{file_name}" {silent} {custom}'.strip()
    scope = hints.get("scope")
    if scope in ("machine", "user"):
        form["run_as"] = "system" if scope == "machine" else "user"
    product_code = str(hints.get("product_code") or "")
    if analysis.get("kind") == "msi" and _GUID.fullmatch(product_code):
        form["detection"] = {"type": "msi", "product_code": product_code}
        return
    detection = form.get("detection") or {}
    if (
        analysis.get("kind") == "exe"
        and detection.get("type") == "file"
        and not detection.get("path")
    ):
        registry = _registry_detection(hints, analysis.get("version", ""))
        if registry is not None:
            form["detection"] = registry


def _registry_detection(hints: Mapping, version: str) -> dict | None:
    """``DisplayVersion`` of the uninstall entry the manifest names, at or above this
    version, in the hive of the scope and the view of the architecture."""
    for entry in hints.get("arp") or []:
        name = str(entry.get("product_code") or "")
        if not _KEY_NAME.fullmatch(name):
            continue
        hive = "HKEY_CURRENT_USER" if hints.get("scope") == "user" else "HKEY_LOCAL_MACHINE"
        return {
            "type": "registry",
            "key": f"{hive}\\{UNINSTALL_KEY}\\{name}",
            "value_name": "DisplayVersion",
            "operator": "version_ge",
            "value": str(entry.get("version") or version),
            "check32": hints.get("architecture") == "x86",
        }
    return None


def _moved(detection: dict, analysis: dict, version: str) -> dict:
    """A detection set by a person, moved to this version."""
    detection = copy.deepcopy(detection)
    if detection.get("type") == "msi":
        code = (analysis.get("msi") or {}).get("product_code", "")
        if code:
            detection["product_code"] = code
    elif detection.get("type") in ("file", "registry") and detection.get("operator") in (
        "version_ge",
        "string_eq",
    ):
        detection["value"] = version
    return detection


def build(
    analysis: dict,
    existing: dict | None,
    hints: Mapping,
    overrides: Mapping,
    rollout: str = "pilot",
    version: str = "",
) -> dict:
    """The form to publish this installer with, as an update of ``existing`` when given.
    ``version`` is the source's: it stands in when the installer does not say its own."""
    form = appmodel.propose_form(analysis, existing)
    if existing is None:
        _hinted(form, analysis, hints)
    version = form.get("version") or version
    form["version"] = version
    for key, value in overrides.items():
        form[key] = copy.deepcopy(value)
        if isinstance(form[key], str) and INSTALLER in form[key]:
            form[key] = form[key].replace(INSTALLER, str(analysis.get("file_name") or ""))
    moved = "detection" in overrides or not analysis.get("version")
    if moved and isinstance(form.get("detection"), dict):
        form["detection"] = _moved(form["detection"], analysis, version)
    form.update(
        mode="supersede" if existing is not None else "new",
        rollout=rollout,
        supersedence_type="update",
    )
    form.pop("warnings", None)
    return form


def missing(form: dict, analysis: dict, existing: dict | None) -> list[str]:
    """The names of the fields still missing or wrong, each once."""
    found = appmodel.missing_fields(form, analysis, existing)
    return list(dict.fromkeys(str(item["field"]) for item in found))
