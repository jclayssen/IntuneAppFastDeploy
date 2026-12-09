"""The publishing workflows: new app, new version (supersedence), in-place update."""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection
from datetime import UTC, datetime
from pathlib import Path

from . import appmodel, devicegroups, intunewin, inventory, protected, removal, updaterule
from .graph import Graph, GraphError
from .intunewin import Package
from .jobs import describe_error
from .store import (
    RemovalStore,
    RolloutStore,
    StoreError,
    UpdateStore,
    clean_notifications,
    clean_stage,
)

log = logging.getLogger("iafd.removals")
app_log = logging.getLogger("iafd.apps")

# Versions of one removal whose devices are read from Graph, one request each. A device
# user can make the inventory list many versions of a name; past this the devices are
# not known, so nothing is judged on them (the daily check keeps the rule).
MAX_VERSION_READS = 100

Step = Callable[[str], None]
Progress = Callable[[int, int], None]
RULE_CHANGED = "error.removal_rule_changed"


def _initial_assignments(
    graph: Graph, rollout: str, config: dict, previous_app_id: str | None
) -> list[dict]:
    """Who gets the freshly published app.

    ``pilot``: the pilot groups only. ``prod``: the production groups, or when
    none are configured the same assignments as the previous version.
    """
    notifications = config["notifications"]
    if rollout == "pilot":
        return appmodel.stage_assignments(config["pilot"], notifications)
    if rollout == "prod":
        assignments = appmodel.stage_assignments(config["pilot"], notifications)
        production = appmodel.stage_assignments(config["prod"], notifications)
        if not production and previous_app_id:
            # Copied as they are, with the settings they have in Intune.
            production = graph.assignments(previous_app_id)
        return appmodel.merge_assignments(assignments, production)
    return []


def check_rollout(form: dict, new_app: bool) -> None:
    """Refuse a badly formed rollout before anything is created in Intune."""
    clean_notifications(form.get("notifications"))
    if new_app:
        clean_stage(form.get("pilot"))
        clean_stage(form.get("prod"))


def publish_new(
    graph: Graph,
    store: RolloutStore,
    package: Package,
    analysis: dict,
    form: dict,
    step: Step,
    progress: Progress,
    saved_by: str | None = None,
    config_dir: Path | None = None,
) -> dict:
    body = appmodel.new_app_body(form, analysis)
    check_rollout(form, new_app=True)
    check_replace(form, config_dir)
    return publish_body(graph, store, package, body, form, step, progress, saved_by)


def publish_body(
    graph: Graph,
    store: RolloutStore,
    package: Package,
    body: dict,
    form: dict,
    step: Step,
    progress: Progress,
    saved_by: str | None = None,
) -> dict:
    """Create the application ``body`` describes, send its package, then save its groups
    (``form``: pilot, prod, notifications) and assign them as ``form["rollout"]`` says.
    The groups must have been checked (``check_rollout``)."""
    step("step.create")
    app = graph.create_app(body)
    app_id = app["id"]
    try:
        step("step.upload")
        version = graph.upload_content(app_id, package, progress)
        step("step.commit")
        graph.patch_app(app_id, {"@odata.type": appmodel.WIN32, "committedContentVersion": version})
    except Exception:
        _discard(graph, app_id)
        raise
    # The app is in Intune: from here a failure is a step left to do, not a failed
    # publication, which the review screen would let send again (a second app).
    outcome = {"app_id": app_id, "name": body["displayName"], "removed": []}
    try:
        config = store.set(
            app_id,
            body["displayName"],
            form.get("pilot"),
            form.get("prod"),
            form.get("notifications"),
            saved_by=saved_by,
        )
    except Exception as exc:  # noqa: BLE001 - reported in the outcome
        return {**outcome, "unfinished": _unfinished("step.groups", exc)}
    try:
        assignments = _initial_assignments(graph, form.get("rollout", "none"), config, None)
        if assignments:
            step("step.assign")
            graph.assign(app_id, assignments)
    except Exception as exc:  # noqa: BLE001 - reported in the outcome
        return {**outcome, "unfinished": _unfinished("step.assign", exc)}
    return outcome


def publish_supersede(
    graph: Graph,
    store: RolloutStore,
    package: Package,
    analysis: dict,
    form: dict,
    current: dict,
    step: Step,
    progress: Progress,
    keep_versions: int = 2,
    removals: RemovalStore | None = None,
    updates: UpdateStore | None = None,
    config_dir: Path | None = None,
    *,
    reviewed: Collection[str] = (),
) -> dict:
    """Create a new app that supersedes ``current`` and keep at most two versions.

    ``removals`` and ``updates``: the stored rules, whose applications are never deleted
    as an older version (without them, an application is known by its name only).
    ``reviewed``: the older versions the review screen listed, the only ones that may be
    deleted (if they are still older versions of ``current``); none by default.
    """
    current_id = current["id"]
    body = appmodel.clone_app_body(current, form, analysis)
    check_rollout(form, new_app=False)
    check_replace(form, config_dir)
    current_relationships = graph.relationships(current_id)
    step("step.create")
    app = graph.create_app(body)
    app_id = app["id"]
    try:
        step("step.upload")
        version = graph.upload_content(app_id, package, progress)
        step("step.commit")
        graph.patch_app(app_id, {"@odata.type": appmodel.WIN32, "committedContentVersion": version})
        step("step.supersede")
        # The new app inherits the dependencies of the current one, not its
        # own supersedence links (those point at versions about to be removed).
        relationships = [
            item
            for item in appmodel.outgoing_relationships(current_relationships)
            if item["@odata.type"] != appmodel.SUPERSEDENCE
        ]
        relationships.append(
            {
                "@odata.type": appmodel.SUPERSEDENCE,
                "targetId": current_id,
                "supersedenceType": "replace"
                if form.get("supersedence_type") == "replace"
                else "update",
            }
        )
        graph.update_relationships(app_id, relationships)
    except Exception:
        _discard(graph, app_id)
        raise

    # The app is in Intune and supersedes the current one: from here a failure is a step
    # left to do (see publish_new). The groups still follow the new version, and no older
    # version is deleted while its successor is not assigned as it should be.
    unfinished = None
    try:
        config = store.get(current_id)
        if clean_notifications(form.get("notifications")) not in (None, config["notifications"]):
            # Saved on the current app first: the record then moves to the new version.
            config = store.set(
                current_id,
                config["name"] or current.get("displayName", ""),
                config["pilot"],
                config["prod"],
                form["notifications"],
            )
        assignments = _initial_assignments(graph, form.get("rollout", "prod"), config, current_id)
        if assignments:
            step("step.assign")
            graph.assign(app_id, assignments)
    except Exception as exc:  # noqa: BLE001 - reported in the outcome
        unfinished = _unfinished("step.assign", exc)
    try:
        store.move(current_id, app_id, body["displayName"])
    except Exception as exc:  # noqa: BLE001 - reported in the outcome
        unfinished = unfinished or _unfinished("step.groups", exc)
    if unfinished:
        return {
            "app_id": app_id,
            "name": body["displayName"],
            "removed": [],
            "cleanup_failed": [],
            "unfinished": unfinished,
        }

    removed: list[dict] = []
    failed: list[dict] = []
    not_reviewed: list[dict] = []
    if form.get("cleanup_old", True) and keep_versions <= 2:
        # Only what the review listed and is still an older version (read when this
        # publication started): one superseded since the review stays, superseded by the
        # current version, and is named in the outcome (the chain of versions grows).
        older = appmodel.older_versions(current_relationships)
        unlisted = [item for item in older if item.get("targetId") not in reviewed]
        not_reviewed = [_old(item) for item in unlisted]
        if unlisted:
            app_log.info(
                "publication: older version(s) not shown at the review kept: %s", _names(unlisted)
            )
        older = [item for item in older if item.get("targetId") in reviewed]
        if older:
            step("step.cleanup")
            removed, failed = _clean_older(
                graph, store, current_id, current_relationships, older, removals, updates
            )
    return {
        "app_id": app_id,
        "name": body["displayName"],
        "removed": removed,
        "cleanup_failed": failed,
        "kept_not_reviewed": not_reviewed,
    }


def publish_inplace(
    graph: Graph,
    package: Package,
    analysis: dict,
    form: dict,
    current: dict,
    step: Step,
    progress: Progress,
    config_dir: Path | None = None,
) -> dict:
    """Replace the installer of the existing app. Assignments are untouched."""
    app_id = current["id"]
    # Validate the form before sending a single byte.
    appmodel.inplace_patch(current, form, analysis, "pending")
    check_replace(form, config_dir)
    step("step.upload")
    version = graph.upload_content(app_id, package, progress)
    step("step.commit")
    graph.patch_app(app_id, appmodel.inplace_patch(current, form, analysis, version))
    return {"app_id": app_id, "name": form.get("display_name", ""), "removed": []}


def promote(graph: Graph, store: RolloutStore, app_id: str) -> dict:
    """Add the production groups to an app that is in its pilot phase.

    Without configured production groups, the assignments of the previous
    version are used.
    """
    production = production_assignments(graph, store.get(app_id), app_id)
    if not production:
        raise appmodel.FormError("error.no_production_groups")
    merged = appmodel.merge_assignments(graph.assignments(app_id), production)
    graph.assign(app_id, merged)
    return {"assignments": len(merged)}


def production_assignments(graph: Graph, config: dict, app_id: str) -> list[dict]:
    """The production groups, or when none are saved whoever had the previous version."""
    production = appmodel.stage_assignments(config["prod"], config["notifications"])
    if not production:
        for item in appmodel.older_versions(graph.relationships(app_id)):
            production += graph.assignments(item["targetId"])
    return production


def apply_groups(graph: Graph, store: RolloutStore, app_id: str) -> dict:
    """Make the assignments of an app in Intune match its saved groups, now.

    Adds what is missing, changes the intent where it differs and removes the
    install assignments that are no longer saved. Removals (uninstall) and
    exclusions are kept. While production is not live, only the pilot is applied.
    An app whose groups were never saved in the tool is left alone.
    """
    if not store.has(app_id):
        raise appmodel.FormError("error.nothing_to_apply")
    config = store.get(app_id)
    current = graph.assignments(app_id)
    pilot = appmodel.stage_assignments(config["pilot"], config["notifications"])
    production = production_assignments(graph, config, app_id)
    plan = appmodel.sync_assignments(current, appmodel.wanted_for_sync(pilot, production, current))
    if not (plan["added"] or plan["removed"] or plan["changed"]):
        raise appmodel.FormError("error.nothing_to_apply")
    graph.assign(app_id, plan["result"])
    return {"assignments": len(plan["result"])}


# --------------------------------------------------------------------------- deletion


def delete_app(
    graph: Graph,
    store: RolloutStore,
    removals: RemovalStore,
    app_id: str,
    typed: str,
    updates: UpdateStore | None = None,
) -> dict:
    """Delete an application from Intune once its exact name was typed.

    Intune uninstalls nothing: the devices keep the software. Intune deletes no app
    linked by supersedence or dependency, on either side (seen on a real tenant), so
    the links go first: the apps this one supersedes or depends on, and its place in
    the newer versions that supersede it. An app another one depends on is refused,
    since dropping that dependency would change how the other app installs. When
    Intune refuses the deletion, the links are put back.
    """
    app = graph.get_app(app_id)
    if app.get("@odata.type") not in (appmodel.WIN32, None):
        raise appmodel.FormError("error.not_win32")
    name = str(app.get("displayName") or "").strip()
    # Typed confirmation, checked here and not only in the interface.
    if not name or str(typed or "").strip() != name:
        raise appmodel.FormError("error.app_confirm")
    # Its rule would lose its application: a rule is ended from Removals.
    if is_rule_app(app, removals):
        raise appmodel.FormError("error.app_is_removal")
    # Only a stored rule holds it: an app left behind by a rule no longer stored can go.
    if updates is not None and (update_rule_of(app, updates) or {}).get("id"):
        raise appmodel.FormError("error.app_is_update")
    relationships = graph.relationships(app_id)
    needed_by = _incoming(relationships, appmodel.DEPENDENCY)
    if needed_by:
        raise appmodel.FormError("error.app_needed_by", _names(needed_by))
    newer = _incoming(relationships, appmodel.SUPERSEDENCE)
    for item in newer:
        _check_id(item.get("targetId"))
    own = appmodel.outgoing_relationships(relationships)
    # Each app touched, with its links before. Noted before the change is sent: Intune
    # may apply a change and still answer an error, and sending the same links back
    # changes nothing.
    changed: list[tuple[str, list[dict]]] = []
    try:
        if own:
            changed.append((app_id, own))
            graph.update_relationships(app_id, [])
        for item in newer:
            theirs = graph.relationships(item["targetId"])
            changed.append((item["targetId"], appmodel.outgoing_relationships(theirs)))
            graph.update_relationships(
                item["targetId"], appmodel.outgoing_relationships(theirs, {app_id})
            )
        graph.delete_app(app_id)
    except Exception:
        _relink(graph, changed)
        raise
    try:
        store.delete(app_id)
    except StoreError:
        # The app is gone from Intune: its record left behind is only unused.
        app_log.warning(
            "application %s deleted, but its groups were not removed from the config folder",
            app_id,
        )
    return {"deleted": app_id, "name": name, "unlinked": [_old(item) for item in newer]}


def is_rule_app(app: dict, removals: RemovalStore | None) -> bool:
    """Whether an Intune app belongs to a removal rule, by its name or by a stored rule."""
    return removal.is_removal_app(appmodel.summarize(app)) or any(
        rule.get("app_id") == app.get("id") for rule in (removals.all() if removals else [])
    )


def refuse_rule_app(app: dict, removals: RemovalStore | None, updates: UpdateStore | None) -> None:
    """Refuse to change the application of a removal or winget update rule from its page:
    the rule assigns it and ends it (from Removals, from Updates)."""
    if is_rule_app(app, removals):
        raise appmodel.FormError("error.app_is_removal")
    if update_rule_of(app, updates) is not None:
        raise appmodel.FormError("error.app_is_update")


def check_app_removal(app: dict, typed: object, config_dir: Path) -> None:
    """Before Intune uninstalls an application from devices: its exact name typed, and not
    a program of the protected list. Checked here, not only in the interface."""
    name = str(app.get("displayName") or "").strip()
    if not name or str(typed or "").strip() != name:
        raise appmodel.FormError("error.app_confirm")
    if protected.blocked([name], protected.load_extra(config_dir)):
        error = removal.RemovalError("error.removal_protected")
        error.detail = name
        raise error


def update_rule_of(app: dict, updates: UpdateStore | None) -> dict | None:
    """The winget update rule an Intune app belongs to, or None for any other app.

    ``{"id": rule id}`` when a stored rule names the app (renamed in the portal or not),
    ``{"id": None}`` when only its publisher and name say so (a rule this instance lacks).
    """
    rules = updates.all() if updates is not None else []
    stored = next((rule for rule in rules if rule.get("app_id") == app.get("id")), None)
    if stored is not None:
        return {"id": stored.get("id")}
    return {"id": None} if updaterule.is_update_app(appmodel.summarize(app)) else None


def dependencies(relationships: list[dict]) -> list[dict]:
    """The apps this one depends on (installed before it)."""
    return [
        _old(item)
        for item in relationships
        if item.get("@odata.type") == appmodel.DEPENDENCY and item.get("targetType") == "child"
    ]


def _incoming(relationships: list[dict], kind: str) -> list[dict]:
    """Links of another app that point at this one (supersedes it, depends on it)."""
    return [
        item
        for item in relationships
        if item.get("@odata.type") == kind and item.get("targetType") == "parent"
    ]


def _names(items: list[dict]) -> str:
    return ", ".join(
        f"{item.get('targetDisplayName', '')} {item.get('targetDisplayVersion') or ''}".strip()
        for item in items
    )


def _check_id(value: object) -> None:
    """An identifier read from Graph goes back into a Graph URL: it must look like one."""
    try:
        inventory.safe_id(str(value or ""))
    except ValueError as exc:
        raise appmodel.FormError("error.bad_id") from exc


def _clean_older(
    graph: Graph,
    store: RolloutStore,
    current_id: str,
    current_relationships: list[dict],
    older: list[dict],
    removals: RemovalStore | None = None,
    updates: UpdateStore | None = None,
) -> tuple[list[dict], list[dict]]:
    """Delete the versions ``current_id`` supersedes; returns (removed, failed).

    Their identifiers come from Graph and go back into Graph URLs: one that does not look
    like one is left alone. One another app depends on is kept (Intune refuses it), and so
    is the application of a removal or update rule (its rule ends it). The supersedence of
    a version that is not deleted is put back on the current one.
    """
    removed: list[dict] = []
    failed: list[dict] = []
    candidates: list[dict] = []
    for item in older:
        try:
            _check_id(item.get("targetId"))
        except appmodel.FormError as exc:
            failed.append(_old(item, exc))
        else:
            candidates.append(item)
    if not candidates:
        return removed, failed
    try:
        graph.update_relationships(
            current_id,
            appmodel.outgoing_relationships(
                current_relationships, {item["targetId"] for item in candidates}
            ),
        )
    except GraphError as exc:
        return removed, failed + [_old(item, exc) for item in candidates]
    for item in candidates:
        try:
            needed_by = _incoming(graph.relationships(item["targetId"]), appmodel.DEPENDENCY)
            if needed_by:
                raise appmodel.FormError("error.app_needed_by", _names(needed_by))
            _delete_unlinked(graph, item["targetId"], removals, updates)
            store.delete(item["targetId"])
            removed.append(_old(item))
        except (GraphError, appmodel.FormError) as exc:
            failed.append(_old(item, exc))
    tried = {item["targetId"] for item in candidates}
    if any(item["id"] in tried for item in failed):
        # Still in Intune: it stays superseded by the version it was.
        deleted = {item["id"] for item in removed}
        _relink(
            graph,
            [(current_id, appmodel.outgoing_relationships(current_relationships, deleted))],
        )
    return removed, failed


def _unfinished(step: str, exc: Exception) -> dict:
    """A step left to do after the app was made in Intune, with a translation key."""
    error = describe_error(exc)
    app_log.warning(
        "publication: %s did not go through (%s)", step, error["detail"] or error["code"]
    )
    return {"step": step, "code": error["code"], "detail": error["detail"]}


def _delete_unlinked(
    graph: Graph,
    app_id: str,
    removals: RemovalStore | None = None,
    updates: UpdateStore | None = None,
) -> None:
    """Delete an app once its own links are dropped: Intune deletes no app that has some.

    Its own links are the apps it supersedes or depends on; they are put back when the
    deletion is refused. The application of a removal or update rule is refused first: a
    supersedence set by hand in the portal must not take it from its rule.
    """
    refuse_rule_app(graph.get_app(app_id), removals, updates)
    own = appmodel.outgoing_relationships(graph.relationships(app_id))
    changed = [(app_id, own)] if own else []
    try:
        if own:
            graph.update_relationships(app_id, [])
        graph.delete_app(app_id)
    except Exception:
        _relink(graph, changed)
        raise


def _relink(graph: Graph, changed: list[tuple[str, list[dict]]]) -> None:
    for owner, links in reversed(changed):
        try:
            graph.update_relationships(owner, links)
        except Exception as exc:  # noqa: BLE001 - the refused deletion is the error to report
            reason = (
                f"HTTP {exc.status} {exc.code}"
                if isinstance(exc, GraphError)
                else type(exc).__name__
            )
            app_log.warning(
                "application %s: its links to other applications were not put back (%s)",
                owner,
                reason,
            )


# --------------------------------------------------------------------------- removals


def removal_targets(targets: list | None) -> list[dict]:
    """Validated targets of a removal (groups, all devices, all users)."""
    return clean_stage({"intent": "required", "targets": targets or []})["targets"]


def _removal_package(config: dict, work_dir: Path) -> intunewin.Package:
    work_dir.mkdir(parents=True, exist_ok=True)
    script = work_dir / removal.script_file_name(config)
    script.write_text(removal.render_script(config, "Uninstall"), encoding="utf-8-sig")
    return intunewin.build_package(script, work_dir / "pkg")


def check_removal(raw: dict, config_dir: Path) -> dict:
    """Validated settings; refuses protected software."""
    config = removal.clean_config(raw)
    _refuse_protected(config["names"], config_dir)
    return config


def check_replace(form: dict, config_dir: Path | None) -> dict | None:
    """Settings of "remove the older version first", validated, or None when it is not used.

    The ``reinstall`` wrapper uninstalls software before the install: the protected list
    applies, checked here for every caller and not only by the web layer. Without
    ``config_dir`` only the built-in entries are known. ``upgrade`` removes nothing.
    """
    replace = removal.clean_replace(form.get("replace"), str(form.get("version") or ""))
    if replace is None or replace["mode"] != "reinstall":
        return None
    _refuse_protected(replace["config"]["names"], config_dir)
    return replace


def _refuse_protected(names: list[str], config_dir: Path | None) -> None:
    extra = protected.load_extra(config_dir) if config_dir is not None else []
    refused = protected.blocked(names, extra)
    if refused:
        error = removal.RemovalError("error.removal_protected")
        error.detail = ", ".join(refused)
        raise error


def publish_removal(
    graph: Graph,
    store: RemovalStore,
    raw_config: dict,
    targets: list | None,
    permanent: bool,
    user: str,
    work_dir: Path,
    config_dir: Path,
    step: Step,
    progress: Progress,
) -> dict:
    """Create the Intune application whose only job is to uninstall some software."""
    config = check_removal(raw_config, config_dir)
    wanted = removal_targets(targets)
    step("step.package")
    package = _removal_package(config, work_dir)
    step("step.create")
    app_id = graph.create_app(removal.app_body(config, bool(permanent)))["id"]
    try:
        step("step.upload")
        version = graph.upload_content(app_id, package, progress)
        step("step.commit")
        graph.patch_app(app_id, {"@odata.type": appmodel.WIN32, "committedContentVersion": version})
        if wanted:
            step("step.assign")
            graph.assign(app_id, appmodel.uninstall_assignments(wanted))
    except Exception:
        _discard(graph, app_id)
        raise
    rule = {
        "id": app_id,
        "app_id": app_id,
        "label": config["names"][0],
        "config": config,
        "targets": wanted,
        "permanent": bool(permanent),
        "created_at": _stamp(),
        "created_by": user,
    }
    try:
        return store.save(rule)
    except Exception:
        # Assigned in Intune without its record here, the rule would remove software
        # unseen: its application goes, and its assignments with it.
        _discard(graph, app_id)
        raise


def update_removal(
    graph: Graph,
    store: RemovalStore,
    rule: dict,
    raw_config: dict,
    work_dir: Path,
    config_dir: Path,
    step: Step,
    progress: Progress,
) -> dict:
    """Change what a rule removes or how: new script, same application and targets."""
    config = check_removal(raw_config, config_dir)
    step("step.package")
    package = _removal_package(config, work_dir)
    step("step.upload")
    version = graph.upload_content(rule["app_id"], package, progress)
    step("step.commit")
    patch = {"@odata.type": appmodel.WIN32, "committedContentVersion": version}
    # The description keeps saying how long the rule lasts (unknown stays unknown).
    patch.update(removal.content_fields(config, rule.get("permanent")))
    graph.patch_app(rule["app_id"], patch)
    updated = {**rule, "config": config, "label": config["names"][0], "changed_at": _stamp()}
    # Saved only over the copy this change started from: a rule ended meanwhile is not
    # brought back, and a change made meanwhile (targets, devices) is not lost.
    if not store.replace(rule, updated):
        log.warning(
            "removal rule %s changed while its script was replaced: its application has the "
            "new script, its record here keeps the other change; save the settings again",
            rule["id"],
        )
        raise removal.RemovalError(RULE_CHANGED)
    return updated


def retarget_removal(
    graph: Graph, store: RemovalStore, rule: dict, targets: list | None, config_dir: Path
) -> dict:
    """Aim a rule at other targets.

    Its software may have joined the protected list since the rule was made: such a rule
    is aimed nowhere new (it can still be ended).
    """
    wanted = removal_targets(targets)
    _refuse_protected(rule["config"]["names"], config_dir)
    # Groups left out in the portal stay left out: the call replaces every assignment.
    kept = appmodel.exclusions(graph.assignments(rule["app_id"]))
    graph.assign(
        rule["app_id"], appmodel.keeping_exclusions(appmodel.uninstall_assignments(wanted), kept)
    )
    return store.save({**rule, "targets": wanted, "changed_at": _stamp()})


def removal_devices(
    graph: Graph, groups: list[dict], owners: dict | None, config: dict
) -> dict[str, dict]:
    """Managed devices that have the software of a removal, by managed device id.

    ``groups`` is the software list of the inventory; ``owners`` maps its version
    identifiers to their devices when the list was built from the devices themselves.
    More than MAX_VERSION_READS versions to read from Graph is refused before the first
    read (RemovalError).
    """
    wanted = {name.casefold() for name in config["names"]}
    owners = owners or {}
    entries = [
        entry
        for group in groups
        if group["name"].casefold() in wanted
        for entry in group["versions"]
        if removal.version_wanted(config["versions"], entry["version"])
    ]
    if sum(1 for entry in entries if entry["id"] not in owners) > MAX_VERSION_READS:
        raise removal.RemovalError("error.removal_too_many_versions")
    found: dict[str, dict] = {}
    for entry in entries:
        devices = owners.get(entry["id"])
        if devices is None:
            devices = graph.detected_app_devices(entry["id"])
        for device in devices:
            found.setdefault(device["id"], {**device, "_version": entry["version"]})
    return found


def target_devices(
    graph: Graph, store: RemovalStore, rule: dict, devices: list[dict], config_dir: Path
) -> tuple[dict, list[str]]:
    """Aim a removal at devices picked one by one.

    Intune only targets groups, so the tool keeps one Entra security group per
    rule and adds the devices to it. ``devices`` are managed devices as Intune
    returns them. Returns the rule and the names of devices that have no Entra
    object (they cannot be put in a group).
    """
    # Before the group changes: software protected since the rule was made goes nowhere new.
    _refuse_protected(rule["config"]["names"], config_dir)
    group = devicegroups.ensure_group(
        graph,
        rule.get("device_group"),
        (removal.GROUP_NAME + rule["label"])[:120],
        removal.GROUP_DESCRIPTION,
        removal.group_nickname(rule["label"], rule["id"]),
    )
    # One request per device: removals keep the Graph calls they always made.
    group, missing = devicegroups.add_devices(
        graph, group, devices, devicegroups.ObjectIds(graph), batch_size=1
    )
    # Read again: the rule may have been ended meanwhile (from another page, or by the
    # daily check), and saving the copy read before would bring it back.
    current = store.get(rule["id"])
    if current is None:
        if rule.get("device_group") is None:
            # Made for this rule a moment ago: nothing else uses it.
            devicegroups.delete_group(graph, group, rule["id"])
        raise removal.RemovalError("error.removal_not_found")
    # Stamped here too: the group has its new members even if the assignment below fails.
    rule = store.save({**current, "device_group": group, "changed_at": _stamp()})
    targets = [t for t in rule["targets"] if t.get("id") != group["id"]]
    targets.append({"type": "group", "id": group["id"], "name": group["name"]})
    return retarget_removal(graph, store, rule, targets, config_dir), missing


def ends_device_group(rule: dict) -> bool:
    """Whether ending this rule deletes a device group (``finish_removal``): an on-demand
    rule left by an older version has nothing in Intune or Entra ID to clean."""
    return bool(rule.get("device_group")) and rule.get("mechanism") != "remediation"


def finish_removal(
    graph: Graph, store: RemovalStore, rule: dict, ended_by: str, automatic: bool
) -> dict | None:
    """Stop a rule: no device is targeted any more, its Intune objects go, and it is kept.

    The rule moves to the history. A failure on the application stops everything and
    leaves the rule as it was (a refused deletion puts the assignments back). Once the
    application is gone, a group that cannot be deleted does not keep the rule: it is
    noted in the history entry instead. Returns that entry, or None when the rule was
    already gone from the store.
    """
    app_gone = False
    group_left = ""
    # An on-demand rule left by an older version has nothing in Intune to clean (its
    # script, if any, is deleted in the portal under Devices > Scripts and remediations).
    if rule.get("mechanism") != "remediation":
        app_gone = _delete_removal_app(graph, rule)
        group_left = _delete_device_group(graph, rule)
    entry = {
        "id": rule["id"],
        "label": rule.get("label", ""),
        "names": list(rule.get("config", {}).get("names", [])),
        "created_at": rule.get("created_at", ""),
        "created_by": rule.get("created_by", ""),
        "ended_at": _stamp(),
        "ended_by": ended_by,
        "automatic": automatic,
        "app_already_gone": app_gone,
        "group_left": group_left,
    }
    return entry if store.end(rule["id"], entry) else None


def _delete_removal_app(graph: Graph, rule: dict) -> bool:
    """Unassign and delete a rule's application; True when it was already gone (404)."""
    try:
        kept = appmodel.exclusions(graph.assignments(rule["app_id"]))
        graph.assign(rule["app_id"], [])
    except GraphError as exc:
        # Out of this administrator's scope tags, it answers 404 as well: it stays.
        if exc.status != 404 or not graph.app_gone(rule["app_id"]):
            raise
        return True
    try:
        graph.delete_app(rule["app_id"])
    except Exception as exc:
        if isinstance(exc, GraphError) and exc.status == 404:
            return True
        # The rule stays: its application must target what it stores again.
        _put_assignments_back(graph, rule, kept)
        raise
    return False


def _delete_device_group(graph: Graph, rule: dict) -> str:
    """Delete the rule's device group; ``""`` when it is gone (or there was none), else its
    name, noted in the history.

    It is read again first: a group renamed or turned into another kind of group in Entra
    ID since is no longer the tool's, and one that cannot be read is not deleted on a
    guess. Either is left where it is.
    """
    group = rule.get("device_group")
    if not group:
        return ""
    left = group.get("name") or group["id"]
    try:
        details = graph.group_details(group["id"])
    except GraphError as exc:
        if exc.status == 404:
            return ""
        log.warning(
            "group %s of the ended removal rule %s was not read again (HTTP %s): not deleted",
            group["id"],
            rule["id"],
            exc.status,
        )
        return left
    if not removal.is_device_group(details, rule["app_id"]):
        log.warning(
            "group %s of the ended removal rule %s is no longer the one the tool created "
            "for it (changed in Entra ID): not deleted",
            group["id"],
            rule["id"],
        )
        return left
    return devicegroups.delete_group(graph, group, rule["id"])


def _put_assignments_back(graph: Graph, rule: dict, kept: list[dict]) -> None:
    """Assign a rule's application again, with the exclusions ``kept`` it had."""
    wanted = appmodel.uninstall_assignments(rule.get("targets") or [])
    try:
        graph.assign(rule["app_id"], appmodel.keeping_exclusions(wanted, kept))
    except Exception as exc:  # noqa: BLE001 - the refused deletion is the error to report
        log.warning(
            "removal rule %s: its application was not deleted and its assignments could not "
            "be put back (%s): it targets no device until its targets are saved again",
            rule["id"],
            f"HTTP {exc.status} {exc.code}" if isinstance(exc, GraphError) else type(exc).__name__,
        )


def _stamp() -> str:
    """Now, in UTC, as rules and their history store it."""
    return datetime.now(UTC).strftime(removal.STAMP)


def _old(item: dict, error: Exception | None = None) -> dict:
    result = {
        "id": item.get("targetId"),
        "name": item.get("targetDisplayName", ""),
        "version": item.get("targetDisplayVersion", ""),
    }
    if error is not None:
        result["error"] = str(error)
        if isinstance(error, appmodel.FormError) and error.detail:
            result["detail"] = error.detail  # what it is about, e.g. the apps that need it
    return result


def _discard(graph: Graph, app_id: str) -> None:
    """Remove a half-created app so a failed publish leaves nothing behind."""
    try:
        graph.delete_app(app_id)
    except Exception as exc:  # noqa: BLE001 - the original error matters more
        # The tool acting alone deletes nothing: the half-created app stays, and is named.
        app_log.warning(
            "publication: half-created app %s left in Intune (%s)",
            app_id,
            getattr(exc, "code", "") or type(exc).__name__,
        )
