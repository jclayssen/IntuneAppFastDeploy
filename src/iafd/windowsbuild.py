"""Windows 11 minimum build: releases, thresholds and inventory versions.

Pure functions, no Graph and no I/O. The threshold of a Windows 11 version is
the build of the latest monthly security update of Microsoft's catalog that is
old enough (a lag in days). The same module turns a release into a valid build
range, reads the ranges of a policy back, compares them with a proposal, reads
the versions the inventory reports and builds the body of the policy the tool
creates.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

MARKER = "[iafd:windows-build]"
POLICY_NAME = "IntuneAppFastDeploy - Windows 11 minimum build"
# Highest revision the range accepts: one constant, a real-tenant question.
HIGH_REVISION = 65535
WINDOWS_11_FIRST_BUILD = 22000
# Builds of the Windows 11 versions released so far, for a version the catalog no longer
# lists (the Windows sub-tab keeps its range; the Windows versions sub-tab knows them as
# PC builds).
KNOWN_BUILDS = {"21H2": 22000, "22H2": 22621, "23H2": 22631, "24H2": 26100, "25H2": 26200}
LAG_DAYS = 14

POLICY_TYPE = "#microsoft.graph.windows10CompliancePolicy"
RANGE_TYPE = "#microsoft.graph.operatingSystemVersionRange"
_PRODUCT = "Windows 11"
_FRACTION = re.compile(r"(\.\d{6})\d+")
_VERSION = re.compile(r"^10\.0\.(\d+)\.(\d+)$")
_OS_VERSION = re.compile(r"^\s*10\.0\.(\d+)(?:\.(\d+))?\s*$")


@dataclass(frozen=True)
class Release:
    version: str
    build: int
    revision: int
    kb: str
    released: datetime


def parse_date(value: object) -> datetime | None:
    """ISO date with up to 7 fractional digits and an optional Z."""
    if not isinstance(value, str):
        return None
    text = _FRACTION.sub(r"\1", value.strip())
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@dataclass(frozen=True)
class RevisionFields:
    product: str
    version: str
    build: int
    revision: int
    kb: str
    released: datetime


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def revision_fields(rev: object) -> RevisionFields | None:
    """Product, version, build, revision, KB and date of a product revision, or None."""
    if not isinstance(rev, dict):
        return None
    product, version, build = rev.get("productName"), rev.get("versionName"), rev.get("osBuild")
    released = parse_date(rev.get("releaseDateTime"))
    if not isinstance(product, str) or not isinstance(version, str) or not version:
        return None
    if not isinstance(build, dict):
        return None
    number, revision = _int(build.get("buildNumber")), _int(build.get("updateBuildRevision"))
    if number is None or revision is None or released is None:
        return None
    article = rev.get("knowledgeBaseArticle")
    kb = article.get("articleId") if isinstance(article, dict) else None
    return RevisionFields(
        product, version, number, revision, kb if isinstance(kb, str) else "", released
    )


def _release_of(rev: object) -> Release | None:
    """One product revision as a Windows 11 release, or None when unusable."""
    fields = revision_fields(rev)
    if fields is None or fields.product != _PRODUCT or fields.build < WINDOWS_11_FIRST_BUILD:
        return None
    return Release(fields.version, fields.build, fields.revision, fields.kb, fields.released)


def releases(items: list[dict]) -> dict[str, list[Release]]:
    """Windows 11 revisions of monthly security items, per version, newest first."""
    found: dict[str, list[Release]] = {}
    for entry in items if isinstance(items, list) else []:
        if not isinstance(entry, dict):
            continue
        if entry.get("classification") != "security":
            continue
        if entry.get("qualityUpdateCadence") != "monthly":
            continue
        revisions = entry.get("productRevisions")
        for rev in revisions if isinstance(revisions, list) else []:
            release = _release_of(rev)
            if release is not None:
                found.setdefault(release.version, []).append(release)
    for rows in found.values():
        rows.sort(key=lambda r: (r.released, r.build, r.revision), reverse=True)
    return found


def propose(
    by_version: dict[str, list[Release]], versions: list[str], lag_days: int, now: datetime
) -> dict[str, Release | None]:
    """Per allowed version, the newest release at least lag_days old, or None."""
    limit = now - timedelta(days=lag_days)
    out: dict[str, Release | None] = {}
    for version in versions:
        old_enough = [r for r in by_version.get(version, []) if r.released <= limit]
        out[version] = old_enough[0] if old_enough else None
    return out


def range_of(release: Release) -> dict:
    return {
        "@odata.type": RANGE_TYPE,
        "description": f"Windows 11 {release.version} ({release.kb})",
        "lowestVersion": f"10.0.{release.build}.{release.revision}",
        "highestVersion": f"10.0.{release.build}.{HIGH_REVISION}",
    }


def current_ranges(policy: dict) -> dict[int, tuple[int, int]]:
    """Build -> (lowest revision, highest revision) of the policy's ranges."""
    ranges = policy.get("validOperatingSystemBuildRanges") if isinstance(policy, dict) else None
    out: dict[int, tuple[int, int]] = {}
    for entry in ranges if isinstance(ranges, list) else []:
        if not isinstance(entry, dict):
            continue
        low = _VERSION.match(str(entry.get("lowestVersion", "")))
        high = _VERSION.match(str(entry.get("highestVersion", "")))
        if low and high and low.group(1) == high.group(1):
            out[int(low.group(1))] = (int(low.group(2)), int(high.group(2)))
    return out


def compare(current: tuple[int, int] | None, proposed: Release | None) -> str:
    """One of same, raise, lower, first (no range yet) or missing (no proposal)."""
    if proposed is None:
        return "missing"
    if current is None:
        return "first"
    if proposed.revision == current[0]:
        return "same"
    return "raise" if proposed.revision > current[0] else "lower"


def device_version(os_version: str) -> tuple[int, int | None] | None:
    """(build, revision or None) of a Windows 11 osVersion; None otherwise."""
    match = _OS_VERSION.match(os_version if isinstance(os_version, str) else "")
    if not match:
        return None
    build = int(match.group(1))
    if build < WINDOWS_11_FIRST_BUILD:
        return None
    return build, int(match.group(2)) if match.group(2) is not None else None


def fleet(devices: list[dict], thresholds: dict[int, int]) -> dict:
    """Devices per build against the thresholds, plus those that fit no build.

    Per build with a threshold: devices (count), below (devices under the
    threshold) and revision_unknown (no revision reported). Apart:
    other_windows_11 (build without threshold), not_reported and not_windows_11 (a
    Windows build below Windows 11: a policy that targets it makes it non-compliant).
    """
    out: dict = {build: {"devices": 0, "below": [], "revision_unknown": []} for build in thresholds}
    out["other_windows_11"] = []
    out["not_reported"] = []
    out["not_windows_11"] = []
    for device in devices:
        raw = device.get("osVersion") if isinstance(device, dict) else None
        if not raw:
            out["not_reported"].append(device)
            continue
        version = device_version(raw)
        if version is None:
            if _OS_VERSION.match(raw if isinstance(raw, str) else ""):
                out["not_windows_11"].append(device)
            continue
        build, rev = version
        if build not in thresholds:
            out["other_windows_11"].append(device)
            continue
        row = out[build]
        row["devices"] += 1
        if rev is None:
            row["revision_unknown"].append(device)
        elif rev < thresholds[build]:
            row["below"].append(device)
    return out


def policy_body(ranges: list[dict], grace_days: int) -> dict:
    """Body of the compliance policy the tool creates: build ranges only."""
    return {
        "@odata.type": POLICY_TYPE,
        "displayName": POLICY_NAME,
        "description": f"{MARKER} IntuneAppFastDeploy manages the build ranges of this policy.",
        "roleScopeTagIds": ["0"],
        "validOperatingSystemBuildRanges": ranges,
        "scheduledActionsForRule": [
            {
                "ruleName": "PasswordRequired",
                "scheduledActionConfigurations": [
                    {
                        "actionType": "block",
                        "gracePeriodHours": grace_days * 24,
                        "notificationTemplateId": "",
                        "notificationMessageCCList": [],
                    }
                ],
            }
        ],
    }


def is_ours(policy: dict) -> bool:
    if not isinstance(policy, dict) or policy.get("@odata.type") != POLICY_TYPE:
        return False
    return MARKER in str(policy.get("description") or "")
