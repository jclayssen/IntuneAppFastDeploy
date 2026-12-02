"""Pure helpers for winget data, for the Updates section.

No network, no Graph call:

- versions: how winget orders version strings (``compare_versions``, ``max_version``),
  following winget-cli's ``Version`` class (``src/AppInstallerSharedLib/Versions.cpp``),
  without its approximate versions (``< x``, ``> x``), ``Unknown`` and ``Latest``;
- winget Ids: ``package_id`` checks a PackageIdentifier as winget's manifest schema does;
- reports: ``parse_report`` reads the one line of JSON a collector printed on a device,
  which is hostile text: every Id, version, count and name is checked or cleaned;
- collectors: ``collector`` recognises a deviceHealthScript made from the winget_updates
  model (from its embedded settings) and tells its scope from the account it runs as;
- aggregation: ``aggregate`` keeps the newest report of each device and scope, groups the
  updates per package and scope, and sums the health of the collection.
"""

import base64
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from . import healthscripts

# winget reads digits with strtoull: only ASCII 0-9 are digits ("U+0663" is text).
_PART = re.compile(r"([0-9]*)(.*)", re.DOTALL)
_DIGIT = re.compile(r"[0-9]")
_UINT64_LIMIT = 2**64

# A parsed part: the leading integer, then the case-folded text that follows it.
_Part = tuple[int, str]


def _parse_part(text: str) -> _Part:
    """Split "10-beta" into (10, "-beta"); a number too large for 64 bits is plain text."""
    text = text.strip()
    match = _PART.fullmatch(text)
    digits, rest = (match.group(1), match.group(2)) if match else ("", text)
    number = int(digits) if digits else 0
    if number >= _UINT64_LIMIT:
        return 0, text.casefold()
    return number, rest.casefold()


def _parse(version: str) -> list[_Part]:
    """Parse a version into parts, dropping trailing zero parts (so 1.0 equals 1)."""
    text = version.strip()
    first_digit = _DIGIT.search(text)
    dot = text.find(".")
    # winget drops leading non-digits ("v1.2", "Version 2.5") when a digit comes before any dot.
    if first_digit and (dot < 0 or first_digit.start() < dot):
        text = text[first_digit.start() :]
    parts = [_parse_part(piece) for piece in text.split(".")] if text else []
    while parts and parts[-1] == (0, ""):
        parts.pop()
    return parts


def _compare_parts(a: _Part, b: _Part) -> int:
    if a[0] != b[0]:
        return -1 if a[0] < b[0] else 1
    if a[1] == b[1]:
        return 0
    # Same number: no text beats any text ("1.0" is newer than "1.0-beta").
    if not a[1]:
        return 1
    if not b[1]:
        return -1
    return -1 if a[1] < b[1] else 1


def compare_versions(a: str, b: str) -> int:
    """Return -1, 0 or 1 as ``a`` is older than, equal to or newer than ``b``."""
    parts_a, parts_b = _parse(a), _parse(b)
    empty: _Part = (0, "")
    for i in range(max(len(parts_a), len(parts_b))):
        result = _compare_parts(
            parts_a[i] if i < len(parts_a) else empty,
            parts_b[i] if i < len(parts_b) else empty,
        )
        if result:
            return result
    return 0


def max_version(versions: Iterable[str]) -> str:
    """Return the highest version of the list, or "" when it is empty."""
    best = ""
    for version in versions:
        if not best or compare_versions(version, best) > 0:
            best = version
    return best


# --- The collector's report -------------------------------------------------

REPORT_VERSION = 1
ERRORS = (
    "no_winget",
    "winget_too_old",
    "winget_failed",
    "timeout",
    "parse_failed",
    # A user-scope collector that found itself running as SYSTEM, and ran nothing.
    "run_as_system",
)

_BAD_ID = "error.updates_bad_id"
# Copied from the PackageIdentifier of winget's manifest schema (checked, identical).
_ID = re.compile(r'[^.\s\\/:*?"<>|\x01-\x1f]{1,32}(\.[^.\s\\/:*?"<>|\x01-\x1f]{1,32}){1,7}')
_HEX_CODE = re.compile(r"0x[0-9A-Fa-f]{1,8}")
_MAX_ID_LENGTH = 128
_MAX_VERSION_LENGTH = 64
_MAX_NAME_LENGTH = 200
_MAX_USER_LENGTH = 64
_MAX_ENTRIES = 200
# A device reports a few hundred rows at most: a larger count is capped, not trusted.
MAX_COUNT = 100_000


@dataclass(frozen=True)
class Update:
    package_id: str
    installed: str
    available: str
    name: str


@dataclass(frozen=True)
class Report:
    kind: str  # "ok" | "error" | "empty" | "unreadable"
    updates: tuple[Update, ...] = ()
    error: str = ""
    detail: str = ""
    winget: str = ""
    found: int = 0
    skipped: int = 0
    dropped: int = 0
    user: str = ""


def _is_printable_ascii(value: str) -> bool:
    return all(" " <= ch <= "~" for ch in value)


def package_id(value: object) -> str:
    """Return ``value`` when it is a valid winget PackageIdentifier, else raise ValueError."""
    if (
        not isinstance(value, str)
        or len(value) > _MAX_ID_LENGTH
        or not _is_printable_ascii(value)
        or not _ID.fullmatch(value)
        # The schema allows it, but winget would read an Id starting with a dash as an option.
        or value.startswith("-")
    ):
        raise ValueError(_BAD_ID)
    return value


def is_version(value: object) -> bool:
    """Printable ASCII, 64 characters at most, with an ASCII digit somewhere.

    Not necessarily first: devices report versions such as "v2.0.3" or "5.17.11 (34827)".
    The collector (Get-WingetUpdates.ps1, Test-ReportedVersion) applies the same rule.
    """
    return (
        isinstance(value, str)
        and 0 < len(value) <= _MAX_VERSION_LENGTH
        and _is_printable_ascii(value)
        and _DIGIT.search(value) is not None
    )


def clean_text(value: str, limit: int) -> str:
    """Drop control, format and separator characters (Unicode C* and Z[lp]), then cut."""
    kept = "".join(ch for ch in value if unicodedata.category(ch) not in _DROPPED_CATEGORIES)
    return kept[:limit]


_DROPPED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def _count(value: object) -> int:
    """A non-negative int (not a bool), at most MAX_COUNT, else 0."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return min(value, MAX_COUNT)
    return 0


def _parse_entry(entry: object) -> Update | None:
    """One ``[id, installed, available(, name)]`` entry, or None when it is not acceptable."""
    if not isinstance(entry, list) or len(entry) not in (3, 4):
        return None
    if not all(isinstance(item, str) for item in entry):
        return None
    try:
        identifier = package_id(entry[0])
    except ValueError:
        return None
    if not (is_version(entry[1]) and is_version(entry[2])):
        return None
    name = clean_text(entry[3], _MAX_NAME_LENGTH) if len(entry) == 4 else ""
    return Update(identifier, entry[1], entry[2], name)


def _parse_updates(entries: list[object]) -> tuple[tuple[Update, ...], int]:
    """Read at most 200 entries; return the good ones and how many were skipped."""
    updates = [_parse_entry(entry) for entry in entries[:_MAX_ENTRIES]]
    good = tuple(update for update in updates if update is not None)
    return good, len(updates) - len(good)


def _load(output: str) -> dict[str, object] | None:
    """The JSON object of the output, or None when it is not one this version reads."""
    try:
        data = json.loads(output)
    except (ValueError, RecursionError):
        return None
    version = data.get("v") if isinstance(data, dict) else None
    if isinstance(version, bool) or not isinstance(version, int):
        return None
    return data if 1 <= version <= REPORT_VERSION else None


def parse_report(output: str) -> Report:
    """Read the one-line JSON a device printed. The text is hostile: check everything."""
    if not output.strip():
        return Report("empty")
    data = _load(output)
    if data is None:
        return Report("unreadable")
    winget, user = data.get("w"), data.get("us")
    common = {
        "winget": winget if is_version(winget) else "",
        "found": _count(data.get("n")),
        "dropped": _count(data.get("t")),
        "user": clean_text(user, _MAX_USER_LENGTH) if isinstance(user, str) else "",
    }
    skipped = _count(data.get("x"))
    if "e" in data:
        return _error_report(data, common, skipped)
    entries = data.get("u")
    if not isinstance(entries, list):
        return Report("unreadable")
    updates, bad = _parse_updates(entries)
    return Report("ok", updates=updates, skipped=skipped + bad, **common)


def _error_report(data: dict[str, object], common: dict[str, object], skipped: int) -> Report:
    code = data["e"]
    if not isinstance(code, str) or code not in ERRORS:
        return Report("unreadable")
    detail = data.get("d")
    kept = detail if isinstance(detail, str) and _HEX_CODE.fullmatch(detail) else ""
    return Report("error", error=code, detail=kept, skipped=skipped, **common)


# --- Recognising the collectors ---------------------------------------------

COLLECTOR = "winget_updates"
STALE_DAYS = 3
SCOPES = ("machine", "user")
_RUN_AS = {"system": "machine", "user": "user"}
_CONFIG_LINE = re.compile(r"^\s*\$ConfigBase64\s*=\s*'([A-Za-z0-9+/=]*)'", re.MULTILINE)


def embedded_config(script_text: str) -> dict | None:
    """The JSON behind ``$ConfigBase64 = '...'``, or None when absent or not an object."""
    match = _CONFIG_LINE.search(script_text)
    if not match:
        return None
    try:
        data = json.loads(base64.b64decode(match.group(1)).decode("utf-8-sig"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def collector(script: dict) -> dict | None:
    """Describe a deviceHealthScript when it is a winget collector, else None."""
    config = embedded_config(healthscripts.decode(script.get("detectionScriptContent")))
    if not config or config.get("collector") != COLLECTOR:
        return None
    scope = _RUN_AS.get(str(script.get("runAsAccount") or "").casefold(), "")
    version = config.get("v")
    return {
        "id": script.get("id") or "",
        "name": script.get("displayName") or "",
        "scope": scope,
        "misconfigured": config.get("scope") != scope,
        "outdated": isinstance(version, bool)
        or not isinstance(version, int)
        or version < REPORT_VERSION,
    }


# --- Aggregating what the devices report ------------------------------------

_FRACTION = re.compile(r"(\.\d{6})\d+")
_MIN_DATE = datetime.min.replace(tzinfo=UTC)


def _parse_date(value: str) -> datetime | None:
    text = _FRACTION.sub(r"\1", (value or "").strip())
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _date_of(value: str) -> datetime:
    return _parse_date(value) or _MIN_DATE


def _is_stale(updated: str, now: datetime) -> bool:
    parsed = _parse_date(updated)
    return parsed is None or now - parsed > timedelta(days=STALE_DAYS)


def _newest_rows(results: list[tuple[dict, list[dict]]], scope: str) -> list[dict]:
    """The newest row of each device among the usable collectors of a scope."""
    best: dict[str, dict] = {}
    for info, rows in results:
        if info.get("scope") != scope or info.get("misconfigured"):
            continue
        for row in rows:
            known = best.get(row["device_id"])
            if known is None or _date_of(row["updated"]) > _date_of(known["updated"]):
                best[row["device_id"]] = row
    return list(best.values())


def _bump(counts: dict[str, int], code: str) -> None:
    counts[code] = counts.get(code, 0) + 1


def _count_row(
    health: dict, details: dict[str, Counter], row: dict, now: datetime
) -> Report | None:
    """Add a row to the health counts (and the detail codes of its error to ``details``);
    return its report when it is an ok one."""
    output = row.get("output") or ""
    if row.get("detection") in ("scriptError", "fail"):
        _bump(health["errors"], "script_error")
        return None
    if row.get("detection") == "pending" and not output.strip():
        health["pending"] += 1
        return None
    parsed = parse_report(output)
    if parsed.kind == "error":
        _bump(health["errors"], parsed.error)
        if parsed.detail:
            # One spelling per code, as the collector writes it: 0x and upper-case digits.
            code = "0x" + parsed.detail[2:].upper()
            details.setdefault(parsed.error, Counter())[code] += 1
    elif parsed.kind == "unreadable":
        health["unreadable"] += 1
    elif parsed.kind == "empty":
        # Neither waiting for a first run nor an output: not applicable, unknown, ...
        health["no_output"] += 1
    if parsed.kind != "ok":
        return None
    health["reporting"] += 1
    health["skipped"] += parsed.skipped
    health["truncated"] += 1 if parsed.dropped > 0 else 0
    health["stale"] += 1 if _is_stale(row["updated"], now) else 0
    health["with_updates"] += 1 if parsed.updates else 0
    return parsed


def _scope_collectors(results: list[tuple[dict, list[dict]]], scope: str) -> list[dict]:
    """The collectors of a scope, each with the date of its newest row."""
    found = []
    for info, rows in results:
        if info.get("scope") == scope:
            last = max((row["updated"] for row in rows), key=_date_of, default="")
            found.append({**info, "last_run": last})
    return found


def _device_entry(row: dict, update: Update, who: str, stale: bool) -> dict:
    return {
        "device_id": row["device_id"],
        "device": row["device"],
        "user": who,
        "installed": update.installed,
        "available": update.available,
        "name": update.name,
        "reported_at": row["updated"],
        "stale": stale,
    }


def _collect_scope(
    results: list[tuple[dict, list[dict]]], scope: str, now: datetime
) -> tuple[dict, dict[str, dict]]:
    """The health of a scope and, per package key, what its devices reported."""
    health = {
        "collectors": _scope_collectors(results, scope),
        "reporting": 0,
        "with_updates": 0,
        "pending": 0,
        "stale": 0,
        "errors": {},
        "error_details": {},
        "unreadable": 0,
        "no_output": 0,
        "truncated": 0,
        "skipped": 0,
    }
    details: dict[str, Counter] = {}
    packages: dict[str, dict] = {}
    for row in _newest_rows(results, scope):
        parsed = _count_row(health, details, row, now)
        if parsed is None:
            continue
        stale = _is_stale(row["updated"], now)
        who = parsed.user if scope == "user" and parsed.user else row["user"]
        seen: set[str] = set()
        for update in parsed.updates:
            key = f"{scope}|{update.package_id.casefold()}"
            if key in seen:
                continue
            seen.add(key)
            entry = packages.setdefault(key, {"id": update.package_id, "devices": []})
            entry["devices"].append(_device_entry(row, update, who, stale))
    # For each error, the detail code most devices gave (the first one seen on a tie).
    health["error_details"] = {code: found.most_common(1)[0][0] for code, found in details.items()}
    return health, packages


def _package(scope: str, key: str, entry: dict) -> dict:
    devices = entry["devices"]
    names = Counter(d["name"] for d in devices if d["name"])
    return {
        "key": key,
        "id": entry["id"],
        "scope": scope,
        "name": names.most_common(1)[0][0] if names else entry["id"],
        "available": max_version(d["available"] for d in devices),
        "installed": dict(Counter(d["installed"] for d in devices)),
        "devices": len(devices),
        "stale": sum(1 for d in devices if d["stale"]),
    }


def aggregate(results: list[tuple[dict, list[dict]]], now: datetime) -> dict:
    """Merge the reports of every collector into packages, devices and a health summary."""
    packages: list[dict] = []
    devices: dict[str, list[dict]] = {}
    health: dict[str, dict] = {}
    for scope in SCOPES:
        health[scope], found = _collect_scope(results, scope, now)
        for key, entry in found.items():
            packages.append(_package(scope, key, entry))
            ordered = sorted(entry["devices"], key=lambda d: d["device"].casefold())
            devices[key] = [{k: v for k, v in d.items() if k != "name"} for d in ordered]
    packages.sort(key=lambda p: (p["name"].casefold(), p["scope"]))
    return {"packages": packages, "devices": devices, "health": health}
