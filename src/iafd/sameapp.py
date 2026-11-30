"""Decide whether an Intune app is the same software as an analysed installer.

Pure functions: no Graph call, no state. The name comparison ignores dotted version numbers, so
"7-Zip 23.01 (x64 edition)" and "7-Zip 24.08 (x64 edition)" are the same software.
"""

from __future__ import annotations

import re

from .appmodel import default_name

_VERSION_IN_NAME = re.compile(r"(?<![\w.])v?\d+(?:\.\d+)+(?![\w.])", re.IGNORECASE)


def software_key(name: str) -> str:
    """Casefolded name without dotted version numbers, spaces collapsed."""
    without_versions = _VERSION_IN_NAME.sub(" ", name or "")
    return " ".join(without_versions.split()).casefold()


def _numeric_parts(version: str) -> list[int] | None:
    parts = (version or "").strip().split(".")
    if not all(p.isascii() and p.isdigit() for p in parts):
        return None
    numbers = [int(p) for p in parts]
    while numbers and numbers[-1] == 0:
        numbers.pop()
    return numbers


def compare_versions(a: str, b: str) -> int | None:
    """Return -1, 0 or 1, or None when either side is empty or not purely numeric."""
    left, right = _numeric_parts(a), _numeric_parts(b)
    if left is None or right is None:
        return None
    return (left > right) - (left < right)


def _upgrade_code(value: str | None) -> str:
    return (value or "").strip().strip("{}").casefold()


def same_software(app: dict, analysis: dict) -> bool:
    """True when the Intune app and the analysed installer are the same software."""
    app_code = _upgrade_code((app.get("msiInformation") or {}).get("upgradeCode"))
    new_code = _upgrade_code((analysis.get("msi") or {}).get("upgrade_code"))
    if app_code and new_code:
        return app_code == new_code
    key = software_key(app.get("displayName") or "")
    if not key or key != software_key(default_name(analysis)):
        return False
    app_publisher = (app.get("publisher") or "").strip().casefold()
    new_publisher = (analysis.get("publisher") or "").strip().casefold()
    return not (app_publisher and new_publisher) or app_publisher == new_publisher
