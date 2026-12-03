"""Where the latest version of an application comes from.

Each source turns what an automation stores (a winget Id, a GitHub repository and an
asset pattern, a fixed link) into a :class:`Release`: a version, the installer's link,
its SHA-256 when the source gives one, the type of installer the tool will package, and
hints for the form (silent switches, scope, product code, Apps & Features entries).

Everything read here is untrusted: sizes are capped, identifiers are checked before they
enter a URL, and the installer itself is always downloaded through ``download.download``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from ..download import DownloadError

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
