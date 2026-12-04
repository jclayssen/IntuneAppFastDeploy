"""Where the latest version of an application comes from.

Each source turns what an automation stores (a winget Id, a GitHub repository and an
asset pattern, a fixed link) into a :class:`Release`: a version, the installer's link,
its SHA-256 when the source gives one, the type of installer the tool will package, and
hints for the form (silent switches, scope, product code, Apps & Features entries).

Everything read here is untrusted: sizes are capped, identifiers are checked before they
enter a URL, and the installer itself is always downloaded through ``download.download``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from ..download import DownloadError
from ..winget import compare_versions

# winget's InstallerType → what the tool packages. wix is an MSI; inno, nullsoft and burn
# are EXE bootstrappers whose silent switches analyze.py already knows.
PACKAGED = {
    "msi": "msi",
    "wix": "msi",
    "exe": "exe",
    "inno": "exe",
    "nullsoft": "exe",
    "burn": "exe",
}


# A language tag as winget writes them: fr, fr-FR, ca-valencia, zh-Hant-TW.
LANGUAGE = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8}){0,3}", re.ASCII)
MAX_LANGUAGES = 5
_MAX_INPUT = 200  # characters of a comma-separated list; a tenth of that as list items
# Regions whose Chinese is written in one script, for tags that do not say which.
_IMPLIED_SCRIPT = {
    "zh-cn": "hans",
    "zh-sg": "hans",
    "zh-tw": "hant",
    "zh-hk": "hant",
    "zh-mo": "hant",
}


class SourceError(DownloadError):
    """A source refused or could not be read: a translation key (``code``) and a detail."""


@dataclass(frozen=True)
class Release:
    source: str  # "winget", "github" or "url"
    version: str  # "" when only the downloaded file can tell (a fixed link)
    url: str
    sha256: str  # lowercase hex, or "" when the source gives none
    installer_type: str  # "msi", "exe", or "" when only the file can tell
    released_at: str  # ISO date, or ""
    hints: Mapping = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "hints", MappingProxyType(dict(self.hints)))

    @property
    def hash_known(self) -> bool:
        """Whether the source announced the file's SHA-256 (winget always does; a GitHub
        asset only when GitHub gives its digest; a fixed link never)."""
        return bool(self.sha256)


def packaged_type(installer_type: object) -> str:
    """``msi`` or ``exe`` for an installer type the tool can package; refused otherwise."""
    found = PACKAGED.get(str(installer_type or "").casefold())
    if found is None:
        raise SourceError("error.source_unsupported_type", str(installer_type or "")[:40])
    return found


def check_hash(release: Release, sha256: str) -> None:
    """Refuse a downloaded file whose SHA-256 is not the one the source announced."""
    if release.sha256 and release.sha256.casefold() != sha256.casefold():
        raise SourceError("error.source_hash_mismatch")


def clean_languages(value: object) -> tuple[str, ...]:
    """Preferred languages, best first: language tags (``fr-FR``, ``en``) given as a list or
    separated by commas, each once, at most ``MAX_LANGUAGES``."""
    if value is None:
        return ()
    if isinstance(value, str) and len(value) <= _MAX_INPUT:
        parts: list = value.split(",")
    elif isinstance(value, (list, tuple)) and len(value) <= _MAX_INPUT // 10:
        parts = list(value)
    else:
        raise SourceError("error.source_bad_language")
    found: list[str] = []
    for part in parts:
        if not isinstance(part, str):
            raise SourceError("error.source_bad_language")
        tag = part.strip()
        if not tag:
            continue
        if not LANGUAGE.fullmatch(tag):
            raise SourceError("error.source_bad_language")
        if tag.casefold() not in {known.casefold() for known in found}:
            found.append(tag)
        if len(found) > MAX_LANGUAGES:
            raise SourceError("error.source_bad_language")
    return tuple(found)


def _parts(tag: str) -> tuple[str, str, bool]:
    """The language, the script and whether more is said (a region, a variant):
    ``zh-Hant-TW`` → ``("zh", "hant", True)``, ``zh-CN`` → ``("zh", "hans", True)``."""
    pieces = tag.casefold().split("-")
    script = next((piece for piece in pieces[1:] if len(piece) == 4 and piece.isalpha()), "")
    rest = [piece for piece in pieces[1:] if piece != script]
    if not script and rest:
        script = _IMPLIED_SCRIPT.get(f"{pieces[0]}-{rest[0]}", "")
    return pieces[0], script, bool(rest)


def language_rank(code: str, preferred: tuple[str, ...]) -> int | None:
    """Where a language stands among the preferred ones, lower is better: for the i-th
    one, ``3·i`` when it is that tag, ``3·i + 1`` for the same language without a region
    (``fr`` for ``fr-FR``), ``3·i + 2`` for it in another region (``fr-CA``). Another script
    is another language (``zh-Hans`` is not ``zh-Hant``). None when it is none of them."""
    code = str(code or "")
    if not code:
        return None
    language, script, specific = _parts(code)
    for index, wanted in enumerate(preferred):
        if code.casefold() == wanted.casefold():
            return 3 * index
        wanted_language, wanted_script, _ = _parts(wanted)
        if language == wanted_language and (
            not script or not wanted_script or script == wanted_script
        ):
            return 3 * index + (2 if specific else 1)
    return None


def choose_language(editions: Mapping, preferred: tuple[str, ...]) -> str:
    """The package of ``editions`` (``WingetIndex.editions``) in the best preferred language:
    ``Mozilla.Firefox.fr`` for ``("fr-FR", "en-US")``. The package itself when no language
    package fits, on a tie, and instead of a language package behind it (an older version).
    A channel whose name does not give its language matches none of the preferred ones."""
    channel = str(editions["channel"])
    current = next(
        (item["version"] for item in editions.get("channels", ()) if item["id"] == channel), ""
    )
    best_key, best = None, channel
    for item in editions.get("languages", ()):
        rank = language_rank(item["code"], preferred)
        if rank is None:
            continue
        if current and item["id"] != channel and compare_versions(item["version"], current) < 0:
            continue
        key = (rank, item["id"] != channel)
        if best_key is None or key < best_key:
            best_key, best = key, item["id"]
    return best
