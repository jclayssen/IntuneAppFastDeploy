"""Decide whether an Intune app is the same software as an analysed installer.

Pure functions: no Graph call, no state. The name comparison ignores dotted version numbers, so
"7-Zip 23.01 (x64 edition)" and "7-Zip 24.08 (x64 edition)" are the same software.
"""

from __future__ import annotations

import logging
import re

import httpx

from . import appmodel
from .appmodel import default_name
from .graph import Graph, GraphError

log = logging.getLogger("iafd.sameapp")

MAX_MATCHES = 10  # matches whose relationships are read; the others are ignored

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


def _is_superseded(relationships: list[dict]) -> bool:
    return any(
        r.get("@odata.type") == appmodel.SUPERSEDENCE and r.get("targetType") == "parent"
        for r in relationships
    )


def find(graph: Graph, analysis: dict) -> dict:
    """Intune apps of the same software, newest of each supersedence chain.

    "candidates" are older (or not comparable) and could be superseded; "already" are equal or
    newer. "chosen" is the id to preselect: the only candidate, and only when it is surely older.
    """
    empty: dict = {"candidates": [], "already": [], "chosen": None}
    try:
        matches = [a for a in graph.win32_apps() if same_software(a, analysis)][:MAX_MATCHES]
        heads = [a for a in matches if not _is_superseded(graph.relationships(a["id"]))]
    except (GraphError, httpx.HTTPError) as exc:
        log.warning("Could not look for the same software in Intune: %s", exc)
        return empty
    candidates, already, surely_older = [], [], []
    for app in heads:
        order = compare_versions(analysis.get("version") or "", appmodel.app_version(app))
        if order is None or order > 0:
            candidates.append(appmodel.summarize(app))
            surely_older.append(order is not None)
        else:
            already.append(appmodel.summarize(app))
    chosen = candidates[0]["id"] if len(candidates) == 1 and surely_older[0] else None
    return {"candidates": candidates, "already": already, "chosen": chosen}
