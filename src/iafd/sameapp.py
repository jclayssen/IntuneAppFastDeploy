"""Decide whether an Intune app is the same software as an analysed installer.

The comparison helpers are pure functions; only ``find`` reads Graph. The name comparison
ignores dotted version numbers, so "7-Zip 23.01 (x64 edition)" and "7-Zip 24.08 (x64 edition)"
are the same software.
"""

from __future__ import annotations

import logging
import re
from functools import cmp_to_key

import httpx

from . import appmodel, inventory
from .graph import Graph, GraphError

log = logging.getLogger("iafd.sameapp")

MAX_MATCHES = 10  # matches whose relationships are read; the others are ignored
# Longer than any real version number. The version of an Intune app is whatever was typed
# there: one of thousands of digits would make int() slow, then refuse it.
MAX_VERSION = 64

_VERSION_IN_NAME = re.compile(r"(?<![\w.])v?\d+(?:\.\d+)+(?![\w.])", re.IGNORECASE)


def software_key(name: str) -> str:
    """Casefolded name without dotted version numbers, spaces collapsed."""
    without_versions = _VERSION_IN_NAME.sub(" ", name or "")
    return " ".join(without_versions.split()).casefold()


def _numeric_parts(version: str) -> list[int] | None:
    text = (version or "").strip()
    if len(text) > MAX_VERSION:
        return None
    parts = text.split(".")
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


def _architecture_differs(app: dict, analysis: dict) -> bool:
    wanted = (analysis.get("architecture") or "").strip().casefold()
    declared = {p.strip().casefold() for p in (app.get("applicableArchitectures") or "").split(",")}
    declared.discard("")
    return wanted in ("x64", "x86", "arm64") and bool(declared) and wanted not in declared


def same_software(app: dict, analysis: dict) -> bool:
    """True when the Intune app and the analysed installer are the same software."""
    if _architecture_differs(app, analysis):
        return False
    app_code = _upgrade_code((app.get("msiInformation") or {}).get("upgradeCode"))
    new_code = _upgrade_code((analysis.get("msi") or {}).get("upgrade_code"))
    if app_code and new_code:
        return app_code == new_code
    key = software_key(app.get("displayName") or "")
    if not key or key != software_key(appmodel.default_name(analysis)):
        return False
    return _same_publisher(app, analysis)


def _same_publisher(app: dict, analysis: dict) -> bool:
    """Publishers agree, or one of them is not given."""
    app_publisher = (app.get("publisher") or "").strip().casefold()
    new_publisher = (analysis.get("publisher") or "").strip().casefold()
    return not (app_publisher and new_publisher) or app_publisher == new_publisher


def _is_superseded(relationships: list[dict]) -> bool:
    return any(
        r.get("@odata.type") == appmodel.SUPERSEDENCE and r.get("targetType") == "parent"
        for r in relationships
    )


def _newest_first(apps: list[dict]) -> list[dict]:
    """Newest version first; versions that cannot be compared go last."""

    def compare(a: dict, b: dict) -> int:
        order = compare_versions(appmodel.app_version(b), appmodel.app_version(a))
        return order or 0

    comparable = [a for a in apps if _numeric_parts(appmodel.app_version(a)) is not None]
    others = [a for a in apps if _numeric_parts(appmodel.app_version(a)) is None]
    return sorted(comparable, key=cmp_to_key(compare)) + others


def _usable_id(app: dict) -> bool:
    try:
        inventory.safe_id(app.get("id") or "")
    except ValueError:
        return False
    return True


def find(graph: Graph, analysis: dict) -> dict:
    """Intune apps of the same software, newest of each supersedence chain.

    "candidates" are older (or not comparable) and could be superseded; "already" are equal or
    newer. "chosen" is the id to preselect: the only candidate, and only when it is surely older
    and its publisher agrees (an upgrade code is chosen by whoever builds the MSI: it matches
    the software, but proves nothing alone).
    """
    empty: dict = {"candidates": [], "already": [], "chosen": None}
    try:
        same = [a for a in graph.win32_apps() if same_software(a, analysis) and _usable_id(a)]
        matches = _newest_first(same)[:MAX_MATCHES]
        heads = [a for a in matches if not _is_superseded(graph.relationships(a["id"]))]
    except (GraphError, httpx.HTTPError) as exc:
        log.warning("Could not look for the same software in Intune: %s", exc)
        return empty
    candidates, already, preselectable = [], [], []
    for app in heads:
        order = compare_versions(analysis.get("version") or "", appmodel.app_version(app))
        if order is None or order > 0:
            candidates.append(appmodel.summarize(app))
            preselectable.append(order is not None and _same_publisher(app, analysis))
        else:
            already.append(appmodel.summarize(app))
    only_one = len(candidates) == 1 and preselectable[0] and not already
    chosen = candidates[0]["id"] if only_one else None
    return {"candidates": candidates, "already": already, "chosen": chosen}
