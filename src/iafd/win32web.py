"""HTTP routes of the automated Win32 applications.

A person creates an automated application, or completes one, through the review screen
the tool already has: ``start`` resolves the source on the server (a link from the page
is never downloaded as such), downloads and reads the installer in a job of that person,
and fills the form from the installer, the source and the settings given before. The
review screen publishes it; ``remember`` then keeps (or moves on) the automation, pinning
the signer and the site of this file. Every route that changes something proves an Intune
role first (``intunerole``), like the other local settings.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

from fastapi import Body, FastAPI, HTTPException, Request

from . import win32form, win32record
from .appmodel import FormError
from .auth import Session
from .automationstore import AutomationStore
from .graph import Graph, GraphError
from .jobs import Job
from .sources import SourceError, check_hash, choose_language, clean_languages
from .store import StoreError
from .win32tools import Sources

log = logging.getLogger("iafd.automations")

CONFIRMABLE = ("host_changed", "signer_renewed", "hash_unknown")
PUBLIC = ("name", "source", "app_id", "known", "pinned", "languages", "rollout", "guards", "state")


def _overrides(form: dict, proposed: dict, analysis: dict, version: str) -> dict:
    """What the person set that differs from the proposal, for every later version. The
    installer's file name in a command becomes a placeholder; a value that names this
    version otherwise is not kept (it would be wrong for the next one)."""
    file_name = str(analysis.get("file_name") or "")
    kept = {}
    for key in win32record.OVERRIDES:
        if key == "notifications" or key not in form or form[key] == proposed.get(key):
            continue
        value = form[key]
        if isinstance(value, str):
            if file_name and file_name in value:
                value = value.replace(file_name, win32form.INSTALLER)
            if version and version in value:
                continue
        kept[key] = value
    return kept


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass
class Win32Web:
    store: AutomationStore
    sources: Sources
    fetch: Callable  # (url, folder, job) -> DownloadResult
    signer: Callable
    make_graph: Callable[[Session], Graph]

    # ------------------------------------------------------------------ helpers

    def default_languages(self) -> tuple[str, ...]:
        return tuple(self.store.settings().get("languages") or ())

    def record(self, automation_id: str) -> dict:
        found = self.store.win32_record(automation_id) if win32record.is_id(automation_id) else None
        if found is None:
            raise HTTPException(404, {"code": "error.automation_not_found", "detail": ""})
        return found

    def follower(self, app_id: str) -> str:
        """The automation that follows this application, or ""."""
        for automation_id, record in self.store.win32_records().items():
            if app_id and app_id in (record["app_id"], *record["lineage"]):
                return automation_id
        return ""

    def public(self, automation_id: str, record: dict) -> dict:
        return {
            "id": automation_id,
            "enabled": self.store.is_enabled(automation_id),
            **{key: record[key] for key in PUBLIC},
            "overrides": sorted(record["overrides"]),
        }

    # ------------------------------------------------------------------ analysis

    def prepare(self, job: Job, source: dict, languages: list[str] | None, automation_id: str):
        """The download of a job: the source's latest release, checked against its hash."""
        chosen = tuple(languages) if languages is not None else self.default_languages()
        release = self.sources.resolve(source, chosen)
        result = self.fetch(release.url, job)
        check_hash(release, result.sha256)
        job.data["automation"] = {
            "id": automation_id,
            "source": source,
            "languages": languages,
            "version": release.version,
            "url": release.url,
            "hints": dict(release.hints),
            "hash_known": release.hash_known,
            "sha256": result.sha256.casefold(),
            "host": (urlsplit(result.source or release.url).hostname or "").casefold(),
        }
        return result

    def after_analysis(self, job: Job) -> None:
        """Fill the review from the source and the settings given before; say what the
        page shows about the release."""
        auto = job.data.get("automation")
        if auto is None:
            return
        analysis, existing = job.data["analysis"], job.data.get("existing")
        overrides = {}
        if auto["id"]:
            record = self.store.win32_record(auto["id"])
            if record is None:
                raise FormError("error.automation_not_found")
            overrides = record["overrides"]
        form = win32form.build(
            analysis, existing, auto["hints"], overrides, version=auto["version"]
        )
        for key in ("mode", "rollout", "supersedence_type"):
            form.pop(key, None)
        signer = self.signer(job.data["path"], analysis.get("kind", ""))
        auto["signer"] = (
            None
            if signer is None
            else {"subject": signer.subject[:1000], "spki_sha256": signer.spki_sha256}
        )
        auto["version"] = auto["version"] or str(analysis.get("version") or "")
        job.result = {
            **job.result,
            "form": {**job.result["form"], **form},
            "automation": {
                "id": auto["id"],
                "source": auto["source"],
                "version": auto["version"],
                "host": auto["host"],
                "hash_known": auto["hash_known"],
                "signer": auto["signer"]["subject"] if auto["signer"] else "",
                "missing": win32form.missing(form, analysis, existing),
            },
        }

    # ------------------------------------------------------------------ after a publication

    def remember(self, job: Job, form: dict, graph: Graph, login: str) -> str | None:
        """Keep the automation of an application a person just published from its review,
        when they asked for it (``form["automate"]``). Its id, or None."""
        auto = job.data.get("automation")
        outcome = (job.result or {}).get("outcome") or {}
        if auto is None or form.get("automate") is not True or not outcome.get("app_id"):
            return None
        analysis, existing = job.data["analysis"], job.data.get("existing")
        new_id = outcome["app_id"]
        proposed = win32form.build(analysis, existing, auto["hints"], {}, version=auto["version"])
        overrides = _overrides(form, proposed, analysis, auto["version"])
        try:
            snapshot = graph.get_app(new_id)
        except GraphError:
            snapshot = None
        previous = self.store.win32_record(auto["id"]) if auto["id"] else None
        if auto["id"] and previous is None:
            return None  # forgotten during the review: not made again
        if previous is None and existing is not None and self.follower(existing["id"]):
            return None  # another automation follows this application already
        automation_id = auto["id"] or win32record.new_id(form.get("display_name") or "app")
        now = _now_iso()
        lineage = [*(previous["lineage"] if previous else ([existing["id"]] if existing else []))]
        pilot = form.get("rollout") == "pilot"
        record = {
            **(previous or {}),
            "name": str(form.get("display_name") or "")[:200],
            "source": auto["source"],
            "app_id": new_id,
            "lineage": [*lineage, new_id][-win32record.MAX_LINEAGE :],
            "known": {"version": auto["version"], "sha256": auto["sha256"], "host": auto["host"]},
            "pinned": {"signer": auto["signer"], "host": auto["host"]},
            # The review showed the overrides kept so far: what it ends with replaces them.
            "overrides": overrides,
            "languages": auto["languages"],
            "snapshot": snapshot if snapshot and snapshot.get("id") == new_id else None,
            "state": {
                "status": "pilot" if pilot else "ok",
                "pending": None,
                "pilot_since": now if pilot else "",
                "published": [*(previous["state"]["published"] if previous else []), now],
                "last_error": "",
            },
        }
        try:
            self.store.save_win32(automation_id, record, login, now)
        except StoreError:
            # Without the snapshot (too large), rather than without the automation.
            self.store.save_win32(automation_id, {**record, "snapshot": None}, login, now)
        job.result = {**job.result, "automation_id": automation_id}
        return automation_id


def register(
    app: FastAPI,
    web: Win32Web,
    current: Callable[[Request], Session],
    apps_role: Callable[[Session], Session],
    write_role: Callable[[Session], Session],
    start_analysis: Callable[..., Job],
    updatable_app: Callable[[Session, str], None],
) -> None:
    @app.get("/api/sources/winget")
    def winget_search(request: Request, q: str = "") -> dict:
        current(request)
        return {"items": web.sources.index.search(q[:100])}

    @app.get("/api/sources/winget/editions")
    def winget_editions(request: Request, id: str = "", languages: str | None = None) -> dict:  # noqa: A002
        current(request)
        found = web.sources.index.editions(id[:128])
        if found is None:
            raise HTTPException(404, {"code": "error.source_not_found", "detail": ""})
        preferred = clean_languages(languages) if languages is not None else web.default_languages()
        return {**found, "chosen": choose_language(found, tuple(preferred))}

    @app.get("/api/automations/win32")
    def win32_list(request: Request) -> dict:
        apps_role(current(request))
        records = web.store.win32_records()
        return {"items": [web.public(key, value) for key, value in records.items()]}

    @app.get("/api/automations/win32/{automation_id}")
    def win32_get(request: Request, automation_id: str) -> dict:
        apps_role(current(request))
        return web.public(automation_id, web.record(automation_id))

    @app.post("/api/automations/win32/start")
    def win32_start(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        """Prepare a review: of a new automated application (``source``), or of the
        pending version of one (``automation_id``)."""
        session = apps_role(current(request))
        automation_id = str(body.get("automation_id") or "")
        if automation_id:
            record = web.record(automation_id)
            source, languages, app_id = record["source"], record["languages"], record["app_id"]
        else:
            try:
                source = win32record.clean_source(body.get("source"))
            except SourceError as exc:
                raise HTTPException(400, {"code": exc.code, "detail": ""}) from exc
            raw = body.get("languages")
            languages = None if raw is None else list(clean_languages(raw))
            app_id = str(body.get("app_id") or "")
            if app_id and web.follower(app_id):
                raise HTTPException(409, {"code": "error.automation_exists", "detail": ""})
        if app_id:
            updatable_app(session, app_id)

        def fetch(job: Job):
            return web.prepare(job, source, languages, automation_id)

        return start_analysis(session, app_id, fetch, after=web.after_analysis).public()

    @app.put("/api/automations/win32/{automation_id}")
    def win32_update(request: Request, automation_id: str, body: dict = Body(...)) -> dict:  # noqa: B008
        write_role(current(request))
        web.record(automation_id)
        allowed = {"name", "languages", "rollout", "guards"}
        if not isinstance(body, dict) or set(body) - allowed:
            raise HTTPException(400, {"code": win32record.BAD, "detail": ""})
        changes = dict(body)
        try:
            if changes.get("languages") is not None:
                changes["languages"] = list(clean_languages(changes["languages"]))
            kept = web.store.update_win32(automation_id, lambda current: {**current, **changes})
        except (SourceError, StoreError) as exc:
            raise HTTPException(400, {"code": win32record.BAD, "detail": ""}) from exc
        if kept is None:
            raise HTTPException(404, {"code": "error.automation_not_found", "detail": ""})
        return web.public(automation_id, kept)

    @app.post("/api/automations/win32/{automation_id}/confirm")
    def win32_confirm(request: Request, automation_id: str, body: dict = Body(default={})) -> dict:  # noqa: B008
        """A person accepts what the check could not: another site, a renewed certificate,
        a file the source gives no SHA-256 for. The next sign-in publishes it."""
        write_role(current(request))
        web.record(automation_id)
        seen = body if isinstance(body, dict) else {}

        def confirmed(current: dict) -> dict:
            state, pending = current["state"], current["state"]["pending"]
            if (
                state["status"] != "needs_info"
                or pending is None
                or pending["reason"] not in CONFIRMABLE
                or pending["missing"]
                # The version the person saw: the timer may have prepared another since.
                or pending["version"] != seen.get("version")
                or pending["sha256"] != seen.get("sha256")
                or (pending["reason"] == "host_changed" and not pending["host"])
            ):
                raise HTTPException(
                    409, {"code": "error.automation_nothing_to_confirm", "detail": ""}
                )
            pinned = dict(current["pinned"])
            if pending["reason"] == "host_changed":
                pinned["host"] = pending["host"]
            if pending["reason"] == "signer_renewed":
                pinned["signer"] = pending["signer"]
            ready = {**state, "status": "ready", "pending": {**pending, "reason": ""}}
            return {**current, "pinned": pinned, "state": ready}

        kept = web.store.update_win32(automation_id, confirmed)
        if kept is None:
            raise HTTPException(404, {"code": "error.automation_not_found", "detail": ""})
        return web.public(automation_id, kept)

    @app.delete("/api/automations/win32/{automation_id}")
    def win32_forget(request: Request, automation_id: str) -> dict:
        """Forget the automation; the application stays in Intune as it is."""
        write_role(current(request))
        web.record(automation_id)
        web.store.forget(automation_id)
        return {"ok": True}
