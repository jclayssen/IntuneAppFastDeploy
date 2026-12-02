import json
from datetime import UTC, datetime, timedelta

import pytest

from iafd import windowsversions

from .windowsbuild_data import MONTHLY, catalog_item, feature_item, revision, stamp

WHEN = "2026-05-12T00:00:00Z"
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
LAG = 14
GUID = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"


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


# --------------------------------------------------------------------------- classifying devices


def _release(kb, rev, days, build=26100, version="24H2", product="Windows 11", **kwargs):
    """One catalog item released ``days`` before NOW, for one revision."""
    when = stamp(NOW, days)
    return catalog_item(kb, when, [revision(version, build, rev, kb, when, product)], **kwargs)


def _items(*extra, cves=None):
    """MONTHLY as Windows 11 24H2 monthly security items, plus ``extra``."""
    cves = cves or {}
    monthly = [_release(kb, rev, days, exploited=cves.get(rev, ())) for days, kb, rev in MONTHLY]
    return monthly + list(extra)


def _device(os_version="10.0.26100.7171", **fields):
    return {
        "id": GUID,
        "deviceName": "PC-ANA",
        "userPrincipalName": "ana@contoso.com",
        "userDisplayName": "Ana Lopez",
        "emailAddress": "ana@contoso.com",
        "osVersion": os_version,
        "skuFamily": "Enterprise",
        "lastSyncDateTime": stamp(NOW, 1),
        **fields,
    }


def _row(os_version, items=None, report=None, **fields):
    catalog = windowsversions.read_catalog(_items() if items is None else items)
    return windowsversions.classify(_device(os_version, **fields), catalog, report, LAG, NOW)


def _report(build="26100.7300", day=None, month=None, updated=None, drop=(), **fields):
    """A Windows Update status report as the script writes it, parsed; ``drop``: keys an
    older script did not write."""
    data = {
        "DisplayVersion": "24H2",
        "Build": build,
        "LastUpdateKB": "KB5072033",
        "LastUpdateDate": day or (NOW - timedelta(days=4)).strftime("%Y-%m-%d"),
        "LastUpdateMonth": month or (NOW - timedelta(days=4)).strftime("%Y-%m"),
        "LastUpdateBuild": build,
        "DaysSinceLastUpdate": 4,
        "RebootPending": False,
        "WuauservStartType": "Manual",
        "WuauservStatus": "Running",
        "LastResult": "Succeeded",
        "HotpatchEnrolled": True,
        "VbsRunning": True,
        **fields,
    }
    written = {key: value for key, value in data.items() if key not in drop}
    return windowsversions.parse_report(json.dumps(written), updated or stamp(NOW, 1), NOW)


def _on(kb, rev, released, **kwargs):
    """One Windows 11 24H2 catalog item released at ``released``, for one revision."""
    return catalog_item(kb, released, [revision("24H2", 26100, rev, kb, released)], **kwargs)


# One monthly security release a month (MONTHLY has two in November).
ONE_A_MONTH = (
    ("KB5065426", 6584, "2026-09-09T17:00:00Z"),
    ("KB5066835", 6899, "2026-10-14T17:00:00Z"),
    ("KB5070773", 7171, "2026-11-11T17:00:00Z"),
)


def _one_a_month(*extra):
    return [_on(kb, rev, when) for kb, rev, when in ONE_A_MONTH] + list(extra)


def test_a_device_on_the_newest_old_enough_release_is_up_to_date():
    row = _row("10.0.26100.7171")
    assert row["state"] == "up_to_date"
    assert row["reason"] == ""
    assert row["patch"]["kb"] == "KB5070773"
    assert row["patch"]["month"] == (NOW - timedelta(days=20)).strftime("%Y-%m")
    assert row["behind"] == 0
    assert (row["product"], row["version"], row["group"]) == (
        "Windows 11",
        "24H2",
        "Windows 11 24H2",
    )
    assert row["build"] == "26100.7171"


def test_a_device_two_releases_back_is_behind_by_one():
    row = _row("10.0.26100.6899")
    assert row["state"] == "behind"
    assert row["behind"] == 1  # 7462 is younger than the delay
    assert row["oldest_missing"] == (NOW - timedelta(days=20)).strftime("%Y-%m")
    assert row["patch"]["kb"] == "KB5066835"


def test_the_exploited_flag_ignores_the_delay_and_counts_out_of_band():
    out_of_band = _release(
        "KB5072999",
        7500,
        3,
        cadence="outOfBand",
        exploited=("CVE-2026-2222",),
        severity="Critical",
    )
    items = _items(out_of_band, cves={7462: ("CVE-2026-1111",)})
    row = _row("10.0.26100.7171", items)
    assert row["state"] == "up_to_date"
    assert row["behind"] == 0
    assert row["exploited"] == ["CVE-2026-1111", "CVE-2026-2222"]
    assert row["severity"] == "critical"


def test_the_exploited_list_and_severity_only_look_at_what_is_missing():
    old = _release("KB1", 7000, 30, exploited=("CVE-2026-0001",), severity="Critical")
    unknown = _release("KB2", 7480, 4, cadence="outOfBand", severity="Apocalyptic")
    low = _release("KB3", 7490, 3, cadence="outOfBand", severity="Low")
    row = _row("10.0.26100.7171", _items(old, unknown, low))
    assert row["exploited"] == []
    assert row["severity"] == "low"


def test_exploited_vulnerabilities_are_ordered_by_release_then_number():
    first = _release("KB1", 7480, 4, cadence="outOfBand", exploited=("CVE-9", "CVE-1"))
    second = _release("KB2", 7490, 3, cadence="outOfBand", exploited=("CVE-5", "CVE-1"))
    row = _row("10.0.26100.7462", _items(second, first))
    assert row["exploited"] == ["CVE-1", "CVE-9", "CVE-5"]


def test_a_non_security_revision_keeps_the_security_level_below():
    other = _release("KB5071111", 7250, 15)
    other["classification"] = "nonSecurity"
    row = _row("10.0.26100.7250", _items(other))
    assert row["patch"]["kb"] == "KB5070773"
    assert row["state"] == "up_to_date"


def test_a_missing_out_of_band_release_older_than_the_delay_is_not_behind():
    out_of_band = _release("KB5071999", 7200, 16, cadence="outOfBand", exploited=("CVE-3",))
    row = _row("10.0.26100.7171", _items(out_of_band))
    assert (row["state"], row["behind"], row["oldest_missing"]) == ("up_to_date", 0, "")
    assert row["exploited"] == ["CVE-3"]


def test_a_missing_non_security_release_older_than_the_delay_is_not_behind():
    other = _release("KB5071111", 7250, 15)
    other["classification"] = "nonSecurity"
    row = _row("10.0.26100.7171", _items(other))
    assert (row["state"], row["behind"], row["oldest_missing"]) == ("up_to_date", 0, "")


def test_a_revision_not_in_the_catalog_is_never_behind_on_its_build_alone():
    row = _row("10.0.26100.7300")
    assert (row["state"], row["reason"]) == ("unknown", "revision_not_in_catalog")
    assert row["patch"] is None
    assert row["behind"] == 0


def test_a_hotpatch_report_settles_the_patch_level_to_the_month_of_its_title():
    for enrolled in (True, None):
        report = _report(month="2026-11", HotpatchEnrolled=enrolled)
        row = _row("10.0.26100.7300", _one_a_month(), report)
        assert (row["patch"]["kb"], row["patch"]["month"]) == ("KB5070773", "2026-11")
        assert (row["state"], row["reason"]) == ("up_to_date", "")
        assert row["hotpatch"] is enrolled
    # The install date plays no part: only the month of the title does.
    undated = _row("10.0.26100.7300", _one_a_month(), _report(month="2026-11", LastUpdateDate=None))
    assert undated["patch"]["kb"] == "KB5070773"


def test_a_late_install_of_the_previous_months_hotpatch_is_behind():
    # October's hotpatch installed the day after November's release (off over Patch Tuesday):
    # the install date would credit November, the title says October.
    items = [
        _on("KB5066835", 7171, "2026-10-14T17:00:00Z"),
        _on("KB5070773", 7462, "2026-11-11T17:00:00Z", exploited=("CVE-2026-1111",)),
    ]
    row = _row("10.0.26100.7300", items, _report(month="2026-10", day="2026-11-12"))
    assert (row["patch"]["kb"], row["patch"]["month"]) == ("KB5066835", "2026-10")
    assert (row["state"], row["behind"], row["oldest_missing"]) == ("behind", 1, "2026-11")
    assert row["exploited"] == ["CVE-2026-1111"]


def test_a_month_with_two_monthly_releases_settles_to_the_earliest():
    # MONTHLY releases 7171 and 7462 in November: the title cannot tell them apart.
    report = _report(month="2026-11")
    row = _row("10.0.26100.7300", _items(cves={7462: ("CVE-2026-1111",)}), report)
    assert row["patch"]["kb"] == "KB5070773"
    assert row["exploited"] == ["CVE-2026-1111"]
    assert (row["state"], row["behind"]) == ("up_to_date", 0)  # 7462 is younger than the delay


def test_a_settled_hotpatch_misses_every_security_release_after_its_level():
    out_of_band = _on(
        "KB5067999", 7200, "2026-10-28T17:00:00Z", cadence="outOfBand", exploited=("CVE-3",)
    )
    row = _row("10.0.26100.7300", _one_a_month(out_of_band), _report(month="2026-10"))
    assert row["patch"]["kb"] == "KB5066835"
    assert row["exploited"] == ["CVE-3"]  # 7200 is below 7300, yet published after the level
    assert (row["state"], row["behind"]) == ("behind", 1)  # November's, 20 days old


def test_a_month_without_a_release_of_the_build_settles_nothing():
    for month in ("2026-08", "2026-12"):
        row = _row("10.0.26100.7300", _one_a_month(), _report(month=month))
        assert (row["state"], row["reason"]) == ("unknown", "revision_not_in_catalog")
        assert row["patch"] is None


def test_a_report_of_an_older_script_without_the_month_settles_nothing():
    row = _row("10.0.26100.7300", _one_a_month(), _report(drop=("LastUpdateMonth",)))
    assert row["report"]["last_update_month"] is None
    assert (row["state"], row["reason"]) == ("unknown", "revision_not_in_catalog")


def test_a_report_about_another_build_settles_nothing_even_if_its_last_update_matches():
    report = _report(month="2026-11", Build="26100.7171")
    assert report["last_update_build"] == "26100.7300"
    row = _row("10.0.26100.7300", _one_a_month(), report)
    assert (row["state"], row["reason"]) == ("unknown", "revision_not_in_catalog")
    assert row["patch"] is None


def test_a_report_that_does_not_describe_the_device_settles_nothing():
    reports = [
        _report(build="26100.7171"),
        _report(HotpatchEnrolled=False),
        _report(LastUpdateBuild=""),
        _report(LastUpdateBuild="26100.7171"),
        _report(LastUpdateMonth=""),
        _report(LastUpdateMonth=None),
        _report(LastUpdateMonth="2026-13"),
        _report(LastUpdateMonth="11-2026"),
        _report(LastUpdateMonth=202611),
    ]
    for report in reports:
        row = _row("10.0.26100.7300", _one_a_month(), report)
        assert (row["state"], row["reason"]) == ("unknown", "revision_not_in_catalog")
        assert row["patch"] is None


def test_a_version_past_its_end_of_support_ranks_first():
    ended = feature_item("Windows 11, version 24H2", stamp(NOW, 1))
    for os_version in ("10.0.26100.7171", "10.0.26100.6899", "10.0.26100"):
        row = _row(os_version, _items(ended))
        assert row["state"] == "out_of_support"
        assert row["end_of_support"] == stamp(NOW, 1)
    assert _row("10.0.26100.6899", _items(ended))["behind"] == 1
    later = feature_item("Windows 11, version 24H2", stamp(NOW, -30))
    assert _row("10.0.26100.7171", _items(later))["state"] == "up_to_date"


def test_what_cannot_be_told_is_never_up_to_date():
    rows = {
        "not_reported": _row(""),
        "no_revision": _row("10.0.26100"),
        "catalog_unavailable": windowsversions.classify(
            _device(), windowsversions.read_catalog(None), None, LAG, NOW
        ),
        "build_not_in_catalog": _row("10.0.22000.2538"),
        # Older than every release the catalog holds, none of them older than the delay.
        "older_than_catalog": _row("10.0.26100.100", [_release("KB5072033", 7462, 5)]),
    }
    for reason, row in rows.items():
        assert (row["state"], row["reason"]) == ("unknown", reason)
        assert row["patch"] is None
        assert row["behind"] == 0
        assert row["behind_at_least"] is False
    assert rows["not_reported"]["group"] == "not_reported"
    assert _row("Windows 11")["reason"] == "not_reported"
    assert _row("10.0." + "9" * 5000)["reason"] == "not_reported"


def test_a_listed_revision_below_every_monthly_release_is_older_than_the_catalog():
    early = _release("KB5060000", 6000, 70, cadence="outOfBand", exploited=("CVE-2026-0001",))
    row = _row("10.0.26100.6000", _items(early))
    assert (row["state"], row["reason"]) == ("behind", "older_than_catalog")
    assert (row["behind"], row["behind_at_least"]) == (2, True)
    # The out-of-band release it runs is not missing.
    assert "CVE-2026-0001" not in row["exploited"]


def test_out_of_support_keeps_the_at_least_count():
    ended = feature_item("Windows 11, version 24H2", stamp(NOW, 1))
    row = _row("10.0.26100.100", _items(ended))
    assert (row["state"], row["reason"]) == ("out_of_support", "older_than_catalog")
    assert (row["behind"], row["behind_at_least"]) == (2, True)
    assert row["patch"] is None


def test_a_device_older_than_the_catalog_is_behind_by_at_least_its_releases():
    exploited = _release("KB5070773", 7171, 20, exploited=("CVE-2026-3333",), severity="Critical")
    items = [_release("KB5072033", 7462, 5), exploited, _release("KB5066835", 6899, 50)]
    row = _row("10.0.26100.100", items)
    assert (row["state"], row["reason"]) == ("behind", "older_than_catalog")
    assert (row["behind"], row["behind_at_least"]) == (2, True)
    assert row["oldest_missing"] == stamp(NOW, 50)[:7]
    assert row["patch"] is None
    assert (row["exploited"], row["severity"]) == (["CVE-2026-3333"], "critical")
    assert _row("10.0.26100.7171", items)["behind_at_least"] is False


def test_a_device_older_than_the_catalog_ranks_with_the_most_behind():
    items = _items(_release("KB5063878", 6584, 80))
    devices = [
        _fleet_device("A-exact", "10.0.26100.6584"),
        _fleet_device("B-unknown", "10.0.26100"),
        _fleet_device("C-older", "10.0.26100.100"),
    ]
    rows = windowsversions.fleet(devices, windowsversions.read_catalog(items), {}, LAG, NOW)
    assert [
        (r["name"], r["state"], r["behind"], r["behind_at_least"]) for r in rows["devices"]
    ] == [
        ("C-older", "behind", 3, True),
        ("A-exact", "behind", 2, False),
        ("B-unknown", "unknown", 0, False),
    ]


def test_an_empty_catalog_is_unavailable():
    catalog = windowsversions.read_catalog([])
    assert catalog.available is False
    row = windowsversions.classify(_device(), catalog, None, LAG, NOW)
    assert (row["state"], row["reason"]) == ("unknown", "catalog_unavailable")


def test_a_build_the_catalog_does_not_list_takes_its_version_from_the_report():
    report = _report(build="22000.2538", DisplayVersion="21H2")
    row = _row("10.0.22000.2538", report=report)
    assert (row["product"], row["version"], row["group"]) == (
        "Windows 11",
        "21H2",
        "Windows 11 21H2",
    )
    other = _row("10.0.22000.2538", report=_report(build="26100.7171"))
    assert (other["version"], other["group"]) == ("", "Windows 11")
    old = _row("10.0.19044.1288")
    assert (old["product"], old["group"], old["reason"]) == (
        "Windows 10",
        "Windows 10",
        "build_not_in_catalog",
    )


def test_odd_device_fields_do_not_break_a_row():
    device = {"id": 7, "deviceName": 42, "osVersion": "10.0.26100.7171"}
    catalog = windowsversions.read_catalog(_items())
    row = windowsversions.classify(device, catalog, None, LAG, NOW)
    assert (row["name"], row["user"], row["user_name"], row["email"]) == ("42", "", "", "")
    assert (row["id"], row["last_sync"], row["sync_days"]) == ("7", "", None)
    assert row["not_syncing"] is True
    assert row["state"] == "up_to_date"


TEXT_KEYS = (
    "id name user user_name email portal_url product version group build os_version edition "
    "reason oldest_missing severity end_of_support last_sync"
).split()


def test_wrong_types_anywhere_never_raise():
    odd = {
        "id": ["x"],
        "deviceName": None,
        "osVersion": 10.0,
        "skuFamily": 3,
        "lastSyncDateTime": "0001-01-01T00:00:00+05:00",
        "userPrincipalName": {"a": 1},
        "userDisplayName": True,
        "emailAddress": 1.5,
    }
    report = {
        "build": 5,
        "last_update_build": [],
        "last_update": 3,
        "last_update_month": 7,
        "hotpatch": "yes",
    }
    catalog = windowsversions.read_catalog(_items())
    devices = (odd, {}, {"osVersion": "10.0.26100.7300"}, {"osVersion": "10.0.22000.1"})
    for device in devices:
        for given in (report, "junk", None):
            row = windowsversions.classify(device, catalog, given, LAG, NOW)
            assert all(isinstance(row[key], str) for key in TEXT_KEYS)
            assert row["state"] == "unknown"
            assert row["hotpatch"] is None


def test_sync_age_and_hotpatch_flags():
    recent = _row("10.0.26100.7171", lastSyncDateTime=stamp(NOW, 2))
    assert (recent["sync_days"], recent["not_syncing"]) == (2, False)
    assert recent["last_sync"] == stamp(NOW, 2)
    assert recent["hotpatch"] is None
    stale = _row("10.0.26100.7171", lastSyncDateTime=stamp(NOW, 8))
    assert (stale["sync_days"], stale["not_syncing"]) == (8, True)
    on_edge = _row("10.0.26100.7171", lastSyncDateTime=stamp(NOW, 7))
    assert on_edge["not_syncing"] is False
    reported = _row("10.0.26100.7171", report=_report(build="26100.7171", HotpatchEnrolled=False))
    assert reported["hotpatch"] is False
    assert reported["report"]["reboot_pending"] is False


def test_a_device_that_never_synced_is_not_syncing():
    # Intune gives 0001-01-01T00:00:00Z to a device that never synced.
    for never in ("0001-01-01T00:00:00Z", "1999-12-31T23:59:59Z", "0001-01-01T00:00:00+05:00"):
        row = _row("10.0.26100.7171", lastSyncDateTime=never)
        assert (row["last_sync"], row["sync_days"], row["not_syncing"]) == ("", None, True)
    first = _row("10.0.26100.7171", lastSyncDateTime="2000-01-01T00:00:00Z")
    assert first["last_sync"] == "2000-01-01T00:00:00Z"
    assert first["sync_days"] > 9000 and first["not_syncing"] is True


def test_a_windows_10_device_is_grouped_as_windows_10():
    ten = _release("KB5046613", 5131, 20, build=19045, version="22H2", product="Windows 10")
    row = _row("10.0.19045.5131", _items(ten))
    assert (row["product"], row["version"], row["group"]) == (
        "Windows 10",
        "22H2",
        "Windows 10 22H2",
    )
    assert row["state"] == "up_to_date"


def test_a_server_is_listed_apart_without_contact():
    row = _row("10.0.26100.7171", skuFamily="ServerDatacenter")
    assert row["is_server"] is True
    assert row["group"] == "Windows Server"
    assert (row["user"], row["user_name"], row["email"]) == ("", "", "")
    assert row["state"] == "up_to_date"
    assert row["edition"] == "ServerDatacenter"
    assert _row("10.0.26100.7171")["is_server"] is False


@pytest.mark.parametrize("build", [14393, 17763, 20348, 25398, 26100])
def test_a_server_edition_on_a_build_windows_server_ships_with_is_a_server(build):
    assert _row(f"10.0.{build}.100", skuFamily="ServerStandard")["is_server"] is True


@pytest.mark.parametrize("build", [22631, 26200])
def test_a_server_edition_on_a_windows_11_build_of_pcs_stays_a_pc(build):
    """The edition alone would take the device out of the PC counts and its contact away."""
    row = _row(f"10.0.{build}.100", skuFamily="ServerDatacenter")
    assert row["is_server"] is False
    assert row["group"] != "Windows Server"
    assert row["user"] == "ana@contoso.com"
    assert row["edition"] == "ServerDatacenter"


def test_a_server_edition_on_a_windows_10_build_the_catalog_lists_stays_a_pc():
    windows_10 = _release("KB10", 6456, 30, build=19045, version="22H2", product="Windows 10")
    row = _row("10.0.19045.6456", _items(windows_10), skuFamily="ServerStandard")
    assert row["is_server"] is False
    # Without the catalog, nothing says 19045 is a PC build: the edition decides.
    assert _row("10.0.19045.6456", skuFamily="ServerStandard")["is_server"] is True


@pytest.mark.parametrize("build", [27500, 30000])
def test_a_server_edition_on_a_build_no_pc_is_known_to_have_is_a_server(build):
    """A newer Windows Server is not counted as a PC before the tool knows its build."""
    row = _row(f"10.0.{build}.1", skuFamily="ServerDatacenter")
    assert row["is_server"] is True
    assert row["group"] == "Windows Server"
    assert row["user"] == ""


@pytest.mark.parametrize("os_version", ["", "Windows", "11.0.1.2"])
def test_a_server_edition_without_a_version_it_can_read_is_a_server(os_version):
    row = _row(os_version, skuFamily="ServerDatacenter")
    assert row["is_server"] is True
    assert row["group"] == "Windows Server"
    assert _row(os_version)["group"] == windowsversions.NOT_REPORTED


def test_free_text_of_a_device_and_of_its_report_is_cut():
    long = "x" * 10_000
    report = _report(LastResult=long, WuauservStatus=long, LastUpdateKB=long)
    row = _row(
        "10.0.26100.7171",
        report=report,
        deviceName=long,
        userPrincipalName=long,
        userDisplayName=long,
        emailAddress=long,
        skuFamily=long,
    )
    for key in ("name", "user", "user_name", "email", "edition"):
        assert len(row[key]) == windowsversions.MAX_TEXT
    for key in ("last_result", "service_status", "last_kb"):
        assert len(report[key]) == windowsversions.MAX_TEXT


def test_a_server_takes_no_end_of_support_from_windows_client_versions():
    ended = feature_item("Windows 11, version 24H2", stamp(NOW, 1))
    row = _row("10.0.26100.7171", _items(ended), skuFamily="ServerStandard")
    assert (row["state"], row["end_of_support"]) == ("up_to_date", "")


def test_parse_report_reads_known_fields_and_rejects_the_rest():
    for output in ('{"Error":"x"}', "plain text", "", "[1, 2]", "{not json", None):
        assert windowsversions.parse_report(output, stamp(NOW, 1), NOW) is None
    sample = (
        '{"DisplayVersion":"24H2","Build":"26100.4946","LastUpdateKB":"KB5046617",'
        '"LastUpdateDate":"2026-11-20","LastUpdateMonth":"2026-11","LastUpdateBuild":"26100.4946",'
        '"DaysSinceLastUpdate":11,"RebootPending":false,"WuauservStartType":"Manual",'
        '"WuauservStatus":"Running","LastResult":"Succeeded","HotpatchEnrolled":true,'
        '"VbsRunning":null}'
    )
    assert windowsversions.parse_report(sample, stamp(NOW, 1), NOW) == {
        "version": "24H2",
        "build": "26100.4946",
        "last_kb": "KB5046617",
        "last_update": "2026-11-20",
        "last_update_month": "2026-11",
        "last_update_build": "26100.4946",
        "days_since": 11,
        "reboot_pending": False,
        "service_start": "Manual",
        "service_status": "Running",
        "last_result": "Succeeded",
        "hotpatch": True,
        "vbs": None,
        "reported_at": stamp(NOW, 1),
        "fresh": True,
    }
    odd = _report(RebootPending="yes", DaysSinceLastUpdate=True, Build=26100, VbsRunning=1)
    assert odd["reboot_pending"] is None
    assert (odd["days_since"], odd["build"], odd["vbs"]) == (None, None, None)
    for month in ("2026-00", "2026-13", "2026-1", " 2026-11", "2026-11-05", "", 202611, None):
        assert _report(LastUpdateMonth=month)["last_update_month"] is None
    for month in ("2026-01", "2026-12"):
        assert _report(LastUpdateMonth=month)["last_update_month"] == month
    assert _report(updated=stamp(NOW, 4))["fresh"] is False
    assert _report(updated=stamp(NOW, 3))["fresh"] is True
    unknown_date = windowsversions.parse_report('{"Build":"1"}', "", NOW)
    assert (unknown_date["reported_at"], unknown_date["fresh"]) == ("", False)


def _fleet_device(name, os_version, **fields):
    return _device(os_version, id=f"dev-{name}", deviceName=name, **fields)


def test_fleet_sorts_worst_first_and_counts_each_group():
    items = _items(
        _release("KB5063878", 6584, 80),
        _release("KB5060999", 5472, 60, build=22631, version="23H2"),
        feature_item("Windows 11, version 23H2", stamp(NOW, 1)),
    )
    devices = [
        _fleet_device("A-current", "10.0.26100.7171"),
        _fleet_device("B-unknown", "10.0.26100"),
        _fleet_device("C-one", "10.0.26100.6899"),
        _fleet_device("D-two", "10.0.26100.6584"),
        _fleet_device("E-ended", "10.0.22631.5472"),
    ]
    catalog = windowsversions.read_catalog(items)
    result = windowsversions.fleet(devices, catalog, {}, LAG, NOW)
    rows = result["devices"]
    assert [r["name"] for r in rows] == ["E-ended", "D-two", "C-one", "B-unknown", "A-current"]
    assert [r["behind"] for r in rows] == [0, 2, 1, 0, 0]
    groups = {g["key"]: g for g in result["groups"]}
    assert [g["key"] for g in result["groups"]] == ["Windows 11 24H2", "Windows 11 23H2"]
    assert groups["Windows 11 24H2"] == {
        "key": "Windows 11 24H2",
        "product": "Windows 11",
        "version": "24H2",
        "is_server": False,
        "end_of_support": "",
        "devices": 4,
        "up_to_date": 1,
        "behind": 2,
        "unknown": 1,
        "out_of_support": 0,
    }
    assert groups["Windows 11 23H2"]["out_of_support"] == 1
    assert groups["Windows 11 23H2"]["end_of_support"] == stamp(NOW, 1)


def test_fleet_sorts_equal_rows_by_name():
    devices = [_fleet_device(name, "10.0.26100.7171") for name in ("b", "C", "a")]
    catalog = windowsversions.read_catalog(_items())
    rows = windowsversions.fleet(devices, catalog, {}, LAG, NOW)["devices"]
    assert [r["name"] for r in rows] == ["a", "b", "C"]


def test_fleet_orders_the_groups_pcs_first_and_servers_last():
    items = _items(
        _release("KB1", 7462, 5, build=26200, version="25H2"),
        _release("KB2", 5131, 20, build=19045, version="22H2", product="Windows 10"),
    )
    devices = [
        _fleet_device("server", "10.0.26100.7171", skuFamily="ServerStandard"),
        _fleet_device("none", ""),
        _fleet_device("ten", "10.0.19045.5131"),
        _fleet_device("eleven", "10.0.22000.1"),
        _fleet_device("24h2", "10.0.26100.7171"),
        _fleet_device("25h2", "10.0.26200.7462"),
        "junk",
    ]
    catalog = windowsversions.read_catalog(items)
    result = windowsversions.fleet(devices, catalog, {}, LAG, NOW)
    assert [g["key"] for g in result["groups"]] == [
        "Windows 11 25H2",
        "Windows 11 24H2",
        "Windows 11",
        "Windows 10 22H2",
        "not_reported",
        "Windows Server",
    ]
    assert len(result["devices"]) == 6
    server = next(g for g in result["groups"] if g["key"] == "Windows Server")
    assert (server["is_server"], server["devices"], server["version"]) == (True, 1, "")


def test_fleet_joins_each_report_to_its_device():
    devices = [_fleet_device("hot", "10.0.26100.7300"), _fleet_device("cold", "10.0.26100.7300")]
    catalog = windowsversions.read_catalog(_items())
    result = windowsversions.fleet(devices, catalog, {"dev-hot": _report()}, LAG, NOW)
    rows = {r["name"]: r for r in result["devices"]}
    assert rows["hot"]["state"] == "up_to_date"
    assert rows["cold"]["reason"] == "revision_not_in_catalog"
    assert rows["cold"]["report"] is None


def test_the_portal_link_needs_a_guid():
    assert _row("10.0.26100.7171", id="dev-1")["portal_url"] == ""
    assert _row("10.0.26100.7171", id=GUID)["portal_url"] == windowsversions.PORTAL_DEVICE + GUID
    assert _row("10.0.26100.7171", id=GUID + "\n")["portal_url"] == ""
