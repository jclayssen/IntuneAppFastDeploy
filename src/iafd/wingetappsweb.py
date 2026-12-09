"""HTTP routes of the winget applications: the list, a deployment from the catalog, and
moving one to the latest version now. Every route that changes something proves an
Intune role first (``intunerole``), like the other publications."""

from __future__ import annotations

import logging
from collections.abc import Callable

from fastapi import Body, FastAPI, HTTPException, Request

from . import inventory, publish, wingetapp, wingetapps
from .auth import Session
from .graph import Graph
from .jobs import Job, JobManager
from .store import RolloutStore
from .wingetapp import WingetAppError

log = logging.getLogger("iafd.winget")


def register(
    app: FastAPI,
    current: Callable[[Request], Session],
    apps_role: Callable[[Session], Session],
    write_role: Callable[[Session], Session],
    make_graph: Callable[[Session], Graph],
    jobs: JobManager,
    rollout: RolloutStore,
    lookup: Callable[[str], dict | None],
    excluded: Callable[[], list[str]] = list,
    exclude: Callable[[str, bool, str], list[str]] | None = None,
) -> None:
    def latest(package_id: str) -> str:
        found = lookup(package_id)
        return str(found["version"]) if found else ""

    @app.get("/api/winget/apps")
    def winget_apps(request: Request) -> dict:
        session = current(request)
        graph = make_graph(session)
        try:
            items = wingetapps.describe(graph, latest)
        finally:
            graph.close()
        left = excluded()
        folded = {item.casefold() for item in left}
        for item in items:
            item["auto"] = item["package_id"].casefold() not in folded
        return {"items": items, "excluded": left}

    @app.post("/api/winget/apps")
    def winget_deploy(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        """Deploy a package of the catalog as a winget application (a job)."""
        session = apps_role(current(request))
        if not isinstance(body, dict):
            raise HTTPException(400, {"code": "error.bad_form", "detail": ""})
        try:
            config = wingetapp.clean_config({**body, "target": ""})
        except WingetAppError as exc:
            raise HTTPException(400, {"code": str(exc), "detail": ""}) from exc
        package = lookup(config["package_id"])
        if package is None:
            raise HTTPException(404, {"code": "error.source_not_found", "detail": ""})
        config = {**config, "package_id": package["id"], "target": package["version"]}
        form = {key: body.get(key) for key in ("pilot", "prod", "notifications", "rollout")}
        form["rollout"] = (
            form["rollout"] if form["rollout"] in ("pilot", "prod", "none") else "none"
        )
        # Refused here, not in the job: a person sees the error at once.
        try:
            config = wingetapp.clean_config(config)
        except WingetAppError as exc:
            raise HTTPException(400, {"code": str(exc), "detail": ""}) from exc
        publish.check_rollout(form, new_app=True)
        name = str(body.get("name") or package["name"])
        job = jobs.create(session.user_id)

        def work(job: Job) -> None:
            graph = make_graph(session)
            try:
                outcome = wingetapps.deploy(
                    graph,
                    rollout,
                    config,
                    name,
                    form,
                    job.work_dir,
                    job.set_step,
                    job.set_progress,
                    saved_by=session.login,
                )
            finally:
                graph.close()
            job.result = {"outcome": {**outcome, "mode": "new"}}

        jobs.run(job, work, final_state="done", busy_state="publishing")
        return job.public()

    @app.put("/api/winget/excluded")
    def winget_excluded(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        """Leave one winget application at its version, or keep it up to date again.

        Only stored here, then applied by the daily check with whoever signs in next, or
        by the tool's own identity: a write role is proven, not only a read one."""
        session = write_role(current(request))
        if not isinstance(body, dict) or not isinstance(body.get("excluded"), bool):
            raise HTTPException(400, {"code": "error.bad_form", "detail": ""})
        left = exclude(str(body.get("package_id") or ""), body["excluded"], session.login)
        log.warning(
            "winget application %s %s the daily update by %s",
            str(body.get("package_id"))[:128],
            "left out of" if body["excluded"] else "put back in",
            session.login,
        )
        return {"excluded": left}

    @app.post("/api/winget/apps/{app_id}/latest")
    def winget_latest(request: Request, app_id: str) -> dict:
        """Move a winget application to the latest version of the catalog, now."""
        session = apps_role(current(request))
        try:
            app_id = inventory.safe_id(app_id)
        except ValueError as exc:
            raise HTTPException(400, {"code": str(exc), "detail": ""}) from exc
        graph = make_graph(session)
        try:
            found = graph.get_app(app_id)
            config = wingetapp.config_of(found) if wingetapp.is_winget_app(found) else None
            if config is None:
                raise HTTPException(404, {"code": "error.winget_app_not_found", "detail": ""})
            version = latest(config["package_id"])
            if not wingetapps.newer(version, config):
                return {"target": config["target"], "changed": False}
            changed = wingetapps.raise_target(graph, found, config, version)
        finally:
            graph.close()
        return {"target": changed["target"], "changed": True}
