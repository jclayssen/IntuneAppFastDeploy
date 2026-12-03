"""HTTP routes of the **Automations** page.

Reading the page needs only a session: each automation says whether the person's token
can run it (``locked``). Switching one on or off and changing the daily time write only
the local store, so they first prove an Intune role (``intunerole``), as the other local
settings do. **Run now** starts the automation with the caller's own session; Intune
checks their role on each call it makes.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .auth import Session
from .automations import Kind, Registry
from .automationstore import RUNS_LIMIT, AutomationStore
from .graph import Graph
from .intunerole import require_intune_role
from .scheduler import Scheduler

RUN_KEYS = ("automation", "actor", "trigger", "started", "ended", "result", "count")
REFUSED = {
    "running": (409, "error.automation_running"),
    "disabled": (409, "error.automation_disabled"),
}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def register(
    app: FastAPI,
    current: Callable[[Request], Session],
    allowed: Callable[[Session, str], Session],
    make_graph: Callable[[Session], Graph],
    registry: Registry,
    store: AutomationStore,
    scheduler: Scheduler,
) -> None:
    def kind_of(automation_id: str) -> Kind:
        kind = registry.get(automation_id)
        if kind is None:
            raise HTTPException(404, {"code": "error.automation_not_found", "detail": ""})
        return kind

    def scheduler_state() -> dict:
        return {
            "active": scheduler.active,
            "next_pass": scheduler.next_pass(time.time()) if scheduler.active else None,
            "last_pass_day": store.last_pass_day(),
        }

    @app.get("/api/automations")
    def automations(request: Request) -> dict:
        session = current(request)
        return {
            "settings": store.settings(),
            "scheduler": scheduler_state(),
            "automations": registry.describe(session.permissions, time.time()),
        }

    @app.get("/api/automations/runs")
    def automation_runs(request: Request, limit: int = 50) -> dict:
        current(request)
        limit = min(max(limit, 1), RUNS_LIMIT)
        runs = [{key: run.get(key) for key in RUN_KEYS} for run in store.runs(limit)]
        return {"runs": runs}

    # Declared before ``/{automation_id}``: "settings" is not an automation.
    @app.put("/api/automations/settings")
    def automation_settings(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        session = require_intune_role(current(request), make_graph, "apps")
        saved = store.update_settings(body, session.login, _now_iso())
        return {"settings": saved, "scheduler": scheduler_state()}

    @app.put("/api/automations/{automation_id}")
    def automation_switch(
        request: Request,
        automation_id: str,
        body: dict = Body(...),  # noqa: B008
    ) -> dict:
        session = current(request)
        kind = kind_of(automation_id)
        enabled = body.get("enabled") if isinstance(body, dict) else None
        if not isinstance(enabled, bool) or set(body) != {"enabled"}:
            raise HTTPException(400, {"code": "error.automation_bad_setting", "detail": ""})
        require_intune_role(session, make_graph, "apps")
        store.set_enabled(kind.id, enabled, session.login, _now_iso())
        (row,) = (
            row
            for row in registry.describe(session.permissions, time.time())
            if row["id"] == kind.id
        )
        return {"automation": row}

    @app.post("/api/automations/{automation_id}/run")
    def automation_run(request: Request, automation_id: str) -> JSONResponse:
        session = current(request)
        kind = kind_of(automation_id)
        allowed(session, kind.feature)  # the same refusal as the section's own routes
        outcome = kind.check.run_now(session)
        if outcome in REFUSED:
            status, code = REFUSED[outcome]
            raise HTTPException(status, {"code": code, "detail": ""})
        return JSONResponse({"status": outcome}, status_code=202)
