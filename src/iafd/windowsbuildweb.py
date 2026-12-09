"""HTTP routes of the Windows build policy (sub-tab **Windows** of **Updates**).

Every route needs the ``windows_build`` section (``DeviceManagementConfiguration.ReadWrite.All``
and the device inventory). The work itself is in ``windowsbuildflow``, shared with the daily
check; the update catalog and the inventory are kept a few minutes per session. Changing the
settings writes nothing to Intune (it reads the catalog only to check a version new to the
tool), so it first proves an Intune role (``intunerole``).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import Body, FastAPI, HTTPException, Request

from . import healthscripts, sessioncache, windowsbuild
from . import windowsbuildflow as flow
from .auth import Session
from .config import missing_permissions
from .graph import Graph, GraphError
from .store import WindowsBuildStore
from .updatesweb import with_graph

log = logging.getLogger("iafd.windowsbuild")

CATALOG_KEY = "windows_build:catalog"
DEVICES_KEY = "windows_build:devices"
VERSION = re.compile(r"\d{2}H\d", re.ASCII)


def _unknown_version() -> HTTPException:
    return HTTPException(400, {"code": "error.windows_build_unknown_version", "detail": ""})


def _sources(session: Session, graph: Graph, refresh: bool) -> tuple[dict, dict]:
    """The cached entries ``{"at", "items"}`` of the catalog and of the inventory."""
    catalog = sessioncache.cached(session, CATALOG_KEY, refresh, graph.windows_update_catalog)
    devices = sessioncache.cached(session, DEVICES_KEY, refresh, graph.managed_devices)
    return catalog, devices


def _forget(session: Session) -> None:
    sessioncache.forget(session, CATALOG_KEY, DEVICES_KEY)


def _assignments(session: Session, graph: Graph, policy_id: str) -> list[dict] | None:
    """The assignments of the policy as the target editor shows them, with group names
    when the app registration lets the tool read them; None when they cannot be read
    (the rest of the page still answers)."""
    try:
        assignments = graph.compliance_policy_assignments(policy_id)
    except GraphError as exc:
        log.warning("assignments of policy %s not read: %s", policy_id, exc)
        return None
    can_read = not missing_permissions("group_picker", session.permissions)
    described = []
    for item in assignments:
        found = healthscripts.describe_assignment(item)
        target = {key: found[key] for key in ("type", "id", "filter_id", "filter_type")}
        target["name"] = ""
        if can_read and target["id"] and healthscripts.GUID.fullmatch(target["id"]):
            try:
                target["name"] = graph.group_name(target["id"])
            except GraphError:
                pass  # the id is shown instead
        described.append(target)
    return described


def _page(session: Session, graph: Graph, st: dict, store: WindowsBuildStore) -> dict:
    policy = st["policy"]
    return {
        "settings": st["settings"],
        "versions": st["versions"],
        "versions_defaulted": st["versions_defaulted"],
        "policy": {
            "id": policy["id"] if policy else st["settings"]["policy_id"],
            "exists": policy is not None,
            "marked": policy is not None and windowsbuild.is_ours(policy),
            "deleted": st["deleted"],
            "name": str(policy.get("displayName") or "") if policy else "",
            "assignments": _assignments(session, graph, policy["id"]) if policy else [],
        },
        "rows": st["rows"],
        "other_windows_11": st["other_windows_11"],
        "not_reported": st["not_reported"],
        "not_windows_11": st["not_windows_11"],
        "catalog_versions": st["catalog_versions"],
        "history": store.history(),
    }


def register(
    app: FastAPI,
    current: Callable[[Request], Session],
    allowed: Callable[[Session, str], Session],
    identifier: Callable[[str], str],
    make_graph: Callable[[Session], Graph],
    store: WindowsBuildStore,
    write_role: Callable[[Session, str], Session],
) -> None:
    def session_of(request: Request) -> Session:
        return allowed(current(request), "windows_build")

    def with_state(session: Session, refresh: bool, work: Callable[[Graph, dict], dict]):
        """Run ``work`` with the state of the policy, from the cached catalog and inventory."""

        def run(graph: Graph) -> dict:
            catalog, devices = _sources(session, graph, refresh)
            st = flow.state(
                graph, store, datetime.now(UTC), catalog=catalog["items"], devices=devices["items"]
            )
            return work(graph, {**st, "fetched_at": min(catalog["at"], devices["at"])})

        return with_graph(make_graph, session, run)

    def catalog_of(session: Session) -> list[dict]:
        """The update catalog kept for the session, read from Graph when it is not."""
        return with_graph(
            make_graph,
            session,
            lambda graph: sessioncache.cached(
                session, CATALOG_KEY, False, graph.windows_update_catalog
            ),
        )["items"]

    def cached_sources(session: Session, graph: Graph) -> dict:
        catalog, devices = _sources(session, graph, False)
        return {"catalog": catalog["items"], "devices": devices["items"]}

    @app.get("/api/windows-build")
    def windows_build(request: Request, refresh: bool = False) -> dict:
        session = session_of(request)
        return with_state(
            session,
            refresh,
            lambda graph, st: {
                **_page(session, graph, st, store),
                "fetched_at": st["fetched_at"],
            },
        )

    @app.get("/api/windows-build/devices")
    def windows_build_devices(request: Request, version: str = "") -> dict:
        session = session_of(request)
        if not VERSION.fullmatch(version):
            raise _unknown_version()

        def work(_graph: Graph, st: dict) -> dict:
            found = flow.below(st, version)
            if found is None:
                raise _unknown_version()
            return found

        return with_state(session, False, work)

    @app.put("/api/windows-build/settings")
    def windows_build_settings(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        session = session_of(request)
        # Only stored here, then applied by the daily check with the token of whichever
        # administrator signs in next: the caller must hold a role that may change and
        # assign compliance policies.
        write_role(session, "windows_build")
        if isinstance(body, dict):
            # A version the catalog does not list would only make an empty row.
            flow.check_versions(store, body.get("versions"), lambda: catalog_of(session))
        now = datetime.now(UTC)
        return {"settings": flow.change_settings(store, session.login, now, body)}

    @app.post("/api/windows-build/policy")
    def windows_build_create(request: Request) -> dict:
        session = session_of(request)

        def work(graph: Graph) -> dict:
            sources = cached_sources(session, graph)
            entry = flow.create(graph, store, session.login, datetime.now(UTC), **sources)
            return {"policy_id": entry["policy_id"], "entry": entry}

        try:
            return with_graph(make_graph, session, work)
        finally:
            _forget(session)

    @app.put("/api/windows-build/policy/assignments")
    def windows_build_assign(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        session = session_of(request)
        targets = body.get("targets") if isinstance(body, dict) else None

        def work(graph: Graph) -> dict:
            # The targets are checked before any Graph call.
            entry = flow.assign(graph, store, session.login, datetime.now(UTC), targets)
            return {"assigned": len(entry["targets"]), "entry": entry}

        return with_graph(make_graph, session, work)

    @app.post("/api/windows-build/apply")
    def windows_build_apply(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        """Without ``confirm``: the preview. With ``"confirm": true`` and the ``digest`` of
        that preview: the apply, refused when it would no longer write what was shown."""
        session = session_of(request)
        if not (isinstance(body, dict) and body.get("confirm") is True):
            return with_state(session, False, lambda _graph, st: {"preview": flow.preview(st)})
        expected = str(body.get("digest") or "")

        def work(graph: Graph) -> dict:
            sources = cached_sources(session, graph)
            now = datetime.now(UTC)
            entry = flow.apply(
                graph, store, session.login, False, now, True, expected=expected, **sources
            )
            return {"entry": entry}

        try:
            return with_graph(make_graph, session, work)
        finally:
            _forget(session)
