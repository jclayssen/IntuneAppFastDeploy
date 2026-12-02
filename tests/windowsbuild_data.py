"""A Windows update catalog and a fleet of Windows 11 versions, for the Windows build tests.

Dates are relative to ``now``: the catalog stays meaningful whatever day the tests run.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from iafd import windowsbuild

from .fake_intune import FakeIntune

# (days ago, KB, revision of 24H2/25H2): one monthly security release each.
MONTHLY = [(5, "KB5072033", 7462), (20, "KB5070773", 7171), (50, "KB5066835", 6899)]
# Osversion of each demo device, in the order the demo adds them.
OS_VERSIONS = [
    "10.0.26100.7171",  # 24H2, at the threshold
    "10.0.26100.6899",  # 24H2, below
    "10.0.26100",  # 24H2, revision unknown
    "10.0.26200.7462",  # 25H2, above
    "10.0.26200.6584",  # 25H2, below
    "10.0.22631.4460",  # 23H2: another Windows 11 version
    "",  # not reported
    "10.0.19045.5131",  # Windows 10: not counted
]


def stamp(now: datetime, days: float) -> str:
    return (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def revision(
    version: str, build: int, rev: int, kb: str, released: str, product: str = "Windows 11"
) -> dict:
    return {
        "displayName": f"{product}, version {version}, build {build}.{rev}",
        "releaseDateTime": released,
        "versionName": version,
        "productName": product,
        "osBuild": {
            "majorVersionNumber": 10,
            "minorVersionNumber": 0,
            "buildNumber": build,
            "updateBuildRevision": rev,
        },
        "knowledgeBaseArticle": {"articleId": kb, "articleUrl": ""},
    }


def catalog_item(
    kb: str,
    released: str,
    revisions: list[dict],
    cadence="monthly",
    exploited: tuple[str, ...] = (),
    severity: str = "",
) -> dict:
    item = {
        "@odata.type": "#microsoft.graph.windowsQualityUpdateCatalogItem",
        "id": f"item-{kb}",
        "displayName": f"{kb} security update",
        "releaseDateTime": released,
        "kbArticleId": kb,
        "classification": "security",
        "qualityUpdateCadence": cadence,
        "productRevisions": revisions,
    }
    if exploited or severity:
        item["cveSeverityInformation"] = severity_info(exploited, severity)
    return item


def severity_info(exploited: tuple[str, ...], severity: str) -> dict:
    """The ``cveSeverityInformation`` of a quality item."""
    return {
        "maxSeverityLevel": severity,
        "exploitedCves": [{"cveNumber": c, "cveInformationUrl": ""} for c in exploited],
    }


def feature_item(version_text: str, end: str | None) -> dict:
    return {
        "@odata.type": "#microsoft.graph.windowsFeatureUpdateCatalogItem",
        "id": f"feature-{version_text}",
        "displayName": version_text,
        "version": version_text,
        "endOfSupportDate": end,
    }


def catalog(now: datetime) -> list[dict]:
    """24H2 and 25H2 every month; 23H2 last served four months ago."""
    items = []
    for days, kb, rev in MONTHLY:
        released = stamp(now, days)
        items.append(
            catalog_item(
                kb,
                released,
                [
                    revision("24H2", 26100, rev, kb, released),
                    revision("25H2", 26200, rev, kb, released),
                ],
            )
        )
    old = stamp(now, 120)
    items.append(catalog_item("KB5060999", old, [revision("23H2", 22631, 5472, "KB5060999", old)]))
    return items


def seed(intune: FakeIntune, now: datetime) -> None:
    """The catalog, and the Windows 11 versions of the demo devices."""
    intune.windows_update_catalog = catalog(now)
    for device, os_version in zip(intune.devices.values(), OS_VERSIONS, strict=False):
        device["osVersion"] = os_version


def policy_with(intune: FakeIntune, ranges: dict[int, int], marked: bool = True) -> str:
    """A policy in the fake tenant with one range per build (build -> lowest revision)."""
    body = windowsbuild.policy_body(
        [
            {
                "@odata.type": windowsbuild.RANGE_TYPE,
                "description": f"build {build}",
                "lowestVersion": f"10.0.{build}.{low}",
                "highestVersion": f"10.0.{build}.{windowsbuild.HIGH_REVISION}",
            }
            for build, low in ranges.items()
        ],
        0,
    )
    if not marked:
        body["description"] = "Made by hand"
    policy_id = f"7e57{len(intune.compliance_policies):04d}-0000-0000-0000-000000000001"
    intune.compliance_policies[policy_id] = {
        **body,
        "id": policy_id,
        "createdDateTime": "2026-06-01T00:00:00Z",
    }
    intune.compliance_assignments[policy_id] = []
    return policy_id
