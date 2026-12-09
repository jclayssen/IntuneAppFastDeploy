"""HTTP routes of the **Automations** page.

Reading the page needs only a session: each automation says whether the person's token
can run it (``locked``), and the history lists only the runs of the automations the
person can run. Switching one on or off, changing the daily time and **Run now** first
prove an Intune role with the read that matches the automation (``intunerole``): a token
carries the same consented permissions for every user of the tenant, whatever their
role. **Run now** then starts the automation with the caller's own session, at most once
every few minutes per automation, so that nobody can flood the history.

Two automations may also be run by the timer as the tool itself (``apponly``): switching
one to it, and pausing or resuming the tool, are logged with who did it. The kinds that
delete things are refused whatever the request says.

What is changed here is replayed later with nobody signed in (by the next administrator's
sign-in, or by the tool's own identity): every change also proves a write role
(``write_role``, ``intunerole.require_write_role``), not only a read. **Run now** keeps the
read proof: it runs with the caller's own token, so Intune judges each of its requests.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .apponly import APP_KINDS
from .auth import Session
from .automations import Kind, Registry
from .automationstore import RUNS_LIMIT, AutomationStore, time_zones
from .graph import Graph
from .intunerole import require_intune_role
from .scheduler import Scheduler

log = logging.getLogger("iafd.automations")

RUN_KEYS = ("automation", "actor", "trigger", "started", "ended", "result", "count")
RUN_COOLDOWN = 300.0  # seconds between two Run now of one automation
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
    write_role: Callable[[Session, str], Session],
) -> None:
    def kind_of(automation_id: str) -> Kind:
        kind = registry.get(automation_id)
        if kind is None:
            raise HTTPException(404, {"code": "error.automation_not_found", "detail": ""})
        return kind

    last_runs: dict[str, float] = {}
    runs_lock = threading.Lock()

    def claim_run(kind: Kind) -> None:
        """Refuse a second Run now of one automation within ``RUN_COOLDOWN``."""
        now = time.monotonic()
        with runs_lock:
            last = last_runs.get(kind.id)
            if last is not None and now - last < RUN_COOLDOWN:
                raise HTTPException(429, {"code": "error.automation_too_soon", "detail": ""})
            last_runs[kind.id] = now

    def release_run(kind: Kind) -> None:
        with runs_lock:
            last_runs.pop(kind.id, None)

    def app_only_for(session: Session) -> dict:
        """The identity in full (registration, certificate, who paused it) for a person
        Intune gives a role; its state only for anyone else."""
        state = registry.app_only_state()
        try:
            require_intune_role(session, make_graph, "apps")
        except HTTPException:
            return {"state": state["state"], "paused": state["paused"], "limited": True}
        return state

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
            "time_zones": sorted(time_zones()),
            "app_only": app_only_for(session),
        }

    @app.get("/api/automations/runs")
    def automation_runs(request: Request, limit: int = 50) -> dict:
        session = current(request)
        limit = min(max(limit, 1), RUNS_LIMIT)
        rows = registry.describe(session.permissions, time.time())
        visible = {row["id"] for row in rows if not row["locked"]}
        runs = [
            {key: run.get(key) for key in RUN_KEYS}
            for run in store.runs(RUNS_LIMIT)
            if run.get("automation") in visible
        ]
        return {"runs": runs[:limit]}

    # Declared before ``/{automation_id}``: "settings" is not an automation.
    @app.put("/api/automations/settings")
    def automation_settings(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        session = write_role(current(request), "apps")
        saved = store.update_settings(body, session.login, _now_iso())
        return {"settings": saved, "scheduler": scheduler_state()}

    @app.put("/api/automations/app-only")
    def app_only_pause(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        session = current(request)
        paused = body.get("paused") if isinstance(body, dict) else None
        if not isinstance(paused, bool) or set(body) != {"paused"}:
            raise HTTPException(400, {"code": "error.automation_bad_setting", "detail": ""})
        write_role(session, "apps")
        store.set_app_only_paused(paused, session.login, _now_iso())
        log.warning(
            "The tool's own identity %s by %s", "paused" if paused else "resumed", session.login
        )
        return {"app_only": registry.app_only_state()}

    def switch_execution(session: Session, kind: Kind, execution: object) -> None:
        if execution not in ("delegated", "app"):
            raise HTTPException(400, {"code": "error.automation_bad_setting", "detail": ""})
        if kind.id not in APP_KINDS:
            raise HTTPException(400, {"code": "error.app_only_not_allowed", "detail": ""})
        allowed(session, kind.feature)
        write_role(session, kind.proof)
        if execution == "app":
            state = registry.app_only_state()["state"]
            if state in ("not_configured", "same_registration"):
                raise HTTPException(409, {"code": f"error.app_only_{state}", "detail": ""})
        store.set_execution(kind.id, str(execution), session.login, _now_iso())
        log.warning("Automation %s set to run as %s by %s", kind.id, execution, session.login)

    def switch_enabled(session: Session, kind: Kind, enabled: object) -> None:
        if not isinstance(enabled, bool):
            raise HTTPException(400, {"code": "error.automation_bad_setting", "detail": ""})
        write_role(session, kind.proof)
        store.set_enabled(kind.id, enabled, session.login, _now_iso())
        # A check switched off stops without a word otherwise: the log keeps who did it.
        log.warning(
            "Automation %s switched %s by %s", kind.id, "on" if enabled else "off", session.login
        )

    @app.put("/api/automations/{automation_id}")
    def automation_switch(
        request: Request,
        automation_id: str,
        body: dict = Body(...),  # noqa: B008
    ) -> dict:
        """One change at a time: ``{"enabled": bool}`` or ``{"execution": "app"}``."""
        session = current(request)
        kind = kind_of(automation_id)
        if not isinstance(body, dict) or len(body) != 1:
            raise HTTPException(400, {"code": "error.automation_bad_setting", "detail": ""})
        if "execution" in body:
            switch_execution(session, kind, body["execution"])
        elif "enabled" in body:
            switch_enabled(session, kind, body["enabled"])
        else:
            raise HTTPException(400, {"code": "error.automation_bad_setting", "detail": ""})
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
        require_intune_role(session, make_graph, kind.proof)
        claim_run(kind)
        outcome = kind.check.run_now(session)
        if outcome != "started":
            release_run(kind)
        if outcome in REFUSED:
            status, code = REFUSED[outcome]
            raise HTTPException(status, {"code": code, "detail": ""})
        return JSONResponse({"status": outcome}, status_code=202)
