"""Pure helpers for winget data: how winget orders version strings.

No network, no Graph call. The rules follow winget-cli's ``Version`` class
(``src/AppInstallerSharedLib/Versions.cpp``), without its approximate versions
(``< x``, ``> x``), ``Unknown`` and ``Latest``.
"""

import re
from collections.abc import Iterable

# winget reads digits with strtoull: only ASCII 0-9 are digits ("٣" is text).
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
