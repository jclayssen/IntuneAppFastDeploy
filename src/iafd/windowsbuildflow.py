"""Workflow of the Windows build policy: find it, compute its state, preview and apply.

Shared by the routes (``windowsbuildweb``) and the daily check of the automatic mode.
Graph calls go through ``graph``; settings and history through ``WindowsBuildStore``.
Thresholds only ever come from Microsoft's catalog (``windowsbuild.propose``).

A manual apply writes exactly one range per allowed version (it may lower one; the preview
says so) and only what its preview showed (a digest of the ranges before and after). An
automatic apply only raises the ranges the policy already has: it never lowers one, never
adds a first one and never removes a build from the policy. The tool writes only to a
policy that carries its marker.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from . import healthscripts, windowsbuild
from .appmodel import FormError
from .graph import Graph, GraphError
from .store import WindowsBuildStore

log = logging.getLogger("iafd.windowsbuild")

ASSIGNMENT = "#microsoft.graph.deviceCompliancePolicyAssignment"
NO_RANGE = "error.windows_build_no_range"
NO_POLICY = "error.windows_build_no_policy"
POLICY_EXISTS = "error.windows_build_policy_exists"
NOT_MARKED = "error.windows_build_not_marked"
CHANGED = "error.windows_build_changed"
BAD_SETTING = "error.windows_build_bad_setting"
UNKNOWN_ASSIGNMENT = "error.windows_build_unknown_assignment"
BAD_RANGE = "error.windows_build_bad_range"
UNKNOWN_VERSION = "error.windows_build_unknown_version"
# A version of a range: "10.0.26100.7462".
_RANGE_VERSION = re.compile(r"\d{1,9}(?:\.\d{1,9}){1,3}")
# A version is offered by default when the catalog has a release of it this recent.
RECENT_DAYS = 90
# Builds of the Windows 11 versions released so far, for a version the catalog no longer
# lists: its range is then kept, and its devices still counted.
KNOWN_BUILDS = windowsbuild.KNOWN_BUILDS
# One write at a time, whoever asks (two clicks, or a click and the daily check). Held
# while the policy is read and written, not while the catalog and inventory are read.
WRITE_LOCK = threading.Lock()
# Why the automatic apply leaves a version as it is.
SKIPPED = {"first": "no range yet", "lower": "proposal lower", "missing": "no release old enough"}


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- the policy


def _stored(graph: Graph, policy_id: str) -> dict | None:
    """The policy whose id the settings keep, or None when Intune no longer has it."""
    try:
        return graph.compliance_policy(policy_id)
    except GraphError as exc:
        if exc.status == 404:
            return None
        raise


def find_policy(graph: Graph, store: WindowsBuildStore) -> dict | None:
    """The tool's policy: by the id kept in the settings, else by the marker of its
    description (an instance with an empty ``config`` folder adopts it and keeps its id).

    None when there is neither. The policy of the stored id is returned even when it lost
    its marker (``windowsbuild.is_ours`` is then false): it exists, so no second policy is
    created, and writes to it are refused. A Graph error other than 404 is raised, never
    taken for a deleted policy."""
    policy_id = store.settings()["policy_id"]
    if policy_id:
        policy = _stored(graph, policy_id)
        if policy is not None:
            return policy
    marked = [
        policy
        for policy in graph.compliance_policies()
        if windowsbuild.is_ours(policy)
        and healthscripts.GUID.fullmatch(str(policy.get("id") or ""))
    ]
    if not marked:
        return None
    if len(marked) > 1:
        log.warning("%d marked Windows build policies: the oldest is used", len(marked))
    chosen = min(marked, key=lambda policy: str(policy.get("createdDateTime") or ""))
    store.update_settings({"policy_id": chosen["id"]})
    log.info("Windows build policy %s adopted by its marker", chosen["id"])
    # Read on its own: the list is not documented to carry the ranges of the derived type.
    return graph.compliance_policy(chosen["id"])


def _clean(entry: dict) -> dict:
    """A range as the tool sends it back: only the properties of the type."""
    return {
        "@odata.type": windowsbuild.RANGE_TYPE,
        "description": str(entry.get("description") or ""),
        "lowestVersion": str(entry.get("lowestVersion") or ""),
        "highestVersion": str(entry.get("highestVersion") or ""),
    }


def _ranges(policy: dict | None) -> list[dict]:
    ranges = policy.get("validOperatingSystemBuildRanges") if policy else None
    return [_clean(e) for e in ranges if isinstance(e, dict)] if isinstance(ranges, list) else []


def _parsed(entry: dict) -> tuple[int, int] | None:
    """(build, lowest revision) of a range on one build; None for any other range."""
    found = windowsbuild.current_ranges({"validOperatingSystemBuildRanges": [entry]})
    return next(((build, low) for build, (low, _) in found.items()), None)


def _plain(ranges: list[dict]) -> list[dict]:
    """Ranges as the history keeps them."""
    return [{key: value for key, value in r.items() if key != "@odata.type"} for r in ranges]


# --------------------------------------------------------------------------- the state


def _build_of(version: str, by_version: dict[str, list]) -> int | None:
    found = by_version.get(version)
    return found[0].build if found else KNOWN_BUILDS.get(version)


def _device_builds(devices: list[dict]) -> list[int]:
    """The Windows 11 build of each device that reports one."""
    versions = (windowsbuild.device_version(d.get("osVersion")) for d in devices)
    return [found[0] for found in versions if found]


def _versions(
    settings: dict, by_version: dict, devices: list[dict], now: datetime
) -> tuple[list[str], bool]:
    """The allowed versions, and whether they are the default (none chosen yet): the
    Windows 11 versions with a release in the last 90 days that the fleet runs."""
    if settings["versions"] is not None:
        return list(settings["versions"]), False
    recent = now - timedelta(days=RECENT_DAYS)
    builds = set(_device_builds(devices))
    found = [
        version
        for version, rows in by_version.items()
        if rows and rows[0].released >= recent and rows[0].build in builds
    ]
    return sorted(found, key=lambda version: by_version[version][0].build), True


def _version_text(build: int, revision: int) -> str:
    return f"10.0.{build}.{revision}"


def _row(st: dict, version: str, fleets: tuple[dict, dict]) -> dict:
    build, release = st["builds"][version], st["proposed"][version]
    current = st["current"].get(build)
    new, old = fleets
    found = new.get(build, {"devices": 0, "below": [], "revision_unknown": []})
    return {
        "version": version,
        "build": build,
        "in_catalog": version in st["by_version"],
        "current": _version_text(build, current[0]) if current else None,
        "proposed": _version_text(release.build, release.revision) if release else None,
        "change": windowsbuild.compare(current, release),
        "release": {"kb": release.kb, "released": _iso(release.released)} if release else None,
        "devices": found["devices"],
        "below": len(found["below"]),
        "below_current": len(old.get(build, {"below": []})["below"]),
        "revision_unknown": len(found["revision_unknown"]),
    }


def _other_windows_11(devices: list[dict], by_version: dict) -> list[dict]:
    """Devices on a Windows 11 build no allowed version covers, per build."""
    names = {build: version for version, build in KNOWN_BUILDS.items()}
    names.update({rows[0].build: version for version, rows in by_version.items() if rows})
    builds = _device_builds(devices)
    return [
        {"build": build, "version": names.get(build), "devices": builds.count(build)}
        for build in sorted(set(builds))
    ]


def _catalog_versions(by_version: dict, devices: list[dict], now: datetime) -> list[dict]:
    """The versions the catalog knows, for the settings: build, recent, devices on it."""
    recent = now - timedelta(days=RECENT_DAYS)
    builds = _device_builds(devices)
    newest = sorted((rows[0] for rows in by_version.values() if rows), key=lambda r: r.build)
    return [
        {
            "version": release.version,
            "build": release.build,
            "recent": release.released >= recent,
            "devices": builds.count(release.build),
        }
        for release in newest
    ]


def _threshold(release: windowsbuild.Release | None, current: tuple[int, int] | None) -> int:
    """The revision devices are compared with: the proposal, else the current range."""
    if release is not None:
        return release.revision
    return current[0] if current else 0


def _fleet_view(st: dict, now: datetime) -> dict:
    """Device counts per allowed version, against the proposal and the current range."""
    builds, current = st["builds"], st["current"]
    known = [version for version in st["versions"] if builds[version] is not None]
    new = {builds[v]: _threshold(st["proposed"][v], current.get(builds[v])) for v in known}
    old = {builds[v]: current.get(builds[v], (0, 0))[0] for v in known}
    fleet = windowsbuild.fleet(st["devices"], new)
    fleets = (fleet, windowsbuild.fleet(st["devices"], old))
    return {
        "fleet": fleet,
        "rows": [_row(st, version, fleets) for version in st["versions"]],
        "other_windows_11": _other_windows_11(fleet["other_windows_11"], st["by_version"]),
        "not_reported": len(fleet["not_reported"]),
        "not_windows_11": len(fleet["not_windows_11"]),
        "catalog_versions": _catalog_versions(st["by_version"], st["devices"], now),
    }


def state(
    graph: Graph,
    store: WindowsBuildStore,
    now: datetime,
    *,
    catalog: list[dict] | None = None,
    devices: list[dict] | None = None,
) -> dict:
    """Everything the page, a preview or an apply needs. ``catalog`` and ``devices`` are
    read from Graph unless given (the routes keep them a few minutes per session)."""
    had_id = bool(store.settings()["policy_id"])
    policy = find_policy(graph, store)
    settings = store.settings()
    by_version = windowsbuild.releases(
        graph.windows_update_catalog() if catalog is None else catalog
    )
    # Windows Server 2025 shares build 26100 with Windows 11 24H2. managed_devices() keeps
    # operatingSystem 'Windows' and now selects skuFamily, which the Windows versions sub-tab
    # reads to set servers apart; this sub-tab does not use it yet, so a server that reports
    # 'Windows' is still counted here with its build (leaving it out is a later change).
    devices = graph.managed_devices() if devices is None else devices
    devices = [device for device in devices if isinstance(device, dict)]
    versions, defaulted = _versions(settings, by_version, devices, now)
    st = {
        "settings": settings,
        "versions": versions,
        "versions_defaulted": defaulted,
        "policy": policy,
        "deleted": had_id and policy is None,
        "by_version": by_version,
        "builds": {version: _build_of(version, by_version) for version in versions},
        "proposed": windowsbuild.propose(by_version, versions, settings["lag_days"], now),
        "current": windowsbuild.current_ranges(policy) if policy else {},
        "devices": devices,
    }
    return {**st, **_fleet_view(st, now)}


def device_summary(device: dict) -> dict:
    return {
        "id": str(device.get("id") or ""),
        "name": str(device.get("deviceName") or ""),
        "user": str(device.get("userPrincipalName") or ""),
        "os_version": str(device.get("osVersion") or ""),
        "last_sync": str(device.get("lastSyncDateTime") or ""),
    }


def below(st: dict, version: str) -> dict | None:
    """Devices of an allowed version under its threshold (the proposal, else the current
    range), and those whose revision is unknown. None for a version not allowed."""
    if version not in st["versions"]:
        return None
    build = st["builds"][version]
    found = st["fleet"].get(build, {"below": [], "revision_unknown": []})
    row = next(r for r in st["rows"] if r["version"] == version)
    return {
        "version": version,
        "build": build,
        "threshold": row["proposed"] or row["current"],
        "devices": [device_summary(d) for d in found["below"]],
        "revision_unknown": [device_summary(d) for d in found["revision_unknown"]],
    }


# --------------------------------------------------------------------------- plan and preview


def _manual(st: dict, before: list[dict], allow_lower: bool) -> tuple[list[dict], dict]:
    """One range per allowed version: the proposal, else the range it already has."""
    kept = {found[0]: entry for entry in before if (found := _parsed(entry))}
    after: dict[int, dict] = {}
    releases: dict[str, str] = {}
    for version in st["versions"]:
        build, release = st["builds"][version], st["proposed"][version]
        change = windowsbuild.compare(st["current"].get(build), release)
        if release is not None and (change != "lower" or allow_lower):
            after.setdefault(release.build, windowsbuild.range_of(release))
            releases[version] = release.kb
        elif build is not None and build in kept:
            after.setdefault(build, kept[build])
    return list(after.values()), releases


def _log_skipped(st: dict) -> None:
    """Say why the automatic apply leaves an allowed version as it is."""
    for version in st["versions"]:
        current = st["current"].get(st["builds"][version])
        change = windowsbuild.compare(current, st["proposed"][version])
        if change in SKIPPED:
            log.info("automatic apply: Windows 11 %s left as it is (%s)", version, SKIPPED[change])


def _automatic(st: dict, before: list[dict]) -> tuple[list[dict], dict]:
    """The ranges the policy has, each raised when an allowed version proposes higher.

    A range of another build, or one at or above the proposal, stays as it is. Two ranges
    of one build both raised to the same release become one range (same coverage).
    """
    _log_skipped(st)
    offers = {
        release.build: (version, release)
        for version, release in st["proposed"].items()
        if release is not None
    }
    after: list[dict] = []
    releases: dict[str, str] = {}
    for entry in before:
        found = _parsed(entry)
        offer = offers.get(found[0]) if found else None
        if offer is not None and offer[1].revision > found[1]:
            entry = windowsbuild.range_of(offer[1])
            releases[offer[0]] = offer[1].kb
            if entry in after:
                continue  # merged with the range of the build raised just before
        after.append(entry)  # any other range stays as it is, duplicates included
    return after, releases


def plan(st: dict, automatic: bool, allow_lower: bool) -> dict:
    """Ranges before and after an apply, and the KB each new range comes from."""
    before = _ranges(st["policy"])
    if automatic:
        after, releases = _automatic(st, before)
    else:
        after, releases = _manual(st, before, allow_lower)
    return {"before": before, "after": after, "releases": releases}


def _normal(ranges: list[dict]) -> list[tuple[str, str, str]]:
    """Ranges compared whatever their order (a policy's ranges are not ranked)."""
    return sorted((r["lowestVersion"], r["highestVersion"], r["description"]) for r in ranges)


def digest(st: dict, planned: dict) -> str:
    """What a confirmation must match: the policy, its ranges before and after."""
    policy_id = st["policy"]["id"] if st["policy"] else ""
    text = json.dumps([policy_id, _normal(planned["before"]), _normal(planned["after"])])
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _readable(entry: object) -> bool:
    """Whether a range can be sent back as it was read: an object whose two versions are
    version numbers and whose description is a text, or missing."""
    if not isinstance(entry, dict):
        return False
    description = entry.get("description")
    versions = (entry.get("lowestVersion"), entry.get("highestVersion"))
    return (description is None or isinstance(description, str)) and all(
        isinstance(version, str) and _RANGE_VERSION.fullmatch(version) for version in versions
    )


def _unreadable_range(policy: dict) -> str | None:
    """What names the first range that cannot be sent back as it was (its description, else
    its lowest version, else its number), for the person to find it in the portal; None
    when every range can."""
    ranges = policy.get("validOperatingSystemBuildRanges")
    if ranges is None:
        return None
    if not isinstance(ranges, list):
        return "validOperatingSystemBuildRanges"
    for number, entry in enumerate(ranges, start=1):
        if _readable(entry):
            continue
        fields = entry if isinstance(entry, dict) else {"lowestVersion": entry}
        for name in ("description", "lowestVersion"):
            value = fields.get(name)
            if isinstance(value, str) and value.strip():
                return value.strip()[:200]
        return f"#{number}"
    return None


def _writable(policy: dict | None, automatic: bool, ranges: bool = True) -> bool:
    """Whether the tool may write to the policy: it exists, carries the marker and, for a
    write of its ranges, every range it holds can be sent back as it was (a write replaces
    them all: one changed or left out would change what the policy allows). A manual write
    is refused otherwise; an automatic one writes nothing (logged)."""
    detail = ""
    if policy is None:
        why = NO_POLICY
    elif not windowsbuild.is_ours(policy):
        why = NOT_MARKED
    elif ranges and (unreadable := _unreadable_range(policy)) is not None:
        why, detail = BAD_RANGE, unreadable
    else:
        return True
    if not automatic:
        raise FormError(why, detail)
    level = logging.INFO if policy is None else logging.WARNING
    if detail:
        log.log(level, "automatic apply: %s %r", why, detail)
    else:
        log.log(level, "automatic apply: %s", why)
    return False


def _covers(entry: dict, builds: set[int]) -> bool:
    found = _parsed(entry)
    return found is not None and found[0] in builds


def preview(st: dict) -> dict:
    """What a manual apply would do: the change per version, the ranges it removes, the
    Windows 11 devices it leaves without any range (they become non-compliant), and the
    digest the confirmation sends back. Refused as the apply would be."""
    _writable(st["policy"], automatic=False)
    planned = plan(st, automatic=False, allow_lower=True)
    if not planned["after"]:
        raise FormError(NO_RANGE)
    covered = {found[0] for found in map(_parsed, planned["after"]) if found}
    left = [
        device_summary(device)
        for device in st["devices"]
        if (found := windowsbuild.device_version(device.get("osVersion")))
        and found[0] not in covered
    ]
    keys = ("version", "build", "current", "proposed", "change", "below", "release")
    return {
        "changes": [{key: row[key] for key in keys} for row in st["rows"]],
        "removed": _plain([e for e in planned["before"] if not _covers(e, covered)]),
        "left_without_range": left,
        "ranges": len(planned["after"]),
        "versions_defaulted": st["versions_defaulted"],
        "digest": digest(st, planned),
    }


# --------------------------------------------------------------------------- writes


def _entry(now: datetime, user: str, automatic: bool, action: str, policy_id: str) -> dict:
    return {
        "at": _iso(now),
        "by": user,
        "automatic": automatic,
        "action": action,
        "policy_id": policy_id,
    }


def _sources(
    graph: Graph, catalog: list[dict] | None, devices: list[dict] | None
) -> tuple[list[dict], list[dict]]:
    """The catalog and the inventory, read (outside the write lock) unless given."""
    return (
        graph.windows_update_catalog() if catalog is None else catalog,
        graph.managed_devices() if devices is None else devices,
    )


def apply(
    graph: Graph,
    store: WindowsBuildStore,
    user: str,
    automatic: bool,
    now: datetime,
    allow_lower: bool,
    *,
    catalog: list[dict] | None = None,
    devices: list[dict] | None = None,
    expected: str | None = None,
) -> dict | None:
    """Write the proposal in the policy (one PATCH of its ranges) and record it.

    Returns the history entry, or None when nothing changes. An automatic apply never
    lowers a range, never adds one, and writes nothing without the marked policy; a manual
    one is refused then, and when it would leave the policy without a range. With
    ``expected`` (the digest of a preview), a manual apply is refused when the plan is no
    longer the one previewed (``error.windows_build_changed``).
    """
    catalog, devices = _sources(graph, catalog, devices)
    with WRITE_LOCK:
        st = state(graph, store, now, catalog=catalog, devices=devices)
        if not _writable(st["policy"], automatic):
            return None
        planned = plan(st, automatic, allow_lower and not automatic)
        if not planned["after"] and not automatic:
            raise FormError(NO_RANGE)
        if expected is not None and digest(st, planned) != expected:
            raise FormError(CHANGED)
        if _normal(planned["after"]) == _normal(planned["before"]):
            return None
        policy_id = st["policy"]["id"]
        graph.patch_compliance_policy(policy_id, planned["after"])
        entry = {
            **_entry(now, user, automatic, "apply", policy_id),
            "ranges_before": _plain(planned["before"]),
            "ranges_after": _plain(planned["after"]),
            "releases": planned["releases"],
        }
        if automatic:
            entry.update(_raise_note(store, st, planned))
        store.add_history(entry)
    log.info("Windows build ranges of policy %s changed by %s", policy_id, user)
    return entry


def _raise_note(store: WindowsBuildStore, st: dict, planned: dict) -> dict:
    """What the history adds to an automatic raise, which has no preview: who last set the
    mode, lag or versions it follows (the sign-in only starts it), and how many devices of
    the raised versions are below their new minimum (they become non-compliant). Logged."""
    below = sum(row["below"] for row in st["rows"] if row["version"] in planned["releases"])
    log.info(
        "automatic apply: %d device(s) below the new minimum of policy %s",
        below,
        st["policy"]["id"],
    )
    return {"settings_by": store.settings_by().get("by", ""), "below": below}


def create(
    graph: Graph,
    store: WindowsBuildStore,
    user: str,
    now: datetime,
    *,
    catalog: list[dict] | None = None,
    devices: list[dict] | None = None,
) -> dict:
    """Create the policy with the proposed ranges and no assignment; keep its id.

    Refused while the tool's policy exists (by id, even unmarked, or by marker), or
    without any range.
    """
    catalog, devices = _sources(graph, catalog, devices)
    with WRITE_LOCK:
        st = state(graph, store, now, catalog=catalog, devices=devices)
        if st["policy"] is not None:
            raise FormError(POLICY_EXISTS if windowsbuild.is_ours(st["policy"]) else NOT_MARKED)
        planned = plan(st, automatic=False, allow_lower=True)
        if not planned["after"]:
            raise FormError(NO_RANGE)
        body = windowsbuild.policy_body(planned["after"], st["settings"]["grace_days"])
        created = graph.create_compliance_policy(body)
        policy_id = str(created.get("id") or "")
        store.update_settings({"policy_id": policy_id})
        entry = {
            **_entry(now, user, False, "create", policy_id),
            "ranges_before": [],
            "ranges_after": _plain(planned["after"]),
            "releases": planned["releases"],
        }
        store.add_history(entry)
    log.info("Windows build policy %s created by %s", policy_id, user)
    return entry


def assignments_body(targets: list) -> list[dict]:
    """The assignments of the policy, from the targets of the editor (no schedule here)."""
    return [{"@odata.type": ASSIGNMENT, "target": t} for t in healthscripts.target_bodies(targets)]


def _target_of(assignment: dict) -> dict:
    described = healthscripts.describe_assignment(assignment)
    return {"type": described["type"], "id": described["id"]}


def assign(graph: Graph, store: WindowsBuildStore, user: str, now: datetime, targets) -> dict:
    """Replace the assignments of the marked policy, and record it."""
    assignments = assignments_body(targets)
    with WRITE_LOCK:
        policy = find_policy(graph, store)
        _writable(policy, automatic=False, ranges=False)
        # The call replaces everything: never over what the editor cannot show (or read).
        current = graph.compliance_policy_assignments(policy["id"])
        if any(healthscripts.describe_assignment(item)["type"] == "other" for item in current):
            raise FormError(UNKNOWN_ASSIGNMENT)
        graph.assign_compliance_policy(policy["id"], assignments)
        entry = {
            **_entry(now, user, False, "assign", policy["id"]),
            "targets": [_target_of(assignment) for assignment in assignments],
        }
        store.add_history(entry)
    log.info("Windows build policy %s assigned by %s", policy["id"], user)
    return entry


def change_settings(store: WindowsBuildStore, user: str, now: datetime, changes: dict) -> dict:
    """Save the settings a person may change (never the policy id), and record it."""
    if not isinstance(changes, dict) or "policy_id" in changes:
        raise FormError(BAD_SETTING)
    before = store.settings()
    settings = store.update_settings(changes, by=user, at=_iso(now))
    changed = {key: settings[key] for key in changes if settings[key] != before.get(key)}
    if changed:
        entry = {**_entry(now, user, False, "settings", settings["policy_id"]), "settings": changed}
        store.add_history(entry)
    return settings


def check_versions(
    store: WindowsBuildStore, versions: object, catalog: Callable[[], list[dict]]
) -> None:
    """Refuse an allowed version that is neither one already allowed, nor one the tool
    knows, nor in the catalog (a version the catalog dropped can be saved again). The form
    always sends the versions: ``catalog`` is read only for a version new to the tool, so
    saving the other settings never needs Graph. A value that is not a version is left to
    the store, which refuses it."""
    if not isinstance(versions, list):
        return
    known = set(KNOWN_BUILDS) | set(store.settings()["versions"] or [])
    new = {version for version in versions if isinstance(version, str) and version not in known}
    if new and not new <= set(windowsbuild.releases(catalog())):
        raise FormError(UNKNOWN_VERSION)
