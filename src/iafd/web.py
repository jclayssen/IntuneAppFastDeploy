"""The web server: a small JSON API plus the static single-page interface."""

from __future__ import annotations

import json
import logging
import secrets
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.middleware.body_limit import RequestBodyLimitMiddleware

from . import (
    __version__,
    alertchannels,
    alertsweb,
    appmodel,
    automationsweb,
    intunewin,
    inventory,
    protected,
    publish,
    removal,
    removalsync,
    scriptsweb,
    sessioncache,
    updaterulesweb,
    updatesweb,
    win32tools,
    win32web,
    windowsbuildweb,
    windowsversionsweb,
    wingetapps,
    wingetappsweb,
)
from .accesslog import log_config
from .alerts import AlertStore, Notifier
from .appmodel import FormError
from .apponly import AppIdentity, AppOnlyError
from .auth import COOKIE, FLOW_COOKIE, LOGIN_TTL, Auth, AuthError, Session
from .automations import Identity, Kind, Registry
from .automationstore import AutomationStore
from .config import Settings, features, missing_permissions
from .download import DownloadError, adopt_upload, download
from .graph import Graph, GraphError
from .intunerole import holds_intune_role, require_intune_role, require_write_role
from .jobs import (
    MIN_FREE_BYTES,
    Job,
    JobLimitError,
    JobManager,
    describe_error,
    describe_graph_error,
)
from .msi import MsiError
from .publishflow import PublishFlow
from .removal import RemovalError
from .removalsweep import Inventory, RemovalSweeper
from .scheduler import Scheduler
from .store import (
    PreferencesStore,
    RemovalStore,
    RolloutStore,
    StoreError,
    UpdateStore,
    WindowsBuildStore,
)
from .updaterule import UpdateError
from .updatesweep import UpdateSweeper
from .win32check import CheckTools, Win32Check
from .win32publish import Win32Publisher
from .windowsbuildcheck import WindowsBuildCheck

HERE = Path(__file__).parent
log = logging.getLogger("iafd.web")
STATIC = HERE / "static"
LOCALES = HERE / "locales"
CSRF_HEADER = "x-iafd"
UPLOAD_PATH = "/api/analyze/upload"
# Uploads received at once. Each body is spooled to the temp folder before the route
# runs, outside the quotas of the jobs: too many at once could fill the disk. A slot is
# held until the route has copied the file into its job; the analysis runs afterwards,
# in the job's thread.
UPLOADS_AT_ONCE = 2


def free_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


# Every body but an upload is a small JSON document.
MAX_JSON_BODY = 1024 * 1024
# Room for the multipart boundaries, part headers and form fields around the file.
MULTIPART_OVERHEAD = 1024 * 1024
# Devices read one by one while Intune has no tenant-wide software list yet.
DEVICE_SCAN_LIMIT = 200

removal_log = logging.getLogger("iafd.removals")
update_log = logging.getLogger("iafd.updates")
windows_build_log = logging.getLogger("iafd.windowsbuild")
app_log = logging.getLogger("iafd.apps")


def available_languages() -> dict[str, str]:
    """Every ``locales/<code>.json`` file is a language; its ``_name`` is the label."""
    languages = {}
    for path in sorted(LOCALES.glob("*.json")):
        try:
            languages[path.stem] = json.loads(path.read_text(encoding="utf-8")).get(
                "_name", path.stem
            )
        except (OSError, json.JSONDecodeError):
            continue
    return languages


def create_app(
    settings: Settings | None = None,
    graph_factory: Callable[[Callable[[], str]], Graph] | None = None,
    auth: Auth | None = None,
    alert_channels: Mapping[str, alertchannels.Channel] | None = None,
    app_identity: Identity | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    # The tool's own identity, off unless set up (``apponly``): only the timer uses it.
    app_identity = app_identity if app_identity is not None else AppIdentity(settings)
    auth = auth or Auth(settings)
    store = RolloutStore(settings.config_dir)
    removals = RemovalStore(settings.config_dir)
    updates = UpdateStore(settings.config_dir)
    preferences = PreferencesStore(settings.config_dir)
    windows_build = WindowsBuildStore(settings.config_dir)
    automation_store = AutomationStore(settings.config_dir)
    mail_app = alertchannels.MailApp(settings)
    notifier = Notifier(
        AlertStore(settings.config_dir, settings.default_language),
        alert_channels
        if alert_channels is not None
        else alertchannels.build(settings, mail_app=mail_app),
        settings.public_url,
        certificates=lambda: [
            ("MAIL_APP_CERT_FILE", mail_app.not_after()),
            ("APP_ONLY_CERT_FILE", app_identity.not_after()),
        ],
    )
    jobs = JobManager(settings.work_dir, settings.max_busy_jobs)
    flow = PublishFlow(settings, store, removals, updates)
    upload_limit = settings.max_download_mb * 1024 * 1024
    # FastAPI reads and spools a multipart body before the route runs, so the size is
    # enforced while the body arrives (Content-Length or not), not in the route.
    upload_body_limit = upload_limit + MULTIPART_OVERHEAD

    @asynccontextmanager
    async def lifespan(_app):
        jobs.start()
        try:
            scheduler.start()
            yield
        finally:
            scheduler.close()
            jobs.close()

    app = FastAPI(
        title="IntuneAppFastDeploy",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        max_body_size=MAX_JSON_BODY,
        lifespan=lifespan,
    )

    def make_graph(session: Session) -> Graph:
        tool = session.kind == "app"

        def token() -> str:
            if not tool:
                return auth.token(session)
            # Checked at each request: the switch of the environment and the pause of the
            # page both stop a run of the tool between two requests.
            try:
                paused = automation_store.app_only()["paused"]
            except StoreError as exc:
                raise AppOnlyError("error.app_only_paused", "unreadable") from exc
            if paused:
                raise AppOnlyError("error.app_only_paused")
            return app_identity.token()

        graph = graph_factory(token) if graph_factory else Graph(token, settings.graph_url)
        if tool:
            graph.deletes_allowed = False  # the tool acting alone never deletes anything
        return graph

    def current(request: Request) -> Session:
        session = auth.session(request.cookies.get(COOKIE))
        if session is None:
            raise HTTPException(401, {"code": "error.sign_in_required", "detail": ""})
        if request.method not in ("GET", "HEAD") and request.headers.get(CSRF_HEADER) != "1":
            raise HTTPException(403, {"code": "error.csrf", "detail": ""})
        return session

    def allowed(session: Session, feature: str) -> Session:
        """Refuse a section the Entra app registration does not grant, and say what it lacks."""
        missing = missing_permissions(feature, session.permissions)
        if missing:
            raise HTTPException(
                403, {"code": "error.permission_missing", "detail": ", ".join(missing)}
            )
        return session

    def identifier(value: str) -> str:
        try:
            return inventory.safe_id(value)
        except ValueError as exc:
            raise HTTPException(400, {"code": str(exc), "detail": ""}) from exc

    def updatable_app(session: Session, app_id: str) -> None:
        """Before an analysis that would update this app: one the caller reaches, and not
        the application of a rule (refused at publication too)."""
        graph = make_graph(session)
        try:
            changeable_app(graph, app_id)
        finally:
            graph.close()

    def job_for(request: Request, job_id: str) -> tuple[Session, Job]:
        session = current(request)
        job = jobs.get(job_id, session.user_id)
        if job is None:
            raise HTTPException(404, {"code": "error.job_not_found", "detail": ""})
        return session, job

    @app.exception_handler(HTTPException)
    def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        detail = (
            exc.detail if isinstance(exc.detail, dict) else {"code": "error.http", "detail": ""}
        )
        return JSONResponse({"error": detail}, status_code=exc.status_code)

    def error_answer(error: dict) -> JSONResponse:
        """The answer to an error already described as a translation key plus detail."""
        status = 400
        if error["code"] == "error.session_expired":
            status = 401
        elif error["code"] in ("error.graph", "error.graph_forbidden"):
            status = 502
        elif error["code"] in ("error.removal_rule_changed", "error.updates_rule_changed"):
            status = 409  # the rule changed since it was read: nothing was saved over it
        return JSONResponse({"error": error}, status_code=status)

    def known_error(_: Request, exc: Exception) -> JSONResponse:
        error = describe_error(exc)
        if isinstance(exc, JobLimitError):
            status = {"error.too_many_jobs": 429, "error.server_busy": 503}.get(error["code"], 507)
            return JSONResponse({"error": error}, status_code=status)
        return error_answer(error)

    for known in (
        FormError,
        StoreError,
        DownloadError,
        AuthError,
        GraphError,
        MsiError,
        RemovalError,
        UpdateError,
        JobLimitError,
    ):
        app.add_exception_handler(known, known_error)

    def apps_role(session: Session) -> Session:
        """Refuse a person Intune does not let read its apps (see ``intunerole``)."""
        return require_intune_role(session, make_graph, "apps")

    def write_role(session: Session, domain: str = "apps") -> Session:
        """Refuse a person who may not change what the automations later do with nobody
        signed in (see ``intunerole.require_write_role``)."""
        return require_write_role(session, make_graph, domain, settings.automation_admins)

    uploads = {"running": 0}  # the event loop runs this middleware one request at a time

    @app.middleware("http")
    async def limit_uploads(request: Request, call_next):
        """Before an upload's body is received: room on the disk for its announced size,
        and not too many at once. Runs after refuse_uploads_early (added later)."""
        if request.method != "POST" or request.url.path != UPLOAD_PATH:
            return await call_next(request)
        try:
            announced = max(int(request.headers.get("content-length") or 0), 0)
        except ValueError:
            announced = 0
        spool = Path(tempfile.gettempdir())  # where the body is written while it arrives
        # Answers built from fixed fields (see refuse_uploads_early), under the upload's
        # own body limit so that the size it announces does not turn them into a 413.
        if free_bytes(spool) - announced < MIN_FREE_BYTES:
            refusal = JSONResponse({"error": {"code": "error.disk_full", "detail": ""}}, 507)
            return RequestBodyLimitMiddleware(refusal, upload_body_limit)
        if uploads["running"] >= UPLOADS_AT_ONCE:
            refusal = JSONResponse({"error": {"code": "error.server_busy", "detail": ""}}, 503)
            return RequestBodyLimitMiddleware(refusal, upload_body_limit)
        uploads["running"] += 1
        try:
            return await call_next(request)
        finally:
            uploads["running"] -= 1

    @app.middleware("http")
    async def refuse_uploads_early(request: Request, call_next):
        """Refuse an upload before its body is read when the route would refuse it anyway:
        no session, or a person without an Intune role."""
        if request.method != "POST" or request.url.path != UPLOAD_PATH:
            return await call_next(request)
        try:
            # The proof may call Graph: off the event loop.
            await run_in_threadpool(apps_role, current(request))
        except HTTPException as exc:
            refusal = http_error(request, exc)
        except GraphError as exc:
            # The handlers of the app do not see what a middleware raises. These two errors
            # are described from their own fields only: describe_error has str(exc) branches
            # for other types, which CodeQL follows to the answer (py/stack-trace-exposure).
            refusal = error_answer(describe_graph_error(exc))
        except AuthError as exc:
            refusal = error_answer({"code": exc.code, "detail": exc.detail})
        else:
            return await call_next(request)
        # Under the limit of a JSON body, the size the upload announces would turn this
        # answer into a bare 413: the upload's own limit applies, as on its route.
        return RequestBodyLimitMiddleware(refusal, upload_body_limit)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
            "form-action 'self'; frame-ancestors 'none'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    # ------------------------------------------------------------------ public

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/api/config")
    def config() -> dict:
        return {
            "version": __version__,
            "configured": settings.configured,
            "languages": available_languages(),
            "default_language": settings.default_language,
            "max_download_mb": settings.max_download_mb,
            "redirect_uri": auth.redirect_uri,
            "config_writable": store.writable(),
            "windows_releases": list(appmodel.WINDOWS_RELEASES),
        }

    @app.get("/auth/login")
    def login(request: Request) -> Response:
        # Always a new value, never one the browser sent: a value planted in the browser
        # (cookie injection) would let someone else know what the callback is bound to.
        # A second sign-in started in another tab replaces the first one.
        browser_binding = secrets.token_urlsafe(32)
        try:
            # The address it comes from: one address cannot push out the sign-ins of others.
            source = request.client.host if request.client else ""
            response = RedirectResponse(auth.begin_login(browser_binding, source), status_code=302)
        except AuthError as exc:
            return RedirectResponse(f"/?login_error={exc.code}", status_code=302)
        response.set_cookie(
            FLOW_COOKIE,
            browser_binding,
            max_age=LOGIN_TTL,
            httponly=True,
            samesite="lax",
            secure=settings.secure_cookies,
            path="/",
        )
        return response

    @app.get("/auth/callback")
    def callback(request: Request) -> Response:
        try:
            session = auth.finish_login(
                dict(request.query_params), request.cookies.get(FLOW_COOKIE)
            )
        except AuthError as exc:
            return RedirectResponse(f"/?login_error={exc.code}", status_code=302)
        # The first sign-in of the day starts the automations that are due (removals that
        # are done, update rules, Windows build, automated and winget applications), each in
        # a thread of its own that first proves the person's Intune role: nothing here waits
        # for Intune.
        automations.on_sign_in(session)
        response = RedirectResponse("/", status_code=302)
        response.set_cookie(
            COOKIE,
            session.id,
            max_age=settings.session_hours * 3600,
            httponly=True,
            samesite="lax",
            secure=settings.secure_cookies,
        )
        response.delete_cookie(FLOW_COOKIE, path="/")
        return response

    @app.post("/auth/logout")
    def logout(request: Request) -> Response:
        current(request)
        auth.logout(request.cookies.get(COOKIE))
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE)
        return response

    # ------------------------------------------------------------------ apps

    @app.get("/api/me")
    def me(request: Request) -> dict:
        session = current(request)
        return {
            "name": session.user_name,
            "login": session.login,
            # The optional sections this person can use, and what the others lack.
            "features": features(session.permissions),
            # Kept on the account, so the choice follows the person to another browser.
            "preferences": preferences.get(session.user_id),
        }

    @app.put("/api/me/preferences")
    def save_preferences(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        session = current(request)
        return preferences.set_theme(session.user_id, body.get("theme"))

    @app.get("/api/apps")
    def list_apps(request: Request) -> dict:
        graph = make_graph(current(request))
        try:
            return {"apps": graph.list_apps()}
        finally:
            graph.close()

    def app_detail(graph: Graph, app_id: str) -> dict:
        app_data = graph.get_app(app_id)
        if app_data.get("@odata.type") not in (appmodel.WIN32, None):
            raise HTTPException(400, {"code": "error.not_win32", "detail": ""})
        assignments = graph.assignments(app_id)
        relationships = graph.relationships(app_id)
        rollout = store.get(app_id)
        names = {
            target["id"]: target.get("name", "")
            for stage in (rollout["pilot"], rollout["prod"])
            for target in stage["targets"]
            if target["type"] == "group"
        }

        def describe(assignment: dict) -> dict:
            item = appmodel.describe_assignment(assignment)
            if item["id"]:
                item["name"] = names.get(item["id"].lower(), "")
            return item

        described = [describe(assignment) for assignment in assignments]
        older = appmodel.older_versions(relationships)
        # Production = the configured groups, or failing that whoever had the
        # previous version.
        production = appmodel.stage_assignments(rollout["prod"])
        if not production:
            for item in older:
                production += graph.assignments(item["targetId"])
        wanted = {appmodel.target_key(item.get("target") or {}) for item in production}
        assigned = {appmodel.target_key(item.get("target") or {}) for item in assignments}
        prod_live = bool(wanted) and wanted <= assigned
        # What Apply to Intune would change; nothing for an app the tool does not manage.
        sync: dict = {"added": [], "removed": [], "changed": []}
        if store.has(app_id):
            wanted_now = appmodel.wanted_for_sync(
                appmodel.stage_assignments(rollout["pilot"]), production, assignments
            )
            plan = appmodel.sync_assignments(assignments, wanted_now)
            sync = {key: [describe(item) for item in plan[key]] for key in sync}
        pilot_live = appmodel.stage_is_live(rollout["pilot"], assignments)
        if prod_live:
            stage = "production"
        elif pilot_live:
            stage = "pilot"
        else:
            stage = "assigned" if assignments else "unassigned"
        summary = appmodel.summarize(app_data)
        summary.update(
            description=app_data.get("description", ""),
            install_command=app_data.get("installCommandLine", ""),
            uninstall_command=app_data.get("uninstallCommandLine", ""),
            run_as=appmodel.run_as_of(app_data),
            advanced=appmodel.advanced_model(app_data),
            detection=appmodel.detection_model(appmodel.app_rules(app_data)),
        )
        newer = [
            item
            for item in relationships
            if item.get("@odata.type") == appmodel.SUPERSEDENCE
            and item.get("targetType") == "parent"
        ]
        return {
            "app": summary,
            "assignments": described,
            "older": [publish._old(item) for item in older],
            "newer": [publish._old(item) for item in newer],
            "rollout": rollout,
            "stage": stage,
            "can_promote": stage == "pilot" and bool(wanted),
            "sync": sync,
            "can_apply": any(sync.values()),
            "depends_on": publish.dependencies(relationships),
            # Its rule is ended from Removals: the page offers no deletion.
            "removal_rule": publish.is_rule_app(app_data, removals),
            # Its rule assigns it and ends it, from Updates: the page leaves it alone.
            "update_rule": publish.update_rule_of(app_data, updates),
        }

    def changeable_app(graph: Graph, app_id: str) -> dict:
        """A Win32 app its page may change: not the application of a removal or winget
        update rule, which its rule assigns and ends. Checked here, not only in the page."""
        app_data = graph.get_app(app_id)
        if app_data.get("@odata.type") not in (appmodel.WIN32, None):
            raise HTTPException(400, {"code": "error.not_win32", "detail": ""})
        publish.refuse_rule_app(app_data, removals, updates)
        return app_data

    @app.get("/api/apps/{app_id}")
    def get_app(request: Request, app_id: str) -> dict:
        app_id = identifier(app_id)
        graph = make_graph(current(request))
        try:
            return app_detail(graph, app_id)
        finally:
            graph.close()

    @app.put("/api/apps/{app_id}/rollout")
    def save_rollout(request: Request, app_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        app_id = identifier(app_id)
        # These groups are assigned later, maybe with another admin's token: the caller
        # must hold a role that may assign apps, reach this Win32 app in Intune with their
        # own rights, and the page says who saved them.
        session = write_role(current(request))
        graph = make_graph(session)
        try:
            changeable_app(graph, app_id)
        finally:
            graph.close()
        saved = store.set(
            app_id,
            str(body.get("name", "")),
            body.get("pilot"),
            body.get("prod"),
            body.get("notifications"),
            saved_by=session.login,
        )
        app_log.info("groups of application %s saved by %s", app_id, session.login)
        return saved

    @app.put("/api/apps/{app_id}/advanced")
    def save_advanced(request: Request, app_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        """Change the advanced settings of an app in Intune; its installer is not touched."""
        app_id = identifier(app_id)
        graph = make_graph(current(request))
        try:
            existing = changeable_app(graph, app_id)
            patch = appmodel.advanced_patch(existing, body)
            if patch:
                graph.patch_app(app_id, patch)
            return app_detail(graph, app_id)
        finally:
            graph.close()

    @app.post("/api/apps/{app_id}/promote")
    def promote(request: Request, app_id: str) -> dict:
        app_id = identifier(app_id)
        graph = make_graph(current(request))
        try:
            changeable_app(graph, app_id)
            publish.promote(graph, store, app_id)
            return app_detail(graph, app_id)
        finally:
            graph.close()

    @app.post("/api/apps/{app_id}/apply")
    def apply_groups(request: Request, app_id: str) -> dict:
        """Assign the saved pilot and production groups in Intune, now."""
        app_id = identifier(app_id)
        graph = make_graph(current(request))
        try:
            changeable_app(graph, app_id)
            publish.apply_groups(graph, store, app_id)
            return app_detail(graph, app_id)
        finally:
            graph.close()

    @app.post("/api/apps/{app_id}/uninstall")
    def app_uninstall(request: Request, app_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        """Remove an Intune-managed app from some targets (no target = stop removing).

        Starting needs the exact name of the app typed and an app the protected list does
        not hold; stopping only drops the uninstall assignments.
        """
        app_id = identifier(app_id)
        session = current(request)
        graph = make_graph(session)
        try:
            app_data = changeable_app(graph, app_id)
            targets = publish.removal_targets(body.get("targets"))
            if targets:
                publish.check_app_removal(app_data, body.get("confirm"), settings.config_dir)
            current_assignments = graph.assignments(app_id)
            graph.assign(app_id, appmodel.with_uninstall(current_assignments, targets))
            result = app_detail(graph, app_id)
        finally:
            graph.close()
        app_log.info(
            "application %s uninstall targets set to %d by %s", app_id, len(targets), session.login
        )
        return result

    @app.post("/api/apps/{app_id}/delete")
    def app_delete(request: Request, app_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        """Delete an app from Intune; the devices keep the software."""
        app_id = identifier(app_id)
        session = current(request)
        graph = make_graph(session)
        try:
            result = publish.delete_app(
                graph, store, removals, app_id, body.get("confirm"), updates
            )
        finally:
            graph.close()
        # The name is quoted: a name set in the portal cannot start a line of its own.
        app_log.info("application %s %r deleted by %s", app_id, result["name"], session.login)
        return result

    @app.get("/api/groups")
    def groups(request: Request, q: str = "") -> dict:
        session = allowed(current(request), "group_picker")
        graph = make_graph(session)
        try:
            return {"groups": graph.search_groups(q[:100])}
        finally:
            graph.close()

    # ------------------------------------------------------------------ inventory

    INVENTORY_TTL = 300

    def load_detected(graph: Graph) -> dict:
        """The software list: Intune's own, or built from the devices while it is empty.

        With it, in the same entry of the cache (so they live and go together): the devices
        of each version when the list was built from the devices, and whether it is complete.
        """
        groups = inventory.group_apps(graph.detected_apps())
        if groups:
            return {"items": groups, "owners": None, "complete": True}
        managed = graph.managed_devices()
        devices = []
        for device in managed[:DEVICE_SCAN_LIMIT]:
            try:
                device_id = inventory.safe_id(device.get("id", ""))
            except ValueError:
                continue
            devices.append(graph.device_with_apps(device_id))
        groups, owners = inventory.group_from_devices(devices)
        # Past the limit, the list leaves devices out: it cannot say what is gone.
        return {"items": groups, "owners": owners, "complete": len(managed) <= DEVICE_SCAN_LIMIT}

    def inventory_session(request: Request) -> Session:
        return allowed(current(request), "device_inventory")

    def cached(session: Session, key: str, refresh: bool, load: Callable[[Graph], dict]) -> dict:
        """Intune inventory is slow to read and changes once a day: keep it a few minutes."""

        def read() -> dict:
            graph = make_graph(session)
            try:
                return load(graph)
            finally:
                graph.close()

        return sessioncache.cached_entry(session, key, refresh, read, INVENTORY_TTL)

    def detected(session: Session, refresh: bool = False) -> dict:
        return cached(session, "detected", refresh, load_detected)

    def read_inventory(session: Session) -> Inventory:
        """The software list read afresh, for the check of the removal rules."""
        entry = detected(session, refresh=True)
        return Inventory(entry["items"], entry["owners"], entry["complete"])

    removal_sweeper = RemovalSweeper(removals, make_graph, read_inventory)
    app.state.jobs = jobs  # for the tests
    app.state.removal_sweeper = removal_sweeper
    update_sweeper = UpdateSweeper(updates, make_graph)
    app.state.update_sweeper = update_sweeper
    windows_build_check = WindowsBuildCheck(windows_build, make_graph)
    app.state.windows_build_check = windows_build_check

    def windows_build_note() -> str:
        manual = windows_build.settings()["mode"] != "automatic"
        return "auto.windows_build_manual" if manual else ""

    automations = Registry(
        automation_store,
        notifier,
        app=app_identity,
        prove=lambda session, domain: holds_intune_role(session, make_graph, domain),
    )
    for kind in (
        Kind(
            "removal_sweep",
            "auto.removal_sweep",
            "auto.removal_sweep_hint",
            "device_inventory",
            removal_sweeper,
            "#/removals",
        ),
        Kind(
            "update_sweep",
            "auto.update_sweep",
            "auto.update_sweep_hint",
            "updates",
            update_sweeper,
            "#/updates",
        ),
        Kind(
            "windows_build",
            "auto.windows_build",
            "auto.windows_build_hint",
            "windows_build",
            windows_build_check,
            "#/updates/windows",
            windows_build_note,
            proof="windows_build",
        ),
    ):
        automations.register(kind)
    # Automated Win32 applications: checked by the timer without a token, published and
    # promoted at a sign-in or from Run now.
    win32_fetch = win32tools.fetcher(settings)
    win32_sources = win32tools.Sources(settings)
    win32_check = Win32Check(
        automation_store,
        CheckTools(
            resolve=win32_sources.resolve,
            fetch=win32_fetch,
            analyze=win32tools.analyze,
            signer=win32tools.signer,
            work_dir=settings.work_dir,
            notify=notifier.emit,
            default_languages=lambda: tuple(automation_store.settings()["languages"]),
        ),
    )
    win32_publisher = Win32Publisher(
        automation_store, flow, store, make_graph, win32_fetch, settings.work_dir, notifier.emit
    )
    automations.register(
        Kind(
            "win32_apps",
            "auto.win32_apps",
            "auto.win32_apps_hint",
            "automated_apps",
            win32_publisher,
            "#/automations",
        )
    )
    automations.timer_work.append(lambda _now: win32_check.run_all())

    def win32_download(url: str, job: Job):
        return download(
            url,
            job.work_dir,
            settings.max_download_mb * 1024 * 1024,
            job.set_progress,
            allowed_networks=settings.download_allowed_networks,
            reserve=lambda size: jobs.reserve(job, size),
        )

    win32 = app.state.win32 = win32web.Win32Web(
        automation_store, win32_sources, win32_download, win32tools.signer, make_graph
    )
    app.state.win32_check = win32_check
    app.state.win32_publisher = win32_publisher

    # Winget applications: the catalog of the automated applications' sources (read
    # through ``win32`` so that the demo and the tests can replace it).
    def winget_lookup(package_id: str) -> dict | None:
        return win32.sources.index.lookup(package_id)

    def winget_latest(package_id: str) -> str:
        found = winget_lookup(package_id)
        return str(found["version"]) if found else ""

    winget_check = wingetapps.WingetAppsCheck(
        make_graph, winget_latest, lambda: automation_store.settings()["winget_excluded"]
    )
    automations.register(
        Kind(
            "winget_apps",
            "auto.winget_apps",
            "auto.winget_apps_hint",
            "automated_apps",
            winget_check,
            "#/updates/apps",
        )
    )
    wingetappsweb.register(
        app,
        current,
        apps_role,
        write_role,
        make_graph,
        jobs,
        store,
        winget_lookup,
        lambda: automation_store.settings()["winget_excluded"],
        lambda package_id, excluded, by: automation_store.set_winget_excluded(
            package_id, excluded, by, datetime.now(UTC).isoformat(timespec="seconds")
        ),
    )
    scheduler = Scheduler(automation_store, automations, settings.config_dir / ".scheduler.lock")
    app.state.automations = automations
    app.state.app_identity = app_identity
    app.state.make_graph = make_graph
    app.state.notifier = notifier
    app.state.scheduler = scheduler

    def with_winget(items: list[dict]) -> list[dict]:
        """Each software of the page with the winget package of the same name, when the
        catalog has one (approximate: Intune does not say how software was installed)."""
        try:
            found = win32.sources.index.by_names([item["name"] for item in items])
        except Exception as exc:  # noqa: BLE001 - the inventory shows without the badge
            log.warning("winget catalog not read for the inventory: %s", type(exc).__name__)
            return items
        return [
            {**item, "winget": found[item["name"]]} if item["name"] in found else item
            for item in items
        ]

    @app.get("/api/inventory/apps")
    def inventory_apps(request: Request, q: str = "", page: int = 1, refresh: bool = False) -> dict:
        session = inventory_session(request)
        entry = detected(session, refresh)
        found = inventory.search(entry["items"], q[:100], ("name", "publisher"))
        result = inventory.paginate(found, page)
        extra = protected.load_extra(settings.config_dir)
        result["items"] = [
            {**item, "protected": protected.is_protected(item["name"], extra)}
            for item in result["items"]
        ]
        result["items"] = with_winget(result["items"])
        source = "devices" if entry["owners"] else "intune"
        return {**result, "fetched_at": entry["at"], "source": source}

    @app.get("/api/inventory/apps/{detected_id}/devices")
    def inventory_app_devices(request: Request, detected_id: str) -> dict:
        session = inventory_session(request)
        # The list the person sees, read again once its five minutes are over: built from
        # the devices, its own ids are unknown to Intune's tenant-wide list.
        owners = detected(session)["owners"] or {}
        if identifier(detected_id) in owners:
            rows = [inventory.summarize_device(device) for device in owners[detected_id]]
            return {"devices": rows}
        graph = make_graph(session)
        try:
            devices = graph.detected_app_devices(identifier(detected_id))
        finally:
            graph.close()
        rows = [inventory.summarize_device(device) for device in devices]
        return {"devices": sorted(rows, key=lambda row: row["name"].casefold())}

    @app.get("/api/inventory/devices")
    def inventory_devices(
        request: Request, q: str = "", page: int = 1, refresh: bool = False
    ) -> dict:
        session = inventory_session(request)
        entry = cached(
            session,
            "devices",
            refresh,
            lambda g: {
                "items": sorted(
                    (inventory.summarize_device(device) for device in g.managed_devices()),
                    key=lambda row: row["name"].casefold(),
                )
            },
        )
        found = inventory.search(entry["items"], q[:100], ("name", "user", "model"))
        return {**inventory.paginate(found, page), "fetched_at": entry["at"]}

    @app.get("/api/inventory/devices/{device_id}")
    def inventory_device(request: Request, device_id: str) -> dict:
        session = inventory_session(request)
        graph = make_graph(session)
        try:
            device = graph.device_with_apps(identifier(device_id))
        finally:
            graph.close()
        extra = protected.load_extra(settings.config_dir)
        apps = inventory.device_apps(device.get("detectedApps") or [])
        return {
            "device": inventory.summarize_device(device),
            "apps": [
                {**app, "protected": protected.is_protected(app["name"], extra)} for app in apps
            ],
        }

    # ------------------------------------------------------------------ scripts

    scriptsweb.register(app, current, allowed, identifier, make_graph)
    updatesweb.register(app, current, allowed, identifier, make_graph, updates)
    updaterulesweb.register(app, current, allowed, identifier, make_graph, jobs, updates, apps_role)
    windowsbuildweb.register(
        app, current, allowed, identifier, make_graph, windows_build, write_role
    )
    windowsversionsweb.register(
        app, current, allowed, identifier, make_graph, windows_build, settings.default_language
    )
    automationsweb.register(
        app, current, allowed, make_graph, automations, automation_store, scheduler, write_role
    )
    alertsweb.register(app, current, make_graph, notifier, write_role)

    # ------------------------------------------------------------------ removals

    def removal_rule(rule_id: str) -> dict:
        rule = removals.get(identifier(rule_id))
        if rule is None:
            raise HTTPException(404, {"code": "error.removal_not_found", "detail": ""})
        return rule

    def editable_rule(rule_id: str) -> dict:
        rule = removal_rule(rule_id)
        if rule.get("mechanism") == "remediation":
            # An on-demand removal has no targets and is started again from a device.
            raise RemovalError("error.removal_not_editable")
        return rule

    def detected_groups(session: Session) -> list[dict]:
        return detected(session)["items"]

    def removal_preview(session: Session, raw: dict) -> dict:
        config = removal.clean_config(raw)
        rows = removal.matching_installs(detected_groups(session), config)
        refused = protected.blocked(config["names"], protected.load_extra(settings.config_dir))
        return {
            "config": config,
            "matches": rows,
            "installs": sum(row["devices"] for row in rows),
            "protected": refused,
            # Nothing to type while a name is protected: the publication would be refused.
            "confirm": "" if refused else removal.confirmation(config["names"]),
        }

    @app.post("/api/removals/preview")
    def removals_preview(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        return removal_preview(inventory_session(request), body.get("config") or {})

    RECOVERY_RETRY = 60  # seconds before a failed reading of Intune is tried again

    def recover_removals(session: Session) -> dict:
        """Read back from Intune the rules made by another instance; a few minutes apart."""
        entry = session.data.get("removals_recovered")
        if entry is not None and time.time() < entry["until"]:
            return entry
        can_groups = not missing_permissions("device_groups", session.permissions)
        graph = make_graph(session)
        try:
            found = removalsync.recover(graph, removals, can_groups)
            entry = {
                "until": time.time() + INVENTORY_TTL,
                "unreadable": found.unreadable,
                "error": "",
            }
        except GraphError as exc:
            # The rules of this folder are still shown; a minute later, the next opening
            # tries again (not every opening: Intune may be refusing too many requests).
            removal_log.warning(
                "removal rules not read back from Intune (HTTP %s %s)", exc.status, exc.code
            )
            # A fixed key, never text taken from the error: the details stay in the log.
            refused = exc.status in (401, 403)
            entry = {
                "until": time.time() + RECOVERY_RETRY,
                "unreadable": [],
                "error": "error.graph_forbidden" if refused else "error.graph",
            }
        finally:
            graph.close()
        session.data["removals_recovered"] = entry
        return entry

    def removals_answer(recovered: dict | None) -> dict:
        return {
            "rules": removals.all(),
            "ended": removals.ended(),
            "unreadable": (recovered or {}).get("unreadable", []),
            "recovery_error": (recovered or {}).get("error", ""),
        }

    @app.get("/api/removals")
    def removals_list(request: Request) -> dict:
        # Only reads: the rules another instance made are stored by the POST below, which
        # the Removals section sends when it opens (a GET goes without the X-IAFD check).
        session = apps_role(inventory_session(request))
        return removals_answer(session.data.get("removals_recovered"))

    @app.post("/api/removals/recover")
    def removals_recover(request: Request) -> dict:
        """Read back from Intune the rules another instance made, then list them all."""
        return removals_answer(recover_removals(apps_role(inventory_session(request))))

    @app.post("/api/removals")
    def removals_create(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        session = inventory_session(request)
        raw = body.get("config") or {}
        # Validate everything before the job starts, so mistakes show at once.
        config = publish.check_removal(raw, settings.config_dir)
        targets = publish.removal_targets(body.get("targets"))
        # Read strictly: bool("false") is True, and a permanent rule stays until ended.
        permanent = body.get("permanent", False)
        if permanent is None:
            permanent = False
        if not isinstance(permanent, bool):
            raise RemovalError("error.removal_bad_duration")
        if not removal.confirmed(config["names"], body.get("confirm")):
            raise RemovalError("error.removal_confirm")
        picked = {identifier(str(value)) for value in body.get("device_ids") or []}
        if picked:
            allowed(session, "device_groups")
        job = jobs.create(session.user_id)

        def work(job: Job) -> None:
            graph = make_graph(session)
            missing: list[str] = []
            try:
                devices: list[dict] = []
                if picked:
                    # Only devices Intune itself reports as having the software can be picked.
                    found = config_devices(session, graph, config)
                    devices = [found[device_id] for device_id in picked if device_id in found]
                    if len(devices) != len(picked):
                        raise RemovalError("error.removal_unknown_device")
                rule = publish.publish_removal(
                    graph,
                    removals,
                    raw,
                    targets,
                    permanent,
                    session.login,
                    job.work_dir,
                    settings.config_dir,
                    job.set_step,
                    job.set_progress,
                )
                if devices:
                    job.set_step("step.assign")
                    rule, missing = publish.target_devices(
                        graph, removals, rule, devices, settings.config_dir
                    )
            finally:
                graph.close()
            job.result = {"removal": {"id": rule["id"], "label": rule["label"]}, "missing": missing}

        jobs.run(job, work, final_state="done", busy_state="running")
        return job.public()

    @app.get("/api/removals/{rule_id}")
    def removals_detail(request: Request, rule_id: str) -> dict:
        session = inventory_session(request)
        rule = removal_rule(rule_id)
        on_demand = rule.get("mechanism") == "remediation"
        graph = make_graph(session)
        try:
            if on_demand:
                # Left by an older version: its results are no longer read.
                results = {"available": False, "detail": ""}
            else:
                statuses = graph.device_statuses(rule["app_id"])
                results = {"available": True, **removal.status_rows(statuses)}
        except GraphError as exc:
            # Intune may refuse this report: the rule still works, show where to look instead.
            results = {"available": False, "detail": f"{exc.code}: {exc.message}"}
        finally:
            graph.close()
        rows = removal.matching_installs(detected_groups(session), rule["config"])
        portal = "https://intune.microsoft.com/#view/Microsoft_Intune_Apps/SettingsMenu/~/0/appId/"
        return {
            "rule": rule,
            "results": results,
            "remaining": sum(row["devices"] for row in rows),
            "portal_url": None if on_demand else portal + rule["app_id"],
        }

    def config_devices(session: Session, graph: Graph, config: dict) -> dict[str, dict]:
        """Managed devices that have the software of a removal, by managed device id."""
        entry = detected(session)
        # Built from the devices while Intune has no tenant-wide list: devices are known.
        return publish.removal_devices(graph, entry["items"], entry["owners"], config)

    def rule_devices(session: Session, graph: Graph, rule: dict) -> dict[str, dict]:
        return config_devices(session, graph, rule["config"])

    def device_rows(found: dict[str, dict], chosen: set[str]) -> list[dict]:
        rows = [
            {
                **inventory.summarize_device(device),
                "version": device["_version"],
                "chosen": device["id"] in chosen,
            }
            for device in found.values()
        ]
        return sorted(rows, key=lambda row: row["name"].casefold())

    @app.post("/api/removals/devices")
    def removals_new_devices(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        """Before a removal exists: the devices that have the software, to pick some."""
        session = allowed(inventory_session(request), "device_groups")
        config = publish.check_removal(body.get("config") or {}, settings.config_dir)
        graph = make_graph(session)
        try:
            found = config_devices(session, graph, config)
        finally:
            graph.close()
        return {"devices": device_rows(found, set())}

    def device_groups_rule(request: Request, rule_id: str) -> tuple[Session, dict]:
        session = allowed(inventory_session(request), "device_groups")
        return session, editable_rule(rule_id)

    @app.get("/api/removals/{rule_id}/devices")
    def removals_devices(request: Request, rule_id: str) -> dict:
        """Devices that have the software, to pick the ones the removal should reach."""
        session, rule = device_groups_rule(request, rule_id)
        graph = make_graph(session)
        try:
            found = rule_devices(session, graph, rule)
        finally:
            graph.close()
        chosen = {device["id"] for device in (rule.get("device_group") or {}).get("devices", [])}
        return {"devices": device_rows(found, chosen)}

    @app.post("/api/removals/{rule_id}/devices")
    def removals_pick_devices(request: Request, rule_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        session, rule = device_groups_rule(request, rule_id)
        asked = {identifier(str(value)) for value in body.get("device_ids") or []}
        if not asked:
            raise RemovalError("error.removal_no_device")
        graph = make_graph(session)
        try:
            if rule.get("incomplete"):
                # Read back without its groups: its device group may exist already.
                removalsync.complete(graph, removals)
                rule = removal_rule(rule_id)
                if rule.get("incomplete"):
                    raise RemovalError("error.removal_incomplete")
            # Only devices Intune itself reports as having the software can be picked.
            found = rule_devices(session, graph, rule)
            devices = [found[device_id] for device_id in asked if device_id in found]
            if len(devices) != len(asked):
                raise RemovalError("error.removal_unknown_device")
            rule, missing = publish.target_devices(
                graph, removals, rule, devices, settings.config_dir
            )
        finally:
            graph.close()
        return {"rule": rule, "missing": missing}

    @app.put("/api/removals/{rule_id}/targets")
    def removals_targets(request: Request, rule_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        session = inventory_session(request)
        rule = editable_rule(rule_id)
        graph = make_graph(session)
        try:
            return {
                "rule": publish.retarget_removal(
                    graph, removals, rule, body.get("targets"), settings.config_dir
                )
            }
        finally:
            graph.close()

    @app.put("/api/removals/{rule_id}")
    def removals_update(request: Request, rule_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        session = inventory_session(request)
        rule = editable_rule(rule_id)
        raw = body.get("config") or {}
        config = publish.check_removal(raw, settings.config_dir)
        if not removal.confirmed(config["names"], body.get("confirm")):
            raise RemovalError("error.removal_confirm")
        job = jobs.create(session.user_id)

        def work(job: Job) -> None:
            graph = make_graph(session)
            try:
                updated = publish.update_removal(
                    graph,
                    removals,
                    rule,
                    raw,
                    job.work_dir,
                    settings.config_dir,
                    job.set_step,
                    job.set_progress,
                )
            finally:
                graph.close()
            job.result = {"removal": {"id": updated["id"], "label": updated["label"]}}

        jobs.run(job, work, final_state="done", busy_state="running")
        return job.public()

    @app.post("/api/removals/{rule_id}/finish")
    def removals_finish(request: Request, rule_id: str) -> dict:
        session = apps_role(inventory_session(request))
        rule = removal_rule(rule_id)
        if publish.ends_device_group(rule):
            # Its group is deleted with it: only by someone allowed to.
            allowed(session, "device_groups")
        graph = make_graph(session)
        try:
            publish.finish_removal(graph, removals, rule, session.login, False)
        finally:
            graph.close()
        return {"ok": True}

    # ------------------------------------------------------------------ jobs

    def start_analysis(
        session: Session,
        app_id: str,
        fetch: Callable[[Job], object],
        before: Callable[[Job], None] | None = None,
        after: Callable[[Job], None] | None = None,
    ) -> Job:
        job = jobs.create(session.user_id)
        job.set_step("step.download")
        if before:
            # Runs inside the request: an uploaded file is gone once it returns.
            try:
                before(job)
            except Exception:
                jobs.remove(job)
                raise

        def work(job: Job) -> None:
            result = fetch(job)
            graph = make_graph(session)
            try:
                flow.analyze(job, result, graph, app_id)
            finally:
                graph.close()
            if after is not None:
                after(job)

        jobs.run(job, work, final_state="ready", busy_state="running")
        return job

    win32web.register(
        app,
        win32,
        current,
        apps_role,
        write_role,
        start_analysis,
        lambda session, app_id: updatable_app(session, identifier(app_id)),
    )

    @app.post("/api/analyze")
    def analyze_link(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        # The download runs before any Graph call of the caller's: Intune is asked first.
        session = apps_role(current(request))
        url = str(body.get("url", "")).strip()
        if not url:
            raise DownloadError("error.url_required")
        if body.get("app_id"):
            updatable_app(session, identifier(str(body.get("app_id"))))
        limit = settings.max_download_mb * 1024 * 1024

        def fetch(job: Job):
            return download(
                url,
                job.work_dir,
                limit,
                job.set_progress,
                allowed_networks=settings.download_allowed_networks,
                reserve=lambda size: jobs.reserve(job, size),
            )

        app_id = str(body.get("app_id") or "")
        return start_analysis(session, identifier(app_id) if app_id else "", fetch).public()

    @app.post(UPLOAD_PATH, max_body_size=upload_body_limit)
    def analyze_upload(
        request: Request,
        file: UploadFile = File(...),  # noqa: B008
        app_id: str = Form(""),
    ) -> dict:
        # Proven before the body was read (refuse_uploads_early); kept for the session.
        session = apps_role(current(request))
        if app_id:
            updatable_app(session, identifier(app_id))
        limit = upload_limit
        name = file.filename or "setup"

        def save(job: Job) -> None:
            # The body is already spooled: its size is known before it is copied.
            size = file.file.seek(0, 2)
            file.file.seek(0)
            if size > limit:
                raise DownloadError("error.too_large")
            jobs.reserve(job, size)
            temp = job.work_dir / "upload.part"
            written = 0
            with temp.open("wb") as out:
                while chunk := file.file.read(1024 * 1024):
                    written += len(chunk)
                    if written > limit:
                        break
                    out.write(chunk)
            if written > limit:
                temp.unlink(missing_ok=True)
                raise DownloadError("error.too_large")

        def fetch(job: Job):
            return adopt_upload(job.work_dir / "upload.part", name, job.work_dir)

        return start_analysis(session, identifier(app_id) if app_id else "", fetch, save).public()

    @app.get("/api/jobs/{job_id}")
    def job_status(request: Request, job_id: str) -> dict:
        return job_for(request, job_id)[1].public()

    @app.delete("/api/jobs/{job_id}")
    def job_delete(request: Request, job_id: str) -> dict:
        _, job = job_for(request, job_id)
        # Checked and removed in one step: a publication starting meanwhile keeps its job.
        if not jobs.remove_idle(job):
            raise HTTPException(409, {"code": "error.job_busy", "detail": ""})
        return {"ok": True}

    @app.get("/api/jobs/{job_id}/intunewin")
    def job_intunewin(request: Request, job_id: str) -> Response:
        session, job = job_for(request, job_id)
        # Handed back without any Graph call: only to a person Intune still knows.
        # Asked before the claim, so a refusal leaves the job ready.
        apps_role(session)
        # Held while the package is built: a publication or a second download would build
        # in the same folder at the same time.
        if not jobs.claim(job, "ready", "packaging"):
            raise HTTPException(409, {"code": "error.job_not_ready", "detail": ""})
        out = job.work_dir / f"download-{secrets.token_hex(8)}.intunewin"
        try:
            # A download the browser gave up leaves its file: cleared before a new one.
            for left in job.work_dir.glob("download-*.intunewin"):
                left.unlink(missing_ok=True)
            analysis = job.data["analysis"]
            # One more copy of the installer: booked against the space really left, which
            # also counts a .intunewin still being sent to the browser.
            jobs.reserve(job, analysis["size"])
            package = flow.ensure_package(job)
            name = appmodel.intunewin_name(analysis["file_name"])
            # A name of its own, removed once sent: another download never overwrites it.
            intunewin.write_intunewin(
                package,
                out,
                {
                    **analysis.get("msi", {}),
                    "version": analysis["version"],
                    "publisher": analysis["publisher"],
                },
            )
        except Exception:
            out.unlink(missing_ok=True)
            raise
        finally:
            # The end of a build is activity: the job's lifetime counts from it.
            job.state, job.active = "ready", time.time()
        return FileResponse(
            out,
            filename=name,
            media_type="application/octet-stream",
            background=BackgroundTask(out.unlink, missing_ok=True),
        )

    @app.post("/api/jobs/{job_id}/existing")
    def job_existing(request: Request, job_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        """Switch a review between "update this app" and "a separate app"."""
        session, job = job_for(request, job_id)
        app_id = body.get("app_id") or None
        if app_id is not None and not isinstance(app_id, str):
            raise HTTPException(400, {"code": "error.not_a_candidate", "detail": ""})
        match = job.data.get("match")
        found = {item["id"] for item in match["candidates"]} if match else set()
        if not match or (app_id is not None and app_id not in found):
            raise HTTPException(400, {"code": "error.not_a_candidate", "detail": ""})
        if not jobs.claim(job, "ready", "running"):
            raise HTTPException(409, {"code": "error.job_not_ready", "detail": ""})
        try:
            graph = make_graph(session)
            try:
                review = flow.review(graph, job, app_id)
            finally:
                graph.close()
            job.data["match"] = {**match, "chosen": app_id}
            job.result = {**job.result, **review, "match": job.data["match"]}
            job.error = None
        finally:
            job.state, job.active = "ready", time.time()
        return job.public()

    @app.post("/api/jobs/{job_id}/publish")
    def job_publish(request: Request, job_id: str, form: dict = Body(...)) -> dict:  # noqa: B008
        session, job = job_for(request, job_id)
        if job.state != "ready":
            raise HTTPException(409, {"code": "error.job_not_ready", "detail": ""})
        # Fail fast on an incomplete form, before the long upload starts.
        plan = flow.check(job, form)
        # Two clicks, or a request sent again by a proxy, must not publish twice.
        if not jobs.claim(job, "ready", "publishing"):
            raise HTTPException(409, {"code": "error.job_not_ready", "detail": ""})

        def work(job: Job) -> None:
            graph = make_graph(session)
            try:
                flow.publish(job, form, plan, graph, saved_by=session.login)
                try:
                    win32.remember(job, form, graph, session.login)
                except Exception:
                    # Published all the same: the page says the automation was not kept.
                    log.exception("The automation of a publication could not be kept")
                    job.result = {**job.result, "automation_id": None, "automation_lost": True}
            finally:
                graph.close()

        job.steps.clear()
        jobs.run(job, work, final_state="done", busy_state="publishing")
        return job.public()

    # ------------------------------------------------------------------ static

    @app.get("/locales/{language}.json")
    def locale(language: str) -> Response:
        # The path served comes from the folder listing, never from the request.
        path = {item.stem: item for item in LOCALES.glob("*.json")}.get(language)
        if path is None:
            raise HTTPException(404, {"code": "error.http", "detail": ""})
        return FileResponse(path, media_type="application/json")

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app


def main() -> None:
    import os

    import uvicorn

    uvicorn.run(
        create_app(),
        host=os.environ.get("HOST", "0.0.0.0"),  # noqa: S104 - inside a container
        port=int(os.environ.get("PORT", "8080")),
        proxy_headers=True,
        # X-Forwarded-* is believed only from these addresses (comma-separated, CIDR
        # allowed): anyone else reaching the port could otherwise pose as anybody.
        forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"),
        log_level="info",
        log_config=log_config(),
    )


if __name__ == "__main__":
    main()
