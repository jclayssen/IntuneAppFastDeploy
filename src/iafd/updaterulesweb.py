"""HTTP routes that push winget updates and follow the rules they make.

A push names, per package, the devices picked in the Updates section. Everything the
browser sends is checked against the aggregate of the collectors before the job starts:
the version pushed and the package name come from that aggregate, never from the browser.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable

from fastapi import Body, FastAPI, HTTPException, Request

from . import inventory, sessioncache, updatepush, updaterule, updatesweb, winget
from .auth import Session
from .graph import Graph, GraphError
from .jobs import Job, JobManager
from .store import UpdateStore
from .updaterule import UpdateError

MAX_PACKAGES = 20
MAX_DEVICES = 2000
PORTAL = "https://intune.microsoft.com/#view/Microsoft_Intune_Apps/SettingsMenu/~/0/appId/"


def _device_ids(raw: object) -> list[str]:
    """Lower-cased managed device ids, duplicates collapsed, in the order given."""
    if not isinstance(raw, list) or not raw:
        raise UpdateError("error.updates_bad_devices")
    if len(raw) > MAX_DEVICES:
        raise UpdateError("error.updates_too_many_devices")
    picked: dict[str, None] = {}
    for value in raw:
        try:
            picked[inventory.safe_id(value if isinstance(value, str) else "").lower()] = None
        except ValueError as exc:
            raise UpdateError("error.updates_bad_devices") from exc
    return list(picked)


def _requested(raw: object) -> list[tuple[str, str, list[str]]]:
    """The packages of a push body as ``(package id, scope, device ids)``, checked."""
    if not isinstance(raw, list) or not raw or not all(isinstance(p, dict) for p in raw):
        raise UpdateError("error.updates_bad_packages")
    if len(raw) > MAX_PACKAGES:
        raise UpdateError("error.updates_too_many")
    seen: set[tuple[str, str]] = set()
    requested = []
    for entry in raw:
        try:
            package_id = winget.package_id(entry.get("id"))
        except ValueError as exc:
            raise UpdateError("error.updates_bad_id") from exc
        scope = entry.get("scope")
        if not isinstance(scope, str) or scope not in winget.SCOPES:
            raise UpdateError("error.updates_bad_scope")
        key = (package_id.casefold(), scope)
        if key in seen:
            raise UpdateError("error.updates_duplicate")
        seen.add(key)
        requested.append((package_id, scope, _device_ids(entry.get("device_ids"))))
    return requested


def _target(package: dict, rows: list[dict]) -> str:
    """The version a package is pushed to, from the rows of the devices pushed.

    Machine scope: the highest version reported. User scope: the report comes from a
    collector the signed-in user controls, so one user claiming an inflated version must
    not make Detect fail on every device of the rule: the most common version among the
    devices pushed wins (on a tie, the higher one).
    """
    if package["scope"] != "user":
        return package["available"]
    counts = Counter(str(row.get("available", "")) for row in rows)
    most = max(counts.values())
    return winget.max_version(version for version, count in counts.items() if count == most)


def _planned(items: dict, requested: list[tuple[str, str, list[str]]]) -> list[dict]:
    """Each package as the aggregate knows it, with the device ids picked and its target."""
    packages = {package["key"]: package for package in items["packages"]}
    planned = []
    for package_id, scope, device_ids in requested:
        key = f"{scope}|{package_id.casefold()}"
        package = packages.get(key)
        if package is None:
            raise UpdateError("error.updates_unknown_package")
        rows = items["devices"].get(key, [])
        reported = {str(d.get("device_id", "")).lower() for d in rows}
        if not set(device_ids) <= reported:
            raise UpdateError("error.updates_unknown_device")
        picked = set(device_ids)
        pushed = [d for d in rows if str(d.get("device_id", "")).lower() in picked]
        target = _target(package, pushed)
        planned.append({"package": package, "device_ids": device_ids, "target": target})
    return planned


def _unknown_device(package: dict) -> dict:
    """The result of a package whose device Intune no longer lists, shaped as push_all's."""
    return {
        "id": package["id"],
        "scope": package["scope"],
        "state": "failed",
        "error": {"code": "error.updates_unknown_device", "detail": ""},
    }


def _push(graph: Graph, rules: UpdateStore, planned: list[dict], user: str, job: Job) -> list[dict]:
    """Push the planned packages; results in the order of the request."""
    managed = {str(d.get("id", "")).casefold(): d for d in graph.managed_devices()}
    failed: dict[int, dict] = {}
    items: list[tuple[int, updatepush.PushItem]] = []
    for index, plan in enumerate(planned):
        package = plan["package"]
        devices = [managed.get(device_id) for device_id in plan["device_ids"]]
        if None in devices:
            failed[index] = _unknown_device(package)
            continue
        fields = ("id", "deviceName", "azureADDeviceId")
        item = updatepush.PushItem(
            package["id"],
            package["scope"],
            plan["target"],
            package["name"],
            tuple({field: device.get(field) for field in fields} for device in devices),
        )
        items.append((index, item))

    def merged(pushed: list[dict]) -> list[dict]:
        by_index = {**failed, **{index: r for (index, _), r in zip(items, pushed, strict=False)}}
        return [by_index[index] for index in sorted(by_index)]

    def on_result(pushed: list[dict]) -> None:
        job.result = {"packages": merged(pushed)}

    on_result([])
    pushed: list[dict] = []
    if items:
        pushed = updatepush.push_all(
            graph,
            rules,
            [item for _, item in items],
            user,
            job.work_dir,
            on_result,
            job.set_step,
            job.set_progress,
        )
    return merged(pushed)


def _results(graph: Graph, rule: dict) -> dict:
    """What Intune reports for the devices of a rule."""
    try:
        statuses = graph.device_statuses(rule["app_id"])
    except GraphError as exc:
        # The app may be gone (the daily check ends the rule) or the report refused.
        detail = "" if exc.status == 404 else f"{exc.code}: {exc.message}"
        return {"available": False, "detail": detail, "rows": [], "counts": {}, "waiting_for": []}
    return {"available": True, **updaterule.status_rows(statuses, rule.get("devices") or [])}


def register(
    app: FastAPI,
    current: Callable[[Request], Session],
    allowed: Callable[[Session, str], Session],
    identifier: Callable[[str], str],
    make_graph: Callable[[Session], Graph],
    jobs: JobManager,
    rules: UpdateStore,
) -> None:
    def update_rule(rule_id: str) -> dict:
        rule = rules.get(identifier(rule_id))
        if rule is None:
            raise HTTPException(404, {"code": "error.updates_rule_not_found", "detail": ""})
        return rule

    @app.post("/api/updates/push")
    def updates_push(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        session = allowed(allowed(current(request), "updates"), "device_groups")
        # Everything is checked before the job starts, so mistakes show at once.
        requested = _requested(body.get("packages"))
        # The session cache is read again once older than ``sessioncache.CACHE_TTL``.
        entry = updatesweb.entry_of(session, make_graph)
        planned = _planned(entry["items"], requested)
        job = jobs.create(session.user_id)

        def work(job: Job) -> None:
            graph = make_graph(session)
            try:
                job.result = {"packages": _push(graph, rules, planned, session.login, job)}
            finally:
                graph.close()
                sessioncache.forget(session, updatesweb.CACHE_KEY)

        jobs.run(job, work, final_state="done", busy_state="running")
        return job.public()

    @app.get("/api/updates/rules")
    def updates_rules(request: Request) -> dict:
        allowed(current(request), "updates")
        return {"rules": rules.all(), "ended": rules.ended()}

    @app.get("/api/updates/rules/{rule_id}")
    def updates_rule_detail(request: Request, rule_id: str) -> dict:
        session = allowed(current(request), "updates")
        rule = update_rule(rule_id)
        results = updatesweb.with_graph(make_graph, session, lambda graph: _results(graph, rule))
        return {
            "rule": rule,
            "results": results,
            "waiting_for": results["waiting_for"],
            "portal_url": PORTAL + rule["app_id"],
        }

    @app.post("/api/updates/rules/{rule_id}/finish")
    def updates_rule_finish(request: Request, rule_id: str) -> dict:
        session = allowed(current(request), "updates")
        rule = update_rule(rule_id)
        if rule.get("device_group"):
            allowed(session, "device_groups")
        try:
            ended = updatesweb.with_graph(
                make_graph,
                session,
                lambda graph: updatepush.finish_update(graph, rules, rule, session.login, "manual"),
            )
        finally:
            sessioncache.forget(session, updatesweb.CACHE_KEY)
        if ended is None:
            if rules.get(rule["id"]) is None:
                raise HTTPException(404, {"code": "error.updates_rule_not_found", "detail": ""})
            raise HTTPException(409, {"code": "error.updates_rule_changed", "detail": ""})
        return {"ok": True}
