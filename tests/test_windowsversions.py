from datetime import UTC, datetime

from iafd import windowsversions

from .windowsbuild_data import catalog_item, feature_item, revision

WHEN = "2026-05-12T00:00:00Z"


def _item(kb, rev, **kwargs):
    return catalog_item(kb, WHEN, [revision("24H2", 26100, rev, kb, WHEN)], **kwargs)


def test_the_catalog_keeps_every_classification_and_cadence():
    other = _item("KB2", 7250)
    other["classification"] = "nonSecurity"
    items = [_item("KB3", 7300, cadence="outOfBand"), _item("KB1", 7171), other]
    rows = windowsversions.catalog_revisions(items)[26100]
    assert [r.revision for r in rows] == [7171, 7250, 7300]
    assert [(r.security, r.monthly) for r in rows] == [(True, True), (False, True), (True, False)]


def test_the_catalog_reads_exploited_vulnerabilities_and_severity():
    item = _item("KB1", 7171, exploited=("CVE-2026-1111",), severity="Critical")
    row = windowsversions.catalog_revisions([item])[26100][0]
    assert row.exploited == ("CVE-2026-1111",)
    assert row.severity == "critical"


def test_the_catalog_reads_windows_10():
    rev = revision("22H2", 19045, 5131, "KB9", WHEN, product="Windows 10")
    rows = windowsversions.catalog_revisions([catalog_item("KB9", WHEN, [rev])])[19045]
    assert (rows[0].product, rows[0].version) == ("Windows 10", "22H2")


def test_unusable_revisions_are_skipped():
    no_build = revision("24H2", 26100, 1, "KB1", WHEN)
    del no_build["osBuild"]
    soon = revision("24H2", 26100, 2, "KB1", "soon")
    server = revision("24H2", 26100, 3, "KB1", WHEN, product="Windows Server 2025")
    item = catalog_item("KB1", WHEN, [no_build, soon, server, "junk"])
    assert windowsversions.catalog_revisions([item, "junk"]) == {}


def test_end_of_support_comes_from_feature_items():
    items = [
        feature_item("Windows 11, version 24H2", "2027-10-12T00:00:00Z"),
        feature_item("Windows 11, version 25H2", None),
        _item("KB1", 7171),
    ]
    assert windowsversions.end_of_support(items) == {
        ("Windows 11", "24H2"): datetime(2027, 10, 12, tzinfo=UTC)
    }


def test_exploited_vulnerabilities_are_deduplicated_in_catalog_order():
    item = _item("KB1", 7171, exploited=("CVE-2", "CVE-1", "CVE-2"))
    row = windowsversions.catalog_revisions([item])[26100][0]
    assert row.exploited == ("CVE-2", "CVE-1")


def test_a_severity_that_is_not_a_string_gives_an_empty_one():
    item = _item("KB1", 7171, severity="x")
    item["cveSeverityInformation"]["maxSeverityLevel"] = 3
    assert windowsversions.catalog_revisions([item])[26100][0].severity == ""


def test_end_of_support_keeps_the_latest_date_of_a_duplicate():
    items = [
        feature_item("Windows 11, version 24H2", "2027-10-12T00:00:00Z"),
        feature_item("Windows 11, version 24H2", "2028-10-12T00:00:00Z"),
        feature_item("Windows 11, version 24H2", "2026-10-12T00:00:00Z"),
    ]
    assert windowsversions.end_of_support(items) == {
        ("Windows 11", "24H2"): datetime(2028, 10, 12, tzinfo=UTC)
    }


def test_end_of_support_reads_windows_10():
    items = [feature_item("Windows 10, version 22H2", "2025-10-14T00:00:00Z")]
    assert windowsversions.end_of_support(items) == {
        ("Windows 10", "22H2"): datetime(2025, 10, 14, tzinfo=UTC)
    }
