"""Intune's update catalog, read for every Windows version (10 and 11).

Pure functions, no Graph and no I/O. Unlike ``windowsbuild``, which keeps the
monthly security releases of Windows 11 only, this module keeps every quality
revision with its classification, cadence, exploited vulnerabilities and
severity, and reads the end of support of each feature version.
"""

import re
from dataclasses import dataclass
from datetime import datetime

from .windowsbuild import parse_date

SEVERITIES = ("low", "moderate", "important", "critical")  # increasing
PRODUCTS = ("Windows 10", "Windows 11")
_FEATURE_TYPE = "#microsoft.graph.windowsFeatureUpdateCatalogItem"
_VERSION = re.compile(r"\d{2}H\d")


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


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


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
    if not isinstance(rev, dict) or rev.get("productName") not in PRODUCTS:
        return None
    version, build = rev.get("versionName"), rev.get("osBuild")
    released = parse_date(rev.get("releaseDateTime"))
    if not isinstance(version, str) or not version or not isinstance(build, dict):
        return None
    number, revision = _int(build.get("buildNumber")), _int(build.get("updateBuildRevision"))
    if number is None or revision is None or released is None:
        return None
    article = rev.get("knowledgeBaseArticle")
    kb = article.get("articleId") if isinstance(article, dict) else None
    info = entry.get("cveSeverityInformation")
    return CatalogRevision(
        product=rev["productName"],
        version=version,
        build=number,
        revision=revision,
        kb=kb if isinstance(kb, str) else "",
        released=released,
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
