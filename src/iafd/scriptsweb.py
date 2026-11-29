"""HTTP routes of the Scripts section: detection and remediation scripts of Intune.

Reading needs ``DeviceManagementScripts.Read.All`` (section ``scripts``); creating,
changing, assigning and deleting need the ReadWrite one (section ``scripts_write``).
"""

from __future__ import annotations

import csv
import io
import logging
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import Response

from . import healthscripts, inventory, scriptoutput, scripttemplates
from .auth import Session
from .config import missing_permissions
from .graph import Graph, GraphError

log = logging.getLogger("iafd.scripts")

CACHE_TTL = 300
KEPT_RESULTS = 5
SUMMARY_WORKERS = 4
MAX_QUERY = 100
MAX_CSV_ROWS = 100_000
SORTABLE = ("device", "user", "detection", "remediation", "updated")
# A spreadsheet runs a cell that starts like a formula: such text is kept as text.
FORMULA = ("=", "+", "-", "@", "\t", "\r")


def csv_cell(value) -> str:
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(FORMULA) else text


def expand(rows: list[dict]) -> list[dict]:
    """One row per element of a list output (a program, a folder...), with its device."""
    result = []
    for row in rows:
        if row["format"] != "list":
            continue
        for number, item in enumerate(row["items"]):
            result.append(
                {**row, "id": f"{row['id']}#{number}", "fields": item, "items": [], "item": True}
            )
    return result


def search(rows: list[dict], query: str) -> list[dict]:
    words = query.casefold().split()
    if not words:
        return rows

    def text(row: dict) -> str:
        parts = [row["device"], row["user"], row["device_id"], *row["fields"].values()]
        if not row.get("item"):
            # One program of a list is found by its own fields, not by its neighbours.
            parts += [row["output"], row["remediation_error"], row["detection_error"]]
        return " ".join(parts).casefold()

    return [row for row in rows if all(word in text(row) for word in words)]


def order(rows: list[dict], sort: str, descending: bool) -> list[dict]:
    if sort.startswith("f:"):
        name = sort[2:]
        key = lambda row: scriptoutput.sort_key(row["fields"].get(name, ""))  # noqa: E731
    elif sort in SORTABLE:
        key = lambda row: scriptoutput.sort_key(row[sort])  # noqa: E731
    else:
        key = lambda row: scriptoutput.sort_key(row["device"] or row["device_id"])  # noqa: E731
    ordered = sorted(rows, key=key, reverse=descending)
    if descending:
        # Empty values stay at the end whichever way the column is sorted.
        ordered = [row for row in ordered if key(row)[0] != 3] + [
            row for row in ordered if key(row)[0] == 3
        ]
    return ordered


def counts(rows: list[dict]) -> dict[str, int]:
    found: dict[str, int] = {}
    for row in rows:
        found[row["detection"]] = found.get(row["detection"], 0) + 1
    return found


def register(
    app: FastAPI,
    current: Callable[[Request], Session],
    allowed: Callable[[Session, str], Session],
    identifier: Callable[[str], str],
    make_graph: Callable[[Session], Graph],
) -> None:
    def reader(request: Request) -> Session:
        return allowed(current(request), "scripts")

    def writer(request: Request) -> Session:
        return allowed(current(request), "scripts_write")

    def with_graph(session: Session, work: Callable[[Graph], object]):
        graph = make_graph(session)
        try:
            return work(graph)
        finally:
            graph.close()

    def cached(session: Session, key: str, refresh: bool, load: Callable[[Graph], list]) -> dict:
        """Results change a few times a day: keep them a few minutes per person."""
        entry = session.data.get(key)
        if refresh or entry is None or time.time() - entry["at"] > CACHE_TTL:
            entry = {"at": time.time(), "items": with_graph(session, load)}
            session.data[key] = entry
        return entry

    def forget(session: Session, script_id: str | None = None) -> None:
        session.data.pop("scripts", None)
        if script_id:
            session.data.pop(f"script:{script_id}", None)

    def results_key(session: Session, script_id: str) -> str:
        """Only the results of the last scripts opened stay in memory."""
        key = f"script:{script_id}"
        kept = [name for name in session.data if name.startswith("script:") and name != key]
        for name in kept[: max(0, len(kept) - (KEPT_RESULTS - 1))]:
            session.data.pop(name, None)
        return key

    def load_scripts(graph: Graph) -> list:
        def complete(script: dict) -> dict | None:
            """The script with its content (which tells its kind) and its run summary."""
            try:
                script_id = inventory.safe_id(script.get("id", ""))
            except ValueError:
                return None
            if "remediationScriptContent" not in script:
                # The list may leave the content out: read the script itself.
                script = graph.health_script(script_id)
            try:
                summary = graph.health_script_summary(script_id)
            except GraphError:
                summary = None  # shown as unknown, never as "no answer yet"
            return healthscripts.summarize(script, summary)

        with ThreadPoolExecutor(SUMMARY_WORKERS) as pool:
            found = [item for item in pool.map(complete, graph.health_scripts()) if item]
        return sorted(found, key=lambda item: item["name"].casefold())

    def results(session: Session, script_id: str, refresh: bool) -> dict:
        return cached(
            session,
            results_key(session, script_id),
            refresh,
            lambda graph: [
                healthscripts.device_row(state) for state in graph.health_script_states(script_id)
            ],
        )

    def chosen_rows(entry: dict, view: str, q: str, sort: str, desc: bool) -> list[dict]:
        rows = expand(entry["items"]) if view == "items" else entry["items"]
        return order(search(rows, q[:MAX_QUERY]), sort[:200], desc)

    def editable(graph: Graph, script_id: str) -> dict:
        script = graph.health_script(script_id)
        if script.get("isGlobalScript"):
            raise HTTPException(400, {"code": "error.script_read_only", "detail": ""})
        return script

    def group_names(session: Session, graph: Graph, assignments: list[dict]) -> list[dict]:
        can_read = not missing_permissions("group_picker", session.permissions)
        described = []
        for item in assignments:
            item = healthscripts.describe_assignment(item)
            item["name"] = ""
            if can_read and item["id"] and healthscripts.GUID.fullmatch(item["id"]):
                try:
                    item["name"] = graph.group_name(item["id"])
                except GraphError:
                    pass
            described.append(item)
        return described

    @app.get("/api/scripts")
    def scripts_list(request: Request, refresh: bool = False) -> dict:
        session = reader(request)
        entry = cached(session, "scripts", refresh, load_scripts)
        return {"scripts": entry["items"], "fetched_at": entry["at"]}

    @app.get("/api/scripts/templates")
    def scripts_templates(request: Request) -> dict:
        reader(request)
        return {"templates": scripttemplates.catalogue()}

    @app.post("/api/scripts/templates/{template_id}")
    def scripts_template(request: Request, template_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        reader(request)
        if template_id not in scripttemplates.TEMPLATES:
            raise HTTPException(404, {"code": "error.template_unknown", "detail": ""})
        return {"script": scripttemplates.render(template_id, body)}

    @app.get("/api/scripts/{script_id}")
    def scripts_detail(request: Request, script_id: str) -> dict:
        session = reader(request)
        script_id = identifier(script_id)

        def work(graph: Graph) -> dict:
            script = graph.health_script(script_id)
            try:
                summary = graph.health_script_summary(script_id)
            except GraphError:
                summary = {}
            described = healthscripts.summarize(script, summary)
            described["detection_script"] = healthscripts.decode(
                script.get("detectionScriptContent")
            )
            described["remediation_script"] = healthscripts.decode(
                script.get("remediationScriptContent")
            )
            assignments = group_names(session, graph, graph.health_script_assignments(script_id))
            return {"script": described, "assignments": assignments}

        return with_graph(session, work)

    @app.get("/api/scripts/{script_id}/results")
    def scripts_results(
        request: Request,
        script_id: str,
        q: str = "",
        page: int = 1,
        view: str = "devices",
        sort: str = "",
        desc: bool = False,
        refresh: bool = False,
    ) -> dict:
        session = reader(request)
        entry = results(session, identifier(script_id), refresh)
        rows = expand(entry["items"]) if view == "items" else entry["items"]
        found = chosen_rows(entry, view, q, sort, desc)
        return {
            **inventory.paginate(found, page),
            "columns": scriptoutput.columns([row["fields"] for row in rows]),
            "counts": counts(entry["items"]),
            "has_items": any(row["format"] == "list" for row in entry["items"]),
            "fetched_at": entry["at"],
        }

    @app.get("/api/scripts/{script_id}/results.csv")
    def scripts_csv(
        request: Request,
        script_id: str,
        q: str = "",
        view: str = "devices",
        sort: str = "",
        desc: bool = False,
        sep: str = ",",
    ) -> Response:
        session = reader(request)
        script_id = identifier(script_id)
        entry = results(session, script_id, False)
        rows = chosen_rows(entry, view, q, sort, desc)[:MAX_CSV_ROWS]
        fields = scriptoutput.columns([row["fields"] for row in rows])
        head = ["device", "user", "device_id", "detection", "remediation", "updated"]
        tail = ["output", "pre_output", "detection_error", "remediation_error", "post_error"]
        buffer = io.StringIO()
        writer_ = csv.writer(buffer, delimiter=";" if sep == ";" else ",", lineterminator="\r\n")
        writer_.writerow([csv_cell(cell) for cell in [*head, *fields, *tail]])
        for row in rows:
            values = [row[key] for key in head]
            values += [row["fields"].get(name, "") for name in fields]
            values += [row[key] for key in tail]
            writer_.writerow([csv_cell(value) for value in values])
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", script_id)[:80]
        return Response(
            # The byte order mark lets Excel read accents correctly.
            ("﻿" + buffer.getvalue()).encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="script-{name}.csv"'},
        )

    @app.post("/api/scripts")
    def scripts_create(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        session = writer(request)
        clean = healthscripts.clean_form(body.get("script") or {})
        assignments = healthscripts.assignments_body(
            body.get("targets") or [], bool(clean["remediation"].strip())
        )

        def work(graph: Graph) -> dict:
            created = graph.create_health_script(healthscripts.script_body(clean))
            script_id = inventory.safe_id(created.get("id", ""))
            if not assignments:
                return {"id": script_id, "assigned": True}
            try:
                graph.assign_health_script(script_id, assignments)
            except GraphError as exc:
                # The script exists: say so, so that a second click makes no duplicate.
                # What Graph answered goes to the server log, not to the browser.
                log.warning("assignment of script %s refused: %s", script_id, exc)
                return {"id": script_id, "assigned": False}
            return {"id": script_id, "assigned": True}

        try:
            return with_graph(session, work)
        finally:
            forget(session)

    @app.patch("/api/scripts/{script_id}")
    def scripts_update(request: Request, script_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        session = writer(request)
        script_id = identifier(script_id)
        clean = healthscripts.clean_form(body)

        def work(graph: Graph) -> dict:
            current = editable(graph, script_id)
            changes = healthscripts.script_patch(current, clean)
            if changes:
                graph.patch_health_script(script_id, changes)
            remediation = bool(clean["remediation"].strip())
            realigned = 0
            if remediation != (healthscripts.kind(current) == "remediation"):
                # Each assignment says whether the remediation runs: it follows the script.
                assignments = graph.health_script_assignments(script_id)
                if assignments:
                    graph.assign_health_script(
                        script_id, healthscripts.with_remediation(assignments, remediation)
                    )
                    realigned = len(assignments)
            return {"changed": sorted(changes), "realigned": realigned}

        try:
            return with_graph(session, work)
        finally:
            forget(session, script_id)

    @app.put("/api/scripts/{script_id}/assignments")
    def scripts_assign(request: Request, script_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        session = writer(request)
        script_id = identifier(script_id)

        def work(graph: Graph) -> dict:
            script = editable(graph, script_id)
            remediation = healthscripts.kind(script) == "remediation"
            assignments = healthscripts.assignments_body(body.get("targets") or [], remediation)
            graph.assign_health_script(script_id, assignments)
            return {"assigned": len(assignments)}

        try:
            return with_graph(session, work)
        finally:
            forget(session, script_id)

    @app.post("/api/scripts/{script_id}/delete")
    def scripts_delete(request: Request, script_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        session = writer(request)
        script_id = identifier(script_id)

        def work(graph: Graph) -> dict:
            script = editable(graph, script_id)
            # Typed confirmation, checked here and not only in the interface.
            typed = str(body.get("confirm") or "").strip()
            if not typed or typed != (script.get("displayName") or "").strip():
                raise HTTPException(400, {"code": "error.script_confirm", "detail": ""})
            graph.delete_health_script(script_id)
            return {"deleted": script_id}

        try:
            return with_graph(session, work)
        finally:
            forget(session, script_id)
