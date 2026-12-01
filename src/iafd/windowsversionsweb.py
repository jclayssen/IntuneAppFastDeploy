"""The Windows versions sub-tab: the Windows Update status reports, its page and CSV export.

Both routes need the ``windows_versions`` section and never write to Intune. The catalog and
the inventory come from the same session cache as the Windows build sub-tab; the status
reports are kept the same few minutes.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import Response

from . import healthscripts, sessioncache, windowsversions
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
MAX_EXPORT_IDS = 5000
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
# Header key of each column of the export.
CSV_COLUMNS = (
    "winver.csv_device",
    "winver.csv_user",
    "winver.csv_email",
    "winver.csv_version",
    "winver.csv_build",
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
    "winver.csv_hotpatch",
    "winver.csv_reboot_pending",
    "winver.csv_service",
    "winver.csv_last_result",
    "winver.csv_last_kb",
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
            row = healthscripts.device_row(state)
            parsed = windowsversions.parse_report(row["output"], row["updated"], now)
            if parsed is None:
                continue
            kept = reports.get(row["device_id"])
            if kept is None or parsed["reported_at"] > kept["reported_at"]:
                reports[row["device_id"]] = parsed
    return reports


# ------------------------------------------------------------------------------ the export


def csv_cell(value: object) -> str:
    """Text safe to open in a spreadsheet: what would run as a formula gets a leading ``'``."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(FORMULA_STARTS) else text


def _bad_export() -> HTTPException:
    return HTTPException(400, {"code": "error.windows_versions_bad_export", "detail": ""})


def _export_ids(body: object) -> list[str]:
    ids = body.get("device_ids") if isinstance(body, dict) else None
    if not isinstance(ids, list) or len(ids) > MAX_EXPORT_IDS:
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
    if value is None:
        return ""
    return texts.get("winver.csv_yes" if value else "winver.csv_no", str(value))


def _csv_row(row: dict, texts: dict) -> list[object]:
    report = row["report"] or {}
    patch = row["patch"] or {}
    return [
        row["name"],
        row["user_name"],
        row["email"],
        row["version"],
        row["build"],
        row["state"],
        row["reason"],
        patch.get("month"),
        patch.get("kb"),
        row["behind"],
        row["oldest_missing"],
        " ".join(row["exploited"]),
        row["severity"],
        row["end_of_support"],
        row["last_sync"],
        _yes_no(row["hotpatch"], texts),
        _yes_no(report.get("reboot_pending"), texts),
        report.get("service_status"),
        report.get("last_result"),
        report.get("last_kb"),
        report.get("reported_at"),
        row["edition"],
        row["portal_url"],
    ]


def _csv_text(rows: list[dict], texts: dict) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([csv_cell(texts.get(key, key)) for key in CSV_COLUMNS])
    for row in rows:
        writer.writerow([csv_cell(value) for value in _csv_row(row, texts)])
    return out.getvalue()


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
        text = _csv_text(rows, _labels(body, default_language))
        return Response(
            "﻿" + text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="windows-versions.csv"'},
        )
