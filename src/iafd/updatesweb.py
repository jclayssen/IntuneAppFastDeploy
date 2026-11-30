"""HTTP routes of the Updates section: pending winget updates, as the collectors report them.

Two detection scripts (machine scope as SYSTEM, user scope as the person) print the updates
their device could install. This section reads their results (permissions of ``scripts`` and
``device_inventory``) and, with ``scripts_write``, creates the collectors that are missing.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Body, FastAPI, HTTPException, Request

from . import healthscripts, inventory, scripttemplates, sessioncache, winget
from .auth import Session
from .config import missing_permissions
from .graph import Graph, GraphError
from .scriptsweb import SUMMARY_WORKERS
from .store import UpdateStore

log = logging.getLogger("iafd.updates")

CACHE_KEY = "updates"
SCRIPTS_KEY = "scripts"
NAME = "IntuneAppFastDeploy - winget updates ({scope})"
DESCRIPTION = (
    "Lists the winget updates that are pending on the device; read by IntuneAppFastDeploy."
)
PUBLISHER = "IntuneAppFastDeploy"
RUN_AS = {"machine": "system", "user": "user"}
# One setup at a time, whoever asks: two clicks must not create two collectors.
SETUP_LOCK = threading.Lock()


def _bad_id() -> HTTPException:
    return HTTPException(400, {"code": "error.updates_bad_id", "detail": ""})


def _collector_of(graph: Graph, script: dict) -> dict | None:
    """The collector a listed script is, with its (valid) id.

    The list may leave the script content out, or give it as null or empty: the script is
    then read on its own, otherwise every collector would be missed (and set up again).
    Raises GraphError when that read fails.
    """
    try:
        script_id = inventory.safe_id(script.get("id", ""))
    except ValueError:
        return None
    if not script.get("detectionScriptContent"):
        script = graph.health_script(script_id)
    info = winget.collector(script)
    return {**info, "id": script_id} if info else None


def _named_scope(script: dict) -> str | None:
    """The scope whose collector name the script has, or None."""
    name = script.get("displayName")
    return next((s for s in winget.SCOPES if NAME.format(scope=s) == name), None)


def _assigned(graph: Graph, script_id: str) -> bool | None:
    """Whether the collector has an assignment; None when they could not be read."""
    try:
        return bool(graph.health_script_assignments(script_id))
    except GraphError as exc:
        log.warning("assignments of collector %s not read: %s", script_id, exc)
        return None


def load(graph: Graph) -> dict:
    """Read every collector with its device states and assignments, then aggregate."""
    return _load(graph, graph.health_scripts())


@dataclass(frozen=True)
class _Skipped:
    """A script skipped because it could not be read, with its scope when known."""

    scope: str | None


def _load(graph: Graph, scripts: list[dict]) -> dict:
    """Aggregate the collectors. One that cannot be read (the script or its states) is
    skipped, so the others still answer; its scope is listed as unreadable, not missing,
    so the panel does not offer to set up a collector that exists."""

    def listed_one(script: dict) -> dict | _Skipped | None:
        try:
            return _collector_of(graph, script)
        except GraphError as exc:
            log.warning("script %s not read: %s", script.get("id"), exc)
            return _Skipped(_named_scope(script))

    def read(info: dict) -> tuple[dict, list[dict]] | _Skipped:
        try:
            states = graph.health_script_states(info["id"])
        except GraphError as exc:
            log.warning("states of collector %s not read: %s", info["id"], exc)
            return _Skipped(info["scope"])
        rows = [healthscripts.device_row(s) for s in states]
        return {**info, "assigned": _assigned(graph, info["id"])}, rows

    with ThreadPoolExecutor(SUMMARY_WORKERS) as pool:
        listed = list(pool.map(listed_one, scripts))
        infos = [item for item in listed if isinstance(item, dict)]
        read_all = list(pool.map(read, infos))
    results = [item for item in read_all if isinstance(item, tuple)]
    skipped = [item.scope for item in listed + read_all if isinstance(item, _Skipped)]
    found = winget.aggregate(results, datetime.now(UTC))
    health = found["health"]
    health["unreadable"] = [scope for scope in winget.SCOPES if scope in skipped]
    health["unreadable_scripts"] = skipped.count(None)
    # A scope whose only collector is misconfigured is shown as such, not created again;
    # nor is one whose collector could not be read.
    present = {info["scope"] for info, _ in results} | set(skipped)
    health["missing"] = [scope for scope in winget.SCOPES if scope not in present]
    return found


def with_graph(make_graph: Callable[[Session], Graph], session: Session, work: Callable):
    """Run ``work`` with a Graph client of the session, closed afterwards."""
    graph = make_graph(session)
    try:
        return work(graph)
    finally:
        graph.close()


def entry_of(
    session: Session, make_graph: Callable[[Session], Graph], refresh: bool = False
) -> dict:
    """The cached aggregate of the session ``{"at", "items"}``, read again when asked or old."""
    return sessioncache.cached(
        session, CACHE_KEY, refresh, lambda: with_graph(make_graph, session, load)
    )


def _with_rules(packages: list[dict], rules: UpdateStore) -> list[dict]:
    """Copies of the packages, each with the id of its active rule (or None).

    The store is read once; package ids compare case-insensitively, as in ``active_for``.
    """
    active = {
        (str(rule.get("package_id", "")).casefold(), rule.get("scope")): rule["id"]
        for rule in rules.all()
    }
    return [
        {**found, "rule": active.get((found["id"].casefold(), found["scope"]))}
        for found in packages
    ]


def register(
    app: FastAPI,
    current: Callable[[Request], Session],
    allowed: Callable[[Session, str], Session],
    identifier: Callable[[str], str],
    make_graph: Callable[[Session], Graph],
    rules: UpdateStore,
) -> None:
    @app.get("/api/updates")
    def updates_list(request: Request, refresh: bool = False) -> dict:
        session = allowed(current(request), "updates")
        entry = entry_of(session, make_graph, refresh)
        # Copies: the cached packages stay as the collectors reported them.
        packages = _with_rules(entry["items"]["packages"], rules)
        return {
            "fetched_at": entry["at"],
            "health": entry["items"]["health"],
            "packages": packages,
            "can_setup": not missing_permissions("scripts_write", session.permissions),
            "can_push": not missing_permissions("device_groups", session.permissions),
        }

    @app.get("/api/updates/devices")
    def updates_devices(request: Request, scope: str = "", id: str = "") -> dict:  # noqa: A002
        session = allowed(current(request), "updates")
        if scope not in winget.SCOPES:
            raise _bad_id()
        try:
            package_id = winget.package_id(id)
        except ValueError as exc:
            raise _bad_id() from exc
        devices = entry_of(session, make_graph)["items"]["devices"].get(
            f"{scope}|{package_id.casefold()}"
        )
        if devices is None:
            raise HTTPException(400, {"code": "error.updates_unknown_package", "detail": ""})
        return {"devices": devices}

    def collector_body(scope: str) -> dict:
        clean = {
            "name": NAME.format(scope=scope),
            "description": DESCRIPTION,
            "publisher": PUBLISHER,
            "detection": scripttemplates.render(winget.COLLECTOR, {"scope": scope}),
            "remediation": "",
            "run_as": RUN_AS[scope],
            "run_32bit": False,
            "signature_check": False,
        }
        return healthscripts.script_body(clean)

    @app.post("/api/updates/collectors")
    def updates_collectors(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        session = allowed(current(request), "scripts_write")
        allowed(session, "updates")
        time = str(body.get("time") or "")
        if not healthscripts.TIME.fullmatch(time):
            raise healthscripts.FormError("error.script_bad_time")
        schedule = {"type": "daily", "interval": 1, "time": time}
        targets = body.get("targets") or []
        if not isinstance(targets, list) or not targets:
            raise healthscripts.FormError("error.script_bad_targets")
        assignments = healthscripts.assignments_body(
            [{**t, "schedule": schedule} if isinstance(t, dict) else t for t in targets], False
        )

        def work(graph: Graph) -> dict:
            with SETUP_LOCK:
                return setup(graph)

        def setup(graph: Graph) -> dict:
            scripts = graph.health_scripts()
            missing = _load(graph, scripts)["health"]["missing"]
            # A script that already has the collector's name is not made twice, even when it
            # was not recognised as a collector (its content changed, or could not be read).
            names = {script.get("displayName") for script in scripts}
            for scope in [s for s in missing if NAME.format(scope=s) in names]:
                log.warning("a script named %r exists: not created again", NAME.format(scope=scope))
            missing = [s for s in missing if NAME.format(scope=s) not in names]
            done = {"created": [], "existing": [s for s in winget.SCOPES if s not in missing]}
            assigned = True
            for scope in missing:
                created = graph.create_health_script(collector_body(scope))
                done["created"].append(scope)
                script_id = inventory.safe_id(created.get("id", ""))
                if not assignments:
                    continue
                try:
                    graph.assign_health_script(script_id, assignments)
                except GraphError as exc:
                    # The script exists: say so, so that a second click makes no duplicate.
                    log.warning("assignment of collector %s refused: %s", script_id, exc)
                    assigned = False
            return {**done, "assigned": assigned}

        try:
            return with_graph(make_graph, session, work)
        finally:
            session.data.pop(CACHE_KEY, None)
            session.data.pop(SCRIPTS_KEY, None)
