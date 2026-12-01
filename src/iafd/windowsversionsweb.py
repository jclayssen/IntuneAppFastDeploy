"""Loading for the Windows versions sub-tab: the Windows Update status reports.

The routes are added by ``register`` (a later task); this module only reads Graph.
"""

from __future__ import annotations

from datetime import datetime

from . import healthscripts, inventory, windowsversions
from .graph import Graph
from .scripttemplates import WINDOWS_UPDATE_COLLECTOR
from .winget import embedded_config


def is_status_script(script: dict) -> bool:
    """Whether the script is a rendered Windows Update status model."""
    config = embedded_config(healthscripts.decode(script.get("detectionScriptContent")))
    return bool(config) and config.get("collector") == WINDOWS_UPDATE_COLLECTOR


def _status_script_ids(graph: Graph) -> list[str]:
    """Ids of the status scripts. The list may leave the content out (or give it empty):
    the script is then read on its own. Scripts with an invalid id are skipped."""
    ids = []
    for script in graph.health_scripts():
        try:
            script_id = inventory.safe_id(script.get("id", ""))
        except ValueError:
            continue
        if not script.get("detectionScriptContent"):
            script = graph.health_script(script_id)
        if is_status_script(script):
            ids.append(script_id)
    return ids


def status_reports(graph: Graph, now: datetime) -> dict[str, dict]:
    """Managed-device id -> its parsed report; the newest ``reported_at`` wins across scripts
    (the first found on a tie). A GraphError propagates: no silent partial data."""
    reports: dict[str, dict] = {}
    for script_id in _status_script_ids(graph):
        for state in graph.health_script_states(script_id):
            row = healthscripts.device_row(state)
            parsed = windowsversions.parse_report(row["output"], row["updated"], now)
            if parsed is None:
                continue
            kept = reports.get(row["device_id"])
            if kept is None or parsed["reported_at"] > kept["reported_at"]:
                reports[row["device_id"]] = parsed
    return reports
