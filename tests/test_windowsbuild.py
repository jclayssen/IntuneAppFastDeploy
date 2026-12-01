from datetime import UTC, datetime

from iafd import windowsbuild as wb

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def revision(version, build, rev, date, product="Windows 11", kb="KB5000001"):
    return {
        "displayName": f"{product}, version {version}, build {build}.{rev}",
        "releaseDateTime": date,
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


def item(revisions, classification="security", cadence="monthly"):
    return {
        "@odata.type": "#microsoft.graph.windowsQualityUpdateCatalogItem",
        "id": "x",
        "classification": classification,
        "qualityUpdateCadence": cadence,
        "productRevisions": revisions,
    }


def catalog():
    return [
        item(
            [
                revision("24H2", 26100, 7171, "2026-11-11T17:00:00.0000000Z", kb="KB11"),
                revision("25H2", 26200, 7171, "2026-11-11T17:00:00Z", kb="KB11"),
                revision("22H2", 19045, 6000, "2026-11-11T17:00:00Z", "Windows 10"),
            ]
        ),
        item([revision("24H2", 26100, 7000, "2026-10-14T17:00:00Z", kb="KB10")]),
        item([revision("24H2", 26100, 7100, "2026-10-20T17:00:00Z")], "nonSecurity"),
        item([revision("24H2", 26100, 7150, "2026-11-01T17:00:00Z")], cadence="outOfBand"),
        item([revision("23H2", 22631, 5000, "2026-10-14T17:00:00Z")]),
        {"classification": "security"},
        "junk",
        item([{"versionName": "24H2", "productName": "Windows 11"}, "bad"]),
    ]


def test_releases_keep_monthly_security_windows_11_revisions():
    got = wb.releases(catalog())
    assert [r.revision for r in got["24H2"]] == [7171, 7000]
    assert got["24H2"][0] == wb.Release(
        "24H2", 26100, 7171, "KB11", datetime(2026, 11, 11, 17, tzinfo=UTC)
    )
    assert [r.revision for r in got["25H2"]] == [7171]


def test_only_windows_11_revisions_of_allowed_versions_count():
    got = wb.releases(catalog())
    assert "22H2" not in got  # Windows 10
    result = wb.propose(got, ["24H2"], 0, NOW)
    assert set(result) == {"24H2"}


def test_the_proposal_waits_lag_days():
    got = wb.releases(catalog())  # newest is 20 days before NOW
    late = datetime(2026, 11, 21, tzinfo=UTC)  # newest is 10 days old
    assert wb.propose(got, ["24H2"], 14, late)["24H2"].revision == 7000
    assert wb.propose(got, ["24H2"], 7, late)["24H2"].revision == 7171


def test_a_version_absent_from_the_catalog_has_no_proposal():
    got = wb.releases(catalog())
    assert wb.propose(got, ["24H2", "26H1"], 14, NOW)["26H1"] is None


def test_ranges_are_built_from_a_release():
    rel = wb.Release("24H2", 26100, 7171, "KB11", NOW)
    assert wb.range_of(rel) == {
        "@odata.type": "#microsoft.graph.operatingSystemVersionRange",
        "description": "Windows 11 24H2 (KB11)",
        "lowestVersion": "10.0.26100.7171",
        "highestVersion": "10.0.26100.65535",
    }
    policy = {"validOperatingSystemBuildRanges": [wb.range_of(rel), {"x": 1}, "bad"]}
    assert wb.current_ranges(policy) == {26100: (7171, 65535)}
    assert wb.current_ranges({}) == {}


def test_a_lower_proposal_is_a_decrease():
    rel = wb.Release("24H2", 26100, 7000, "KB10", NOW)
    assert wb.compare((7171, 65535), rel) == "lower"
    assert wb.compare((7000, 65535), rel) == "same"
    assert wb.compare((6000, 65535), rel) == "raise"


def test_a_version_without_range_is_a_first():
    rel = wb.Release("24H2", 26100, 7000, "KB10", NOW)
    assert wb.compare(None, rel) == "first"
    assert wb.compare((7000, 65535), None) == "missing"
    assert wb.compare(None, None) == "missing"


def test_inventory_versions_are_read():
    assert wb.device_version("10.0.26100.7171") == (26100, 7171)
    assert wb.device_version("10.0.26100") == (26100, None)
    assert wb.device_version("") is None
    assert wb.device_version("10.0.19045.5000") is None
    assert wb.device_version("garbage") is None


def test_fleet_counts_devices_below_and_apart():
    devices = [
        {"id": "1", "osVersion": "10.0.26100.7000"},
        {"id": "2", "osVersion": "10.0.26100.7171"},
        {"id": "3", "osVersion": "10.0.26100"},
        {"id": "4", "osVersion": "10.0.26200.1"},
        {"id": "5", "osVersion": ""},
        {"id": "6", "osVersion": "10.0.19045.1"},
        {"id": "7"},
    ]
    out = wb.fleet(devices, {26100: 7171})
    assert out[26100]["devices"] == 3
    assert [d["id"] for d in out[26100]["below"]] == ["1"]
    assert [d["id"] for d in out[26100]["revision_unknown"]] == ["3"]
    assert [d["id"] for d in out["other_windows_11"]] == ["4"]
    assert [d["id"] for d in out["not_reported"]] == ["5", "7"]
    assert [d["id"] for d in out["not_windows_11"]] == ["6"]


def test_the_policy_body_is_marked_and_holds_only_ranges():
    rel = wb.Release("24H2", 26100, 7171, "KB11", NOW)
    body = wb.policy_body([wb.range_of(rel)], 2)
    assert body["@odata.type"] == "#microsoft.graph.windows10CompliancePolicy"
    assert body["displayName"] == wb.POLICY_NAME
    assert wb.MARKER in body["description"]
    assert body["roleScopeTagIds"] == ["0"]
    assert body["validOperatingSystemBuildRanges"] == [wb.range_of(rel)]
    action = body["scheduledActionsForRule"][0]["scheduledActionConfigurations"][0]
    assert action["actionType"] == "block"
    assert action["gracePeriodHours"] == 48
    assert wb.is_ours(body)
    assert not wb.is_ours({**body, "description": "other"})
    assert not wb.is_ours({**body, "@odata.type": "#microsoft.graph.iosCompliancePolicy"})
