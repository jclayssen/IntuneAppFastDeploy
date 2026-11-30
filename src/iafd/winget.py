"""Pure helpers for winget data: how winget orders version strings.

No network, no Graph call. The rules follow winget-cli's ``Version`` class
(``src/AppInstallerSharedLib/Versions.cpp``), without its approximate versions
(``< x``, ``> x``), ``Unknown`` and ``Latest``.
"""

import json
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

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
ERRORS = ("no_winget", "winget_too_old", "winget_failed", "timeout", "parse_failed")

_BAD_ID = "error.updates_bad_id"
# Copied from the PackageIdentifier of winget's manifest schema (checked, identical).
_ID = re.compile(r'[^.\s\\/:*?"<>|\x01-\x1f]{1,32}(\.[^.\s\\/:*?"<>|\x01-\x1f]{1,32}){1,7}')
_HEX_CODE = re.compile(r"0x[0-9A-Fa-f]{1,8}")
_MAX_ID_LENGTH = 128
_MAX_VERSION_LENGTH = 64
_MAX_NAME_LENGTH = 200
_MAX_USER_LENGTH = 64
_MAX_ENTRIES = 200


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
    ):
        raise ValueError(_BAD_ID)
    return value


def _is_version(value: object) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= _MAX_VERSION_LENGTH
        and _is_printable_ascii(value)
        and "0" <= value[0] <= "9"
    )


def _clean_text(value: str, limit: int) -> str:
    """Drop control, format and separator characters (Unicode C* and Z[lp]), then cut."""
    kept = "".join(ch for ch in value if unicodedata.category(ch) not in _DROPPED_CATEGORIES)
    return kept[:limit]


_DROPPED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def _count(value: object) -> int:
    """A non-negative int (not a bool), else 0."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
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
    if not (_is_version(entry[1]) and _is_version(entry[2])):
        return None
    name = _clean_text(entry[3], _MAX_NAME_LENGTH) if len(entry) == 4 else ""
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
        "winget": winget if _is_version(winget) else "",
        "found": _count(data.get("n")),
        "dropped": _count(data.get("t")),
        "user": _clean_text(user, _MAX_USER_LENGTH) if isinstance(user, str) else "",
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
