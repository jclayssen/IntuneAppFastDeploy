"""The Windows versions sub-tab: the Windows Update status reports, its page and CSV export.

Both routes need the ``windows_versions`` section and never write to Intune. The catalog and
the inventory come from the same session cache as the Windows build sub-tab; the status
reports are kept the same few minutes.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import Response

from . import csvexport, healthscripts, sessioncache, windowsversions
from .auth import Session
from .config import missing_permissions
from .graph import Graph, GraphError
from .scripttemplates import WINDOWS_UPDATE_COLLECTOR
from .store import WindowsBuildStore
from .updatesweb import with_graph
from .windowsbuildweb import CATALOG_KEY, DEVICES_KEY
from .winget import embedded_config

log = logging.getLogger("iafd.windowsversions")

REPORTS_KEY = "windows_versions:reports"
LOCALES = Path(__file__).parent / "locales"
# Text key of each code the page translates (the same as windowsversionsparts.js).
STATE_TEXTS = {
    "out_of_support": "winver.state_out_of_support",
    "behind": "winver.state_behind",
    "unknown": "winver.state_unknown",
    "up_to_date": "winver.state_up_to_date",
}
REASON_TEXTS = {
    "not_reported": "winver.reason_not_reported",
    "no_revision": "winver.reason_no_revision",
    "catalog_unavailable": "winver.reason_catalog_unavailable",
    "build_not_in_catalog": "winver.reason_build_not_in_catalog",
    "older_than_catalog": "winver.reason_older_than_catalog",
    "revision_not_in_catalog": "winver.reason_revision_not_in_catalog",
}
SEVERITY_TEXTS = {
    "low": "winver.severity_low",
    "moderate": "winver.severity_moderate",
    "important": "winver.severity_important",
    "critical": "winver.severity_critical",
}
# Header key of each column of the export, in the order of the cells of ``_csv_row``.
CSV_COLUMNS = (
    "winver.csv_device",
    "winver.csv_user",
    "winver.csv_email",
    "winver.csv_version",
    "winver.csv_build",
    "winver.csv_os_version",
    "winver.csv_state",
    "winver.csv_reason",
    "winver.csv_patch_month",
    "winver.csv_patch_kb",
    "winver.csv_behind",
    "winver.csv_oldest_missing",
    "winver.csv_exploited",
    "winver.csv_severity",
    "winver.csv_end_of_support",
    "winver.csv_last_sync",
    "winver.csv_not_syncing",
    "winver.csv_hotpatch",
    "winver.csv_vbs",
    "winver.csv_reboot_pending",
    "winver.csv_service",
    "winver.csv_service_start",
    "winver.csv_last_result",
    "winver.csv_last_kb",
    "winver.csv_last_update_month",
    "winver.csv_days_since_update",
    "winver.csv_report_date",
    "winver.csv_edition",
    "winver.csv_portal",
)


def is_status_script(script: dict) -> bool:
    """Whether the script is a rendered Windows Update status model."""
    config = embedded_config(healthscripts.decode(script.get("detectionScriptContent")))
    return bool(config) and config.get("collector") == WINDOWS_UPDATE_COLLECTOR


def _status_script_ids(graph: Graph) -> list[str]:
    """Ids of the status scripts (the list may leave the content out: see ``full_script``)."""
    ids = []
    for listed in graph.health_scripts():
        full = healthscripts.full_script(graph, listed)
        if full and is_status_script(full[1]):
            ids.append(full[0])
    return ids


def status_reports(graph: Graph, now: datetime) -> dict[str, dict]:
    """Managed-device id -> its parsed report; the newest ``reported_at`` wins across scripts
    (the first found on a tie). A GraphError propagates: no silent partial data."""
    reports: dict[str, dict] = {}
    for script_id in _status_script_ids(graph):
        for state in graph.health_script_states(script_id):
            found = _report_of(state, now)
            if found is None:
                continue
            device_id, parsed = found
            kept = reports.get(device_id)
            if kept is None or parsed["reported_at"] > kept["reported_at"]:
                reports[device_id] = parsed
    return reports


def _report_of(state: object, now: datetime) -> tuple[str, dict] | None:
    """The device and parsed report of one run state; None when it holds no report. A state
    of an unexpected shape leaves out its own device, not the page of every device."""
    try:
        row = healthscripts.device_row(state)
        parsed = windowsversions.parse_report(row["output"], row["updated"], now)
    except (AttributeError, TypeError, ValueError) as exc:
        log.warning("a Windows Update status was left out: %s", type(exc).__name__)
        return None
    if parsed is None or not isinstance(row["device_id"], str) or not row["device_id"]:
        return None
    return row["device_id"], parsed


# ------------------------------------------------------------------------------ the export


def _bad_export() -> HTTPException:
    return HTTPException(400, {"code": "error.windows_versions_bad_export", "detail": ""})


def _export_ids(body: object) -> list[str]:
    """The ids asked for: a list of at most as many as the Scripts export holds rows."""
    ids = body.get("device_ids") if isinstance(body, dict) else None
    if not isinstance(ids, list) or len(ids) > csvexport.MAX_ROWS:
        raise _bad_export()
    if not all(isinstance(item, str) for item in ids):
        raise _bad_export()
    return ids


def _labels(body: dict, default_language: str) -> dict:
    """The texts of the locale asked for, when it is the stem of a file of the tool."""
    asked = body.get("language")
    known = {path.stem: path for path in LOCALES.glob("*.json")}
    path = known.get(asked) if isinstance(asked, str) else None
    path = path or known.get(default_language) or known.get("en")
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path else {}
    except (OSError, ValueError):
        return {}


def _yes_no(value: object, texts: dict) -> str:
    """A flag as the page shows it: Yes, No, or nothing when unknown."""
    if not isinstance(value, bool):
        return ""
    return texts.get("winver.yes" if value else "winver.no", str(value))


def _label(texts: dict, keys: dict[str, str], value: str) -> str:
    """The text the page shows for a code of the server; a code it does not know as it came."""
    return texts.get(keys[value], value) if value in keys else value


def _group_label(group: str, texts: dict) -> str:
    """The version group as the page names it: "Windows 11 24H2", "Windows Server"..."""
    if group == windowsversions.NOT_REPORTED:
        return texts.get("winver.group_not_reported", group)
    return group


def _report_cells(report: dict, texts: dict) -> list[object]:
    """What the Windows Update status report adds, from restart pending to the report date."""
    return [
        _yes_no(report.get("reboot_pending"), texts),
        report.get("service_status"),
        report.get("service_start"),
        report.get("last_result"),
        report.get("last_kb"),
        report.get("last_update_month"),
        report.get("days_since"),
        report.get("reported_at"),
    ]


def _csv_row(row: dict, texts: dict) -> list[object]:
    """One device, its cells in the order of CSV_COLUMNS, codes in the export's language."""
    patch = row["patch"] or {}
    return [
        row["name"],
        row["user_name"],
        row["email"],
        _group_label(row["group"], texts),
        row["build"],
        row["os_version"],
        _label(texts, STATE_TEXTS, row["state"]),
        _label(texts, REASON_TEXTS, row["reason"]),
        patch.get("month"),
        patch.get("kb"),
        row["behind"],
        row["oldest_missing"],
        " ".join(row["exploited"]),
        _label(texts, SEVERITY_TEXTS, row["severity"]),
        row["end_of_support"],
        row["last_sync"],
        _yes_no(row["not_syncing"], texts),
        _yes_no(row["hotpatch"], texts),
        _yes_no((row["report"] or {}).get("vbs"), texts),
        *_report_cells(row["report"] or {}, texts),
        row["edition"],
        row["portal_url"],
    ]


def _csv_text(rows: list[dict], texts: dict, sep: object) -> str:
    """The export: the headers, then one line per device, split as the Scripts export."""
    header = [texts.get(key, key) for key in CSV_COLUMNS]
    return csvexport.text([header, *(_csv_row(row, texts) for row in rows)], sep)


# ------------------------------------------------------------------------------ the page


def _reports(
    session: Session, graph: Graph, refresh: bool, now: datetime
) -> tuple[dict, dict, float | None]:
    """The reports, ``{"allowed", "found", "error"}`` and when they were read; no script call
    without the scripts permission."""
    if missing_permissions("scripts", session.permissions):
        return {}, {"allowed": False, "found": 0, "error": False}, None
    try:
        entry = sessioncache.cached(
            session, REPORTS_KEY, refresh, lambda: status_reports(graph, now)
        )
    except GraphError as exc:
        log.warning("the Windows Update status reports could not be read: %s", exc)
        return {}, {"allowed": True, "found": 0, "error": True}, None
    scripts = {"allowed": True, "found": len(entry["items"]), "error": False}
    return entry["items"], scripts, entry["at"]


def _catalog(session: Session, graph: Graph, refresh: bool) -> dict:
    """The cached catalog entry; ``items`` is None when it cannot be read."""
    try:
        return sessioncache.cached(session, CATALOG_KEY, refresh, graph.windows_update_catalog)
    except GraphError as exc:
        log.warning("the Windows update catalog could not be read: %s", exc)
        return {"at": datetime.now(UTC).timestamp(), "items": None}


def _fleet(session: Session, graph: Graph, refresh: bool, lag_days: int) -> dict:
    now = datetime.now(UTC)
    catalog = _catalog(session, graph, refresh)
    devices = sessioncache.cached(session, DEVICES_KEY, refresh, graph.managed_devices)
    reports, scripts, reports_at = _reports(session, graph, refresh, now)
    read = windowsversions.read_catalog(catalog["items"])
    oldest = min(at for at in (catalog["at"], devices["at"], reports_at) if at is not None)
    return {
        "fetched_at": datetime.fromtimestamp(oldest, UTC).isoformat(),
        "lag_days": lag_days,
        "catalog_available": read.available,
        "scripts": scripts,
        **windowsversions.fleet(devices["items"], read, reports, lag_days, now),
    }


def register(
    app: FastAPI,
    current: Callable[[Request], Session],
    allowed: Callable[[Session, str], Session],
    identifier: Callable[[str], str],
    make_graph: Callable[[Session], Graph],
    store: WindowsBuildStore,
    default_language: str = "en",
) -> None:
    def session_of(request: Request) -> Session:
        return allowed(current(request), "windows_versions")

    def page(session: Session, refresh: bool) -> dict:
        lag_days = store.settings()["lag_days"]
        return with_graph(
            make_graph, session, lambda graph: _fleet(session, graph, refresh, lag_days)
        )

    @app.get("/api/windows-versions")
    def windows_versions(request: Request, refresh: bool = False) -> dict:
        return page(session_of(request), refresh)

    @app.post("/api/windows-versions/export")
    def windows_versions_export(request: Request, body: dict = Body(...)) -> Response:  # noqa: B008
        session = session_of(request)
        ids = _export_ids(body)
        by_id = {row["id"]: row for row in page(session, False)["devices"]}
        rows = [by_id[item] for item in ids if item in by_id]
        text = _csv_text(rows, _labels(body, default_language), body.get("sep"))
        return Response(
            text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="windows-versions.csv"'},
        )
