"""Intune's update catalog, read for every Windows version (10 and 11), and each device
classified against it.

Pure functions, no Graph and no I/O. Unlike ``windowsbuild``, which keeps the
monthly security releases of Windows 11 only, this module keeps every quality
revision with its classification, cadence, exploited vulnerabilities and
severity, and reads the end of support of each feature version. A device is then
given its patch level, what it misses and a state; it is never called up to date
when the catalog, its build or a status report cannot say so.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .healthscripts import GUID
from .windowsbuild import KNOWN_BUILDS, WINDOWS_11_FIRST_BUILD, parse_date, revision_fields

SEVERITIES = ("low", "moderate", "important", "critical")  # increasing
PRODUCTS = ("Windows 10", "Windows 11")
STATES = ("out_of_support", "behind", "unknown", "up_to_date")  # sort order, worst first
# Why a device cannot be told, in the order they are checked: the first that applies wins.
REASONS = (
    "not_reported",
    "no_revision",
    "catalog_unavailable",
    "build_not_in_catalog",
    "older_than_catalog",
    "revision_not_in_catalog",
)
STALE_SYNC_DAYS = 7
REPORT_FRESH_DAYS = 3
# Intune gives a device that never synced 0001-01-01T00:00:00Z: an earlier date is no sync.
FIRST_REAL_SYNC = datetime(2000, 1, 1, tzinfo=UTC)
PORTAL_DEVICE = (
    "https://intune.microsoft.com/#view/Microsoft_Intune_Devices/DeviceSettingsMenuBlade"
    "/~/overview/mdmDeviceId/"
)
SERVER = "Windows Server"
NOT_REPORTED = "not_reported"
_FEATURE_TYPE = "#microsoft.graph.windowsFeatureUpdateCatalogItem"
_VERSION = re.compile(r"\d{2}H\d")
# osVersion "10.0.<build>[.<revision>]"; at most 9 digits each, so int() never refuses one.
_OS_VERSION = re.compile(r"^\s*10\.0\.(\d{1,9})(?:\.(\d{1,9}))?\s*$")
# LastUpdateMonth of a report: "2026-11", the month its update's title starts with.
_REPORT_MONTH = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")
# Text a device or its report gives (names, contacts, edition, report values) is cut to
# this length: none of them is this long, and each row is sent back with every page.
MAX_TEXT = 256
# Builds Windows Server ships with (2016, the semi-annual versions 1709 to 20H2, 2019, 2022,
# Azure Stack HCI 22H2, 23H2, 2025). See _is_server.
SERVER_BUILDS = frozenset(
    {14393, 16299, 17134, 17763, 18362, 18363, 19041, 19042, 20348, 20349, 25398, 26100}
)
# Order of the groups: PCs (Windows 11, Windows 10, not reported), then servers.
_GROUP_RANK = {"Windows 11": 0, "Windows 10": 1, "": 2, SERVER: 3}
# Row key -> managedDevice field of whom to contact.
_CONTACT = (
    ("user", "userPrincipalName"),
    ("user_name", "userDisplayName"),
    ("email", "emailAddress"),
)
# What the Windows Update status script writes -> (report key, type it must have).
_REPORT_FIELDS = (
    ("DisplayVersion", "version", str),
    ("Build", "build", str),
    ("LastUpdateKB", "last_kb", str),
    ("LastUpdateDate", "last_update", str),
    ("LastUpdateMonth", "last_update_month", str),
    ("LastUpdateBuild", "last_update_build", str),
    ("DaysSinceLastUpdate", "days_since", int),
    ("RebootPending", "reboot_pending", bool),
    ("WuauservStartType", "service_start", str),
    ("WuauservStatus", "service_status", str),
    ("LastResult", "last_result", str),
    ("HotpatchEnrolled", "hotpatch", bool),
    ("VbsRunning", "vbs", bool),
)


@dataclass(frozen=True)
class CatalogRevision:
    product: str
    version: str
    build: int
    revision: int
    kb: str
    released: datetime
    security: bool
    monthly: bool
    exploited: tuple[str, ...]
    severity: str


def _exploited(info: object) -> tuple[str, ...]:
    cves = info.get("exploitedCves") if isinstance(info, dict) else None
    found: list[str] = []
    for cve in cves if isinstance(cves, list) else []:
        number = cve.get("cveNumber") if isinstance(cve, dict) else None
        if isinstance(number, str) and number and number not in found:
            found.append(number)
    return tuple(found)


def _severity(info: object) -> str:
    level = info.get("maxSeverityLevel") if isinstance(info, dict) else None
    return level.strip().lower() if isinstance(level, str) else ""


def _revision_of(rev: object, entry: dict) -> CatalogRevision | None:
    """One product revision of a quality item, or None when unusable."""
    fields = revision_fields(rev)
    if fields is None or fields.product not in PRODUCTS:
        return None
    info = entry.get("cveSeverityInformation")
    return CatalogRevision(
        product=fields.product,
        version=fields.version,
        build=fields.build,
        revision=fields.revision,
        kb=fields.kb,
        released=fields.released,
        security=entry.get("classification") == "security",
        monthly=entry.get("qualityUpdateCadence") == "monthly",
        exploited=_exploited(info),
        severity=_severity(info),
    )


def catalog_revisions(items: list[dict]) -> dict[int, list[CatalogRevision]]:
    """Every Windows 10 / 11 revision of the quality items, per build, revision ascending."""
    found: dict[int, list[CatalogRevision]] = {}
    for entry in items if isinstance(items, list) else []:
        if not isinstance(entry, dict) or entry.get("@odata.type") == _FEATURE_TYPE:
            continue
        revisions = entry.get("productRevisions")
        for rev in revisions if isinstance(revisions, list) else []:
            row = _revision_of(rev, entry)
            if row is not None:
                found.setdefault(row.build, []).append(row)
    for rows in found.values():
        rows.sort(key=lambda r: (r.revision, r.released))
    return found


def _product_version(entry: dict) -> tuple[str, str] | None:
    for key in ("version", "displayName"):
        text = entry.get(key)
        if not isinstance(text, str):
            continue
        product = next((p for p in PRODUCTS if p in text), None)
        version = _VERSION.search(text)
        if product and version:
            return product, version.group()
    return None


def end_of_support(items: list[dict]) -> dict[tuple[str, str], datetime]:
    """End of support of each (product, version) of the feature items; the latest wins."""
    found: dict[tuple[str, str], datetime] = {}
    for entry in items if isinstance(items, list) else []:
        if not isinstance(entry, dict) or entry.get("@odata.type") != _FEATURE_TYPE:
            continue
        key, end = _product_version(entry), parse_date(entry.get("endOfSupportDate"))
        if key is not None and end is not None and (key not in found or end > found[key]):
            found[key] = end
    return found


# --------------------------------------------------------------------------- catalog and reports


@dataclass(frozen=True)
class Catalog:
    """Revisions per build, end of support per (product, version), and whether it was read."""

    revisions: dict[int, list[CatalogRevision]]
    ends: dict[tuple[str, str], datetime]
    available: bool


def read_catalog(items: list[dict] | None) -> Catalog:
    """The catalog as devices are read against it; unavailable when it could not be
    read (None) or holds no Windows 10 / 11 revision at all."""
    if not isinstance(items, list):
        return Catalog({}, {}, False)
    revisions = catalog_revisions(items)
    return Catalog(revisions, end_of_support(items), bool(revisions))


def _iso(moment: datetime | None) -> str:
    """UTC "2026-11-20T10:00:00Z", or "" (no date, or one UTC cannot hold)."""
    if moment is None:
        return ""
    try:
        utc = moment.astimezone(UTC)
    except (OverflowError, ValueError):
        return ""
    return utc.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


def _month(moment: datetime) -> str:
    """The UTC month of ``moment``, "2026-11" (its own month when UTC cannot hold it)."""
    try:
        utc = moment.astimezone(UTC)
    except (OverflowError, ValueError):
        utc = moment
    return f"{utc.year:04d}-{utc.month:02d}"


def _typed(value: object, kind: type) -> object:
    """``value`` when it has the type the script writes, else None (a bool is no number);
    a text is cut to MAX_TEXT."""
    if kind is int and isinstance(value, bool):
        return None
    if kind is str and isinstance(value, str):
        return value[:MAX_TEXT]
    return value if isinstance(value, kind) else None


def _report_month(value: object) -> str | None:
    """A report's "YYYY-MM" with a month from 01 to 12, else None."""
    return value if isinstance(value, str) and _REPORT_MONTH.fullmatch(value) else None


def parse_report(output: str, updated: str, now: datetime) -> dict | None:
    """What the Windows Update status script wrote, typed; None when it is no report."""
    try:
        data = json.loads(output) if isinstance(output, str) and output.strip() else None
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or "Error" in data:
        return None
    report = {key: _typed(data.get(name), kind) for name, key, kind in _REPORT_FIELDS}
    month = _report_month(report["last_update_month"])
    reported = parse_date(updated)
    fresh = reported is not None and now - reported <= timedelta(days=REPORT_FRESH_DAYS)
    return {**report, "last_update_month": month, "reported_at": _iso(reported), "fresh": fresh}


# --------------------------------------------------------------------------- one device


def _text(value: object) -> str:
    """A device field as text, cut to MAX_TEXT: "" when missing, str() when it is not a
    string."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value[:MAX_TEXT]
    try:
        return str(value)[:MAX_TEXT]
    except ValueError:  # an integer too long to write out
        return ""


def _os_version(value: object) -> tuple[int, int | None] | None:
    """(build, revision or None) of "10.0.<build>[.<revision>]", or None."""
    match = _OS_VERSION.match(value) if isinstance(value, str) else None
    if match is None:
        return None
    revision = match.group(2)
    return int(match.group(1)), None if revision is None else int(revision)


def _product(build: int, rows: list[CatalogRevision], report: dict | None) -> tuple[str, str]:
    """Product and version: the catalog's for the build, else by build number and the
    report's DisplayVersion when the report is about this build."""
    if rows:
        return rows[-1].product, rows[-1].version
    product = "Windows 11" if build >= WINDOWS_11_FIRST_BUILD else "Windows 10"
    reported = report.get("build") if report else None
    version = report.get("version") if report else None
    if isinstance(reported, str) and reported.split(".")[0] == str(build):
        return product, version.strip() if isinstance(version, str) else ""
    return product, ""


def _first_reason(
    parsed: tuple[int, int | None] | None, rows: list[CatalogRevision], available: bool
) -> str:
    """Why the patch level cannot be read at all, in the order of REASONS, or ""."""
    if parsed is None:
        return "not_reported"
    if parsed[1] is None:
        return "no_revision"
    if not available:
        return "catalog_unavailable"
    if not rows:
        return "build_not_in_catalog"
    if parsed[1] < rows[0].revision:
        return "older_than_catalog"
    return ""


def _settled_month(exact: str, report: dict | None) -> str | None:
    """The month a report settles an unlisted revision to: the month in the title of its last
    update, when the report is about this exact build.revision, last updated to it, on a
    device not known to be off hotpatch. The install date is no proof: a device off over
    Patch Tuesday installs last month's update in this one."""
    if report is None:
        return None
    if report.get("build") != exact or report.get("last_update_build") != exact:
        return None
    if report.get("hotpatch") is False:
        return None
    return _report_month(report.get("last_update_month"))


def _patch_level(
    build: int, revision: int, rows: list[CatalogRevision], report: dict | None
) -> tuple[CatalogRevision | None, bool, str]:
    """The newest monthly security release the device has, whether a report settled it
    (an unlisted revision), and the reason when there is none."""
    monthly = [r for r in rows if r.security and r.monthly]
    if any(r.revision == revision for r in rows):
        found = [r for r in monthly if r.revision <= revision]
        if not found:
            return None, False, "older_than_catalog"
        return max(found, key=lambda r: (r.released, r.revision)), False, ""
    month = _settled_month(f"{build}.{revision}", report)
    found = [r for r in monthly if month is not None and _month(r.released) == month]
    if not found:
        return None, False, "revision_not_in_catalog"
    # Two releases in one month (never seen): the title cannot tell them apart, so the
    # device is credited with the earlier one only.
    return min(found, key=lambda r: (r.released, r.revision)), True, ""


def _missing_summary(missing: list[CatalogRevision], lag_days: int, now: datetime) -> dict:
    """Monthly releases late by the delay, the oldest one's month, exploited CVEs (by
    release date, then number) and the highest severity, of what the device misses."""
    limit = now - timedelta(days=lag_days)
    late = sorted(r.released for r in missing if r.monthly and r.released <= limit)
    cves = sorted((r.released, cve) for r in missing for cve in r.exploited)
    ranks = [SEVERITIES.index(r.severity) for r in missing if r.severity in SEVERITIES]
    return {
        "behind": len(late),
        "oldest_missing": _month(late[0]) if late else "",
        "exploited": list(dict.fromkeys(cve for _, cve in cves)),
        "severity": SEVERITIES[max(ranks)] if ranks else "",
    }


def _older_than_catalog(
    revision: int, rows: list[CatalogRevision], lag_days: int, now: datetime
) -> dict:
    """A device below every monthly security release the catalog holds for its build lacks
    at least all of them: behind by at least that many once one is older than the delay
    (still "cannot tell" before that, never up to date)."""
    missing = [r for r in rows if r.security and r.revision > revision]
    summary = _missing_summary(missing, lag_days, now)
    # "At least" bounds a count: with nothing late yet there is no count to bound.
    return {
        "reason": "older_than_catalog",
        "patch": None,
        "behind_at_least": summary["behind"] > 0,
        **summary,
    }


def _level(
    parsed: tuple[int, int | None] | None,
    rows: list[CatalogRevision],
    catalog: Catalog,
    report: dict | None,
    lag_days: int,
    now: datetime,
) -> dict:
    """Reason, patch level and what is missing: nothing is read past a reason, except for a
    device older than the catalog, which misses every release it lists."""
    nothing = {
        "patch": None,
        "behind": 0,
        "behind_at_least": False,
        "oldest_missing": "",
        "exploited": [],
        "severity": "",
    }
    reason = _first_reason(parsed, rows, catalog.available)
    if reason == "older_than_catalog":
        return _older_than_catalog(parsed[1], rows, lag_days, now)
    if reason:
        return {"reason": reason, **nothing}
    build, revision = parsed
    patch, settled, reason = _patch_level(build, revision, rows, report)
    if reason == "older_than_catalog":
        return _older_than_catalog(revision, rows, lag_days, now)
    if patch is None:
        return {"reason": reason, **nothing}
    missing = [
        r
        for r in rows
        if r.security and r.released > patch.released and (settled or r.revision > revision)
    ]
    return {
        "reason": "",
        "behind_at_least": False,
        "patch": {
            "kb": patch.kb,
            "released": _iso(patch.released),
            "month": _month(patch.released),
        },
        **_missing_summary(missing, lag_days, now),
    }


def _state(end: datetime | None, level: dict, now: datetime) -> str:
    if end is not None and end < now:
        return "out_of_support"
    if level["behind"] > 0:
        return "behind"
    if level["reason"] or level["patch"] is None:
        return "unknown"
    return "up_to_date"


def _identity(device: dict, is_server: bool) -> dict:
    """Who the device is, its portal link, and whom to contact (nobody for a server)."""
    device_id = _text(device.get("id"))
    contact = {key: "" if is_server else _text(device.get(field)) for key, field in _CONTACT}
    return {
        "id": device_id,
        "name": _text(device.get("deviceName")),
        **contact,
        "portal_url": PORTAL_DEVICE + device_id if GUID.fullmatch(device_id) else "",
    }


def _is_server(device: dict, parsed: tuple[int, int | None] | None, catalog: Catalog) -> bool:
    """A server by its edition (``skuFamily``), unless its build is one only PCs have.

    The edition alone would let a PC leave the PC counts and its contact; a server counted
    as a PC would cost more. So the edition decides, except on a build the tool knows for
    PCs (a Windows 11 version, or a Windows 10 / 11 build of the catalog) that Windows
    Server does not ship with. A newer server, or one whose version cannot be read, stays
    a server.
    """
    if "server" not in _text(device.get("skuFamily")).lower():
        return False
    if parsed is None or parsed[0] in SERVER_BUILDS:
        return True
    return parsed[0] not in {*KNOWN_BUILDS.values(), *catalog.revisions}


def _group(parsed: tuple | None, product: str, version: str, is_server: bool) -> str:
    if is_server:
        return SERVER
    if parsed is None:
        return NOT_REPORTED
    return f"{product} {version}" if version else product


def _sync(value: object, now: datetime) -> dict:
    """Last Intune sync, its age in whole days, and whether the device stopped syncing; a
    date before FIRST_REAL_SYNC is Intune's "never synced"."""
    synced = parse_date(value)
    if synced is not None and synced < FIRST_REAL_SYNC:
        synced = None
    days = max(0, (now - synced).days) if synced is not None else None
    not_syncing = days is None or days > STALE_SYNC_DAYS
    return {"last_sync": _iso(synced), "sync_days": days, "not_syncing": not_syncing}


def classify(
    device: dict, catalog: Catalog, report: dict | None, lag_days: int, now: datetime
) -> dict:
    """One row of the list: the device, its version, patch level, state and flags."""
    report = report if isinstance(report, dict) else None
    parsed = _os_version(device.get("osVersion"))
    is_server = _is_server(device, parsed, catalog)
    rows = catalog.revisions.get(parsed[0], []) if parsed else []
    product, version = _product(parsed[0], rows, report) if parsed else ("", "")
    # A server shares its build with Windows 11: the catalog's dates are not its own.
    product = SERVER if is_server else product
    level = _level(parsed, rows, catalog, report, lag_days, now)
    end = catalog.ends.get((product, version))
    hotpatch = report.get("hotpatch") if report else None
    build = "" if parsed is None else ".".join(str(n) for n in parsed if n is not None)
    return {
        **_identity(device, is_server),
        "product": product,
        "version": version,
        "group": _group(parsed, product, version, is_server),
        "build": build,
        "os_version": _text(device.get("osVersion")),
        "edition": _text(device.get("skuFamily")),
        "is_server": is_server,
        "state": _state(end, level, now),
        **level,
        "end_of_support": _iso(end),
        **_sync(device.get("lastSyncDateTime"), now),
        "hotpatch": hotpatch if isinstance(hotpatch, bool) else None,
        "report": report,
    }


# --------------------------------------------------------------------------- the fleet


def _new_group(row: dict) -> dict:
    return {
        "key": row["group"],
        "product": row["product"],
        "version": "" if row["is_server"] else row["version"],
        "is_server": row["is_server"],
        "end_of_support": row["end_of_support"],
        "devices": 0,
        **dict.fromkeys(STATES, 0),
    }


def _groups(rows: list[dict]) -> list[dict]:
    """One summary per group: Windows 11 newest version first, Windows 10, not reported,
    then servers."""
    groups: dict[str, dict] = {}
    for row in rows:
        if row["group"] not in groups:
            groups[row["group"]] = _new_group(row)
        groups[row["group"]]["devices"] += 1
        groups[row["group"]][row["state"]] += 1
    by_version = sorted(groups.values(), key=lambda g: g["version"], reverse=True)
    return sorted(by_version, key=lambda g: _GROUP_RANK.get(g["product"], len(_GROUP_RANK)))


def fleet(
    devices: list[dict],
    catalog: Catalog,
    reports: dict[str, dict],
    lag_days: int,
    now: datetime,
) -> dict:
    """Every device classified, worst first (most releases behind first), and its groups."""
    known = reports if isinstance(reports, dict) else {}
    rows = [
        classify(device, catalog, known.get(_text(device.get("id"))), lag_days, now)
        for device in (devices if isinstance(devices, list) else [])
        if isinstance(device, dict)
    ]
    rows.sort(
        key=lambda r: (
            STATES.index(r["state"]),
            -r["behind"],
            not r["behind_at_least"],
            r["name"].casefold(),
            r["id"],
        )
    )
    return {"groups": _groups(rows), "devices": rows}
