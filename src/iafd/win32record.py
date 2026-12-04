"""What the tool keeps about an automated Win32 application, and how it is checked.

An automated application lives in ``config/automations.json`` under
``automations[<id>]["win32"]``, beside the switch and the history the other automations
keep there. ``clean`` checks every field on write and on read; a record that is not valid
on read is left out (and the file backed up) rather than acted upon.

Shape::

    {"name": "7-Zip",
     "source": {"type": "winget", "package_id": "7zip.7zip", "architecture": "x64",
                "scope": "machine"}
             | {"type": "github", "repo": "owner/name", "pattern": "*-x64.msi"}
             | {"type": "url", "url": "https://vendor.example/latest.msi"},
     "app_id": "<the current Intune application of the lineage>",
     "lineage": ["<older app id>", "<app_id>"],
     "known": {"version": "24.09", "sha256": "…", "host": "github.com"},
     "pinned": {"signer": {"subject": "…", "spki_sha256": "…"} | null, "host": "…"},
     "overrides": {<form fields the person set: commands, detection, run_as, …>},
     "snapshot": {<the application as Intune returned it at its publication>} | null,
     "languages": null | ["fr-FR", "en-US"],
     "rollout": {"promote_after_days": 3, "min_installed": 1, "max_failed": 0},
     "guards": {"min_release_age_hours": 48, "max_publish_per_day": 1},
     "state": {"status": "ok", "pending": {…} | null, "pilot_since": "", "published": [],
               "last_error": ""}}

The guards cannot be turned off: a release waits at least a day, and at most three
versions are published in a day.
"""

from __future__ import annotations

import json
import re
import secrets
import unicodedata
from datetime import UTC, datetime

from . import inventory, winget
from .sources import SourceError, clean_languages, github

KIND = "win32"
STATUSES = ("ok", "waiting_age", "ready", "needs_info", "blocked", "pilot", "error")
REASONS = (
    "",
    "first_publication",
    "hash_unknown",
    "host_changed",
    "signer_renewed",
    "signer_changed",
    "hash_mismatch",
    "downgrade",
    "unsupported_type",
    "missing_fields",
    "not_promoted",
)
# Form fields a person may set once for every later version.
OVERRIDES = (
    "display_name",
    "description",
    "publisher",
    "install_command",
    "uninstall_command",
    "architecture",
    "run_as",
    "detection",
    "advanced",
    "notifications",
)
DEFAULT_ROLLOUT = {"promote_after_days": 3, "min_installed": 1, "max_failed": 0}
DEFAULT_GUARDS = {"min_release_age_hours": 48, "max_publish_per_day": 1}
_LIMITS = {
    "promote_after_days": (1, 60),
    "min_installed": (1, 100000),
    "max_failed": (0, 100000),
    "min_release_age_hours": (24, 720),
    "max_publish_per_day": (1, 3),
}
MAX_LINEAGE = 10
MAX_PUBLISHED = 20
TEXT = 200
BAD = "error.win32_bad_record"
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,40}-[0-9a-f]{8}", re.ASCII)
_SHA256 = re.compile(r"[0-9a-f]{64}", re.ASCII)
_HOST = re.compile(r"[a-z0-9.-]{1,253}", re.ASCII)
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}Z)?", re.ASCII)
_ERROR = re.compile(r"error\.[a-z0-9_]{1,60}", re.ASCII)


def new_id(name: str) -> str:
    """A slug of the name and 8 random hex characters: never derived from a source."""
    folded = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", folded.casefold()).strip("-")[:40] or "app"
    return f"{slug}-{secrets.token_hex(4)}"


def is_id(value: object) -> bool:
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def now_iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _fail() -> SourceError:
    return SourceError(BAD)


def _text(value: object, limit: int = TEXT) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit or not value.isprintable():
        raise _fail()
    return value


def _match(value: object, pattern: re.Pattern, empty: bool = True) -> str:
    if value in (None, "") and empty:
        return ""
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise _fail()
    return value


def _number(value: object, name: str) -> int:
    low, high = _LIMITS[name]
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise _fail()
    return value


def clean_source(value: object) -> dict:
    if not isinstance(value, dict):
        raise _fail()
    kind = value.get("type")
    try:
        if kind == "winget":
            scope = value.get("scope", "machine")
            architecture = value.get("architecture", "x64")
            if scope not in ("machine", "user") or architecture not in ("x64", "x86", "arm64"):
                raise _fail()
            return {
                "type": "winget",
                "package_id": winget.package_id(value.get("package_id")),
                "architecture": architecture,
                "scope": scope,
            }
        if kind == "github":
            return {
                "type": "github",
                "repo": github.check_repo(str(value.get("repo", ""))),
                "pattern": github.check_pattern(str(value.get("pattern", ""))),
            }
        if kind == "url":
            url = _text(value.get("url"), 2000)
            if not url.startswith("https://"):
                raise _fail()
            return {"type": "url", "url": url}
    except (ValueError, SourceError) as exc:
        raise _fail() from exc
    raise _fail()


def _app_id(value: object, empty: bool = True) -> str:
    """An Intune application id: it ends up in a Graph URL (``safe_id`` of the inventory module)."""
    if value in (None, "") and empty:
        return ""
    try:
        return inventory.safe_id(value if isinstance(value, str) else "")
    except ValueError as exc:
        raise _fail() from exc


def _clean_signer(value: object) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _fail()
    return {
        "subject": _text(value.get("subject"), 1000),
        "spki_sha256": _match(value.get("spki_sha256"), _SHA256, empty=False),
    }


def _clean_overrides(value: object) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict) or any(key not in OVERRIDES for key in value):
        raise _fail()
    # The values are checked by the body builders when a form is built from them.
    if len(repr(value)) > 20000:
        raise _fail()
    return dict(value)


def _clean_snapshot(value: object, app_id: str) -> dict | None:
    """The application as Graph returned it, for the check that runs without a token; its
    icon is not kept."""
    if value is None:
        return None
    if not isinstance(value, dict) or value.get("id") != app_id:
        raise _fail()
    kept = {key: item for key, item in value.items() if key != "largeIcon"}
    if len(json.dumps(kept, default=str)) > 64 * 1024:
        raise _fail()
    return kept


def _clean_numbers(value: object, defaults: dict) -> dict:
    value = defaults if value is None else value
    if not isinstance(value, dict) or set(value) - set(defaults):
        raise _fail()
    return {name: _number(value.get(name, default), name) for name, default in defaults.items()}


def _clean_pending(value: object) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _fail()
    missing = value.get("missing", [])
    if not isinstance(missing, list) or len(missing) > 20:
        raise _fail()
    version = value.get("version", "")
    if version and not winget.is_version(version):
        raise _fail()
    reason = value.get("reason", "")
    if reason not in REASONS:
        raise _fail()
    return {
        "version": version,
        "sha256": _match(value.get("sha256"), _SHA256),
        "url": _text(value.get("url"), 2000),
        "host": _match(value.get("host"), _HOST),
        "released_at": _match(value.get("released_at"), _ISO),
        "first_seen": _match(value.get("first_seen"), _ISO),
        "signer": _clean_signer(value.get("signer")),
        "missing": [_text(item, 60) for item in missing],
        "reason": reason,
    }


def _clean_state(value: object) -> dict:
    value = {} if value is None else value
    if not isinstance(value, dict):
        raise _fail()
    status = value.get("status", "ok")
    published = value.get("published", [])
    if status not in STATUSES or not isinstance(published, list):
        raise _fail()
    return {
        "status": status,
        "pending": _clean_pending(value.get("pending")),
        "pilot_since": _match(value.get("pilot_since"), _ISO),
        "published": [_match(day, _ISO, empty=False) for day in published][-MAX_PUBLISHED:],
        "last_error": _match(value.get("last_error"), _ERROR),
    }


def clean(value: object) -> dict:
    """The record, every field checked; ``SourceError(BAD)`` when one is not valid."""
    if not isinstance(value, dict):
        raise _fail()
    lineage = value.get("lineage", [])
    if not isinstance(lineage, list) or len(lineage) > MAX_LINEAGE:
        raise _fail()
    known = value.get("known") or {}
    pinned = value.get("pinned") or {}
    if not isinstance(known, dict) or not isinstance(pinned, dict):
        raise _fail()
    known_version = known.get("version", "")
    if known_version and not winget.is_version(known_version):
        raise _fail()
    languages = value.get("languages")
    app_id = _app_id(value.get("app_id"))
    return {
        "name": _text(value.get("name")) or "",
        "source": clean_source(value.get("source")),
        "app_id": app_id,
        "lineage": [_app_id(item, empty=False) for item in lineage],
        "known": {
            "version": known_version,
            "sha256": _match(known.get("sha256"), _SHA256),
            "host": _match(known.get("host"), _HOST),
        },
        "pinned": {
            "signer": _clean_signer(pinned.get("signer")),
            "host": _match(pinned.get("host"), _HOST),
        },
        "overrides": _clean_overrides(value.get("overrides")),
        "snapshot": _clean_snapshot(value.get("snapshot"), app_id),
        "languages": None if languages is None else list(clean_languages(languages)),
        "rollout": _clean_numbers(value.get("rollout"), DEFAULT_ROLLOUT),
        "guards": _clean_numbers(value.get("guards"), DEFAULT_GUARDS),
        "state": _clean_state(value.get("state")),
    }
