"""Tests for winget's version ordering (shared fixture with the PowerShell tests)."""

import base64
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from iafd import healthscripts, winget

CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "winget_versions.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize(("a", "b", "expected"), CASES)
def test_versions_follow_winget_ordering(a: str, b: str, expected: int) -> None:
    assert winget.compare_versions(a, b) == expected
    assert winget.compare_versions(b, a) == -expected


def test_the_highest_version_is_kept() -> None:
    assert winget.max_version(["1.9", "1.10", "1.10-beta"]) == "1.10"
    assert winget.max_version([]) == ""


@pytest.mark.parametrize(
    "value", ["Notepad++.Notepad++", "Mozilla.Firefox.fr", "Microsoft.VisualStudioCode"]
)
def test_real_ids_are_accepted(value: str) -> None:
    assert winget.package_id(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "9NBLGGH4NNS1",
        "a..b",
        "Bad Id.X",
        'A."B',
        "\u00dcn\u00ef.Code",
        "A." + "b" * 200,
        "A.B\n",
        "A\\B.C",
        "A.B\\C",
        "A.B\x7f",
        # winget would read these as options: refused although the schema allows them
        "-x.y",
        "--override.Git",
        "",
        None,
        3,
    ],
)
def test_other_ids_are_refused(value: object) -> None:
    with pytest.raises(ValueError, match="error.updates_bad_id"):
        winget.package_id(value)


def test_a_long_id_is_accepted_up_to_128_characters() -> None:
    value = ".".join(["a" * 15] * 8)  # 8 parts, 127 characters
    assert winget.package_id(value) == value
    with pytest.raises(ValueError, match="error.updates_bad_id"):
        winget.package_id(value + "bbbbbb")  # 133 characters


def test_a_report_lists_its_updates() -> None:
    report = winget.parse_report(
        '{"v":1,"w":"1.9.25200","u":[["Notepad++.Notepad++","8.6.9","8.7.1",'
        '"Notepad++ (64-bit x64)"],["Zoom.Zoom","6.2.0","6.2.11"]],"n":2,"x":0,"t":0}'
    )
    assert report.kind == "ok" and report.winget == "1.9.25200" and report.found == 2
    assert report.updates[0] == winget.Update(
        "Notepad++.Notepad++", "8.6.9", "8.7.1", "Notepad++ (64-bit x64)"
    )
    assert report.updates[1].name == ""


def test_an_error_report_keeps_its_code() -> None:
    report = winget.parse_report('{"v":1,"e":"no_winget","d":"0x8A15000F"}')
    assert (report.kind, report.error, report.detail) == ("error", "no_winget", "0x8A15000F")


def test_a_user_scope_collector_run_as_system_is_its_own_error() -> None:
    report = winget.parse_report('{"v":1,"e":"run_as_system","d":""}')
    assert (report.kind, report.error, report.detail) == ("error", "run_as_system", "")


def test_an_error_detail_that_is_not_a_hex_code_is_dropped() -> None:
    for detail in ["0x8A15000F\n", "<b>", "0x123456789", "8A15000F", 5]:
        report = winget.parse_report(json.dumps({"v": 1, "e": "winget_failed", "d": detail}))
        assert (report.kind, report.detail) == ("error", "")


def test_a_cut_output_is_unreadable() -> None:
    assert winget.parse_report('{"v":1,"u":[["Zoom.Zoom","6.2.0"').kind == "unreadable"
    assert winget.parse_report('{"v":2,"u":[]}').kind == "unreadable"
    assert winget.parse_report('{"v":1,"e":"rm -rf"}').kind == "unreadable"
    assert winget.parse_report("   ").kind == "empty"


@pytest.mark.parametrize(
    "output",
    [
        "[]",
        '"text"',
        "null",
        '{"u":[]}',
        '{"v":"1","u":[]}',
        '{"v":true,"u":[]}',
        '{"v":1.0,"u":[]}',
        '{"v":0,"u":[]}',
        '{"v":1}',
        '{"v":1,"u":"x"}',
        '{"v":1,"u":{"a":1}}',
        '{"v":1,"e":3}',
        "[" * 100000,
        '{"v":1,"u":[]} trailing',
    ],
)
def test_odd_outputs_are_unreadable(output: str) -> None:
    assert winget.parse_report(output).kind == "unreadable"


def test_an_empty_list_is_an_ok_report() -> None:
    report = winget.parse_report('{"v":1,"u":[],"n":0}')
    assert (report.kind, report.updates) == ("ok", ())


def test_hostile_entries_are_skipped_and_counted() -> None:
    report = winget.parse_report(
        '{"v":1,"u":[["a..b","1","2"],["Ok.App","1","2"],["Ok.App2","1","<script>"],["Ok.App3","1"]],"x":1}'
    )
    assert [u.package_id for u in report.updates] == ["Ok.App"]
    assert report.skipped == 4


@pytest.mark.parametrize(
    "entry",
    [
        ["Ok.App", "", "2"],
        ["Ok.App", "1", "beta"],
        ["Ok.App", "1", "2" * 65],
        ["Ok.App", "1", "2\u00e9"],
        ["Ok.App", "1", "2\n"],
        ["Ok.App", 1, "2"],
        ["Ok.App", "1", "2", 5],
        ["Ok.App", "1", "2", "n", "extra"],
        ["Ok.App"],
        "Ok.App",
        {"id": "Ok.App"},
        None,
    ],
)
def test_each_kind_of_bad_entry_is_skipped(entry: object) -> None:
    report = winget.parse_report(json.dumps({"v": 1, "u": [entry]}))
    assert (report.kind, report.updates, report.skipped) == ("ok", (), 1)


@pytest.mark.parametrize("version", ["v2.0.3", "5.17.11 (34827)", "1.0-beta", "2" * 64])
def test_a_version_needs_a_digit_anywhere(version: str) -> None:
    # Real installed versions start with a letter ("v2.0.3") or hold a space (Zoom).
    report = winget.parse_report(
        json.dumps({"v": 1, "w": version, "u": [["Ok.App", version, "2"]]})
    )
    assert (report.skipped, report.winget) == (0, version)
    assert report.updates == (winget.Update("Ok.App", version, "2", ""),)


def test_a_name_loses_control_characters_and_is_cut() -> None:
    name = "A\x00B\x1b[31m\u202eC\r\nD" + "z" * 300
    report = winget.parse_report(json.dumps({"v": 1, "u": [["Ok.App", "1", "2", name]]}))
    shown = report.updates[0].name
    assert len(shown) == 200 and shown.startswith("AB[31mCD")
    assert all(ch.isprintable() for ch in shown)


def test_only_200_entries_are_read() -> None:
    entries = [[f"Ok.App{i}", "1", "2"] for i in range(250)]
    report = winget.parse_report(json.dumps({"v": 1, "u": entries, "n": 250, "t": 50}))
    assert len(report.updates) == 200 and report.found == 250 and report.dropped == 50


def test_user_and_counts_are_bounded() -> None:
    report = winget.parse_report(
        json.dumps({"v": 1, "u": [], "us": "u" * 100 + "\n", "n": -1, "x": True, "t": "3"})
    )
    assert len(report.user) == 64 and set(report.user) == {"u"}
    assert (report.found, report.skipped, report.dropped) == (0, 0, 0)


def test_the_winget_version_of_a_report_must_look_like_a_version() -> None:
    report = winget.parse_report('{"v":1,"w":"<img src=x>","u":[]}')
    assert report.winget == ""
    assert winget.parse_report('{"v":1,"w":"beta","u":[]}').winget == ""


# --- Collectors and their aggregation ---------------------------------------

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def collector_script(scope: str, run_as: str, v: int = 1, name: str = "Anything") -> dict:
    settings = json.dumps({"collector": "winget_updates", "v": v, "scope": scope})
    encoded = base64.b64encode(settings.encode()).decode()
    text = f"# header\n$ConfigBase64 = '{encoded}'\nWrite-Output 'x'\n"
    content = base64.b64encode(text.encode()).decode()
    return {
        "id": f"s-{scope}-{name}",
        "displayName": name,
        "runAsAccount": run_as,
        "detectionScriptContent": content,
    }


def state(device: str, output: str, updated: str = "2026-11-30T08:00:00Z", **extra: str) -> dict:
    return {
        "id": f"s:{device}",
        "managedDevice": {"id": device, "deviceName": device.upper(), "userPrincipalName": "a@x"},
        "detectionState": extra.get("detection", "success"),
        "lastStateUpdateDateTime": updated,
        "preRemediationDetectionScriptOutput": output,
    }


def report(*updates: list[str], **extra: object) -> str:
    return json.dumps({"v": 1, "u": list(updates), **extra})


def found(script: dict, *states: dict, assigned: bool = True) -> tuple[dict, list[dict]]:
    info = winget.collector(script)
    assert info is not None
    return {**info, "assigned": assigned}, [healthscripts.device_row(s) for s in states]


def test_a_collector_is_found_by_its_settings_not_its_name() -> None:
    info = winget.collector(collector_script("machine", "system", name="Renamed"))
    assert info is not None
    assert (info["scope"], info["misconfigured"], info["outdated"]) == ("machine", False, False)
    other = base64.b64encode(b"$ConfigBase64 = '" + base64.b64encode(b'{"names": []}') + b"'")
    assert winget.collector({"id": "x", "detectionScriptContent": other.decode()}) is None
    assert winget.collector({"id": "x"}) is None


def test_a_collector_with_the_wrong_account_is_ignored() -> None:
    script = collector_script("machine", "user")
    info = winget.collector(script)
    assert info is not None
    assert info["misconfigured"] is True
    row = state("d1", report(["A.B", "1.0", "2.0", "AB"]))
    result = winget.aggregate([found(script, row)], NOW)
    assert result["packages"] == []
    assert len(result["health"]["user"]["collectors"]) == 1


def test_an_old_collector_is_outdated() -> None:
    info = winget.collector(collector_script("user", "user", v=0))
    assert info is not None
    assert info["outdated"] is True


def test_updates_are_grouped_per_package_and_scope() -> None:
    machine = collector_script("machine", "system")
    user = collector_script("user", "user")
    np = "Notepad++.Notepad++"
    states = [
        state("d1", report([np, "8.6.9", "8.7.1", "Notepad++"])),
        state("d2", report([np, "8.5", "8.7.0", "Notepad++"])),
    ]
    zoom = state("d3", report(["Zoom.Zoom", "6.0", "6.1"], us="jdoe"))
    result = winget.aggregate([found(machine, *states), found(user, zoom)], NOW)
    assert [p["key"] for p in result["packages"]] == [
        "machine|notepad++.notepad++",
        "user|zoom.zoom",
    ]
    first = result["packages"][0]
    assert first["available"] == "8.7.1"
    assert first["installed"] == {"8.6.9": 1, "8.5": 1}
    assert (first["devices"], first["name"]) == (2, "Notepad++")
    assert result["packages"][1]["name"] == "Zoom.Zoom"
    json.dumps(result)


def test_the_newest_state_per_device_wins() -> None:
    first = collector_script("machine", "system", name="One")
    second = collector_script("machine", "system", name="Two")
    old = state("d1", report(["A.B", "1.0", "2.0"]), updated="2026-11-29T08:00:00.0000000Z")
    new = state("d1", report(), updated="2026-11-30T08:00:00Z")
    result = winget.aggregate([found(first, old), found(second, new)], NOW)
    assert result["packages"] == []
    assert result["health"]["machine"]["reporting"] == 1
    assert result["health"]["machine"]["with_updates"] == 0


def test_health_counts_errors_pending_stale_and_truncated() -> None:
    script = collector_script("machine", "system")
    pending = state("d2", "", detection="pending")
    failed = state("d3", "", detection="scriptError")
    old = state("d4", report(["A.B", "1", "2"]), updated="2026-11-25T08:00:00Z")
    cut = state("d5", report(["C.D", "1", "2"], t=3))
    rows = [state("d1", json.dumps({"v": 1, "e": "no_winget"})), pending, failed, old, cut]
    result = winget.aggregate([found(script, *rows)], NOW)
    health = result["health"]["machine"]
    assert health["errors"] == {"no_winget": 1, "script_error": 1}
    assert (health["pending"], health["stale"], health["truncated"]) == (1, 1, 1)
    assert (health["reporting"], health["with_updates"]) == (2, 2)
    assert health["collectors"][0]["last_run"] == "2026-11-30T08:00:00Z"
    assert result["health"]["user"]["collectors"] == []
    stale = {r["device_id"]: r["stale"] for r in result["devices"]["machine|a.b"]}
    assert stale == {"d4": True}


def test_the_user_scope_shows_who_reported() -> None:
    script = collector_script("user", "user")
    row = state("d1", report(["Zoom.Zoom", "6.0", "6.1"], us="jdoe"))
    result = winget.aggregate([found(script, row)], NOW)
    assert result["devices"]["user|zoom.zoom"][0]["user"] == "jdoe"


def test_a_device_is_counted_once_per_package() -> None:
    script = collector_script("machine", "system")
    row = state(
        "d1",
        report(["Zoom.Zoom", "6.0", "6.1", "Zoom"], ["zoom.zoom", "5.0", "6.2", "Zoom"]),
    )
    result = winget.aggregate([found(script, row)], NOW)
    assert result["packages"][0]["devices"] == 1
    assert result["packages"][0]["installed"] == {"6.0": 1}
    assert len(result["devices"]["machine|zoom.zoom"]) == 1


@pytest.mark.parametrize(
    ("newer", "counter"),
    [
        (json.dumps({"v": 1, "e": "timeout"}), "errors"),
        ("", "pending"),
    ],
)
def test_a_newer_error_or_pending_row_hides_an_older_report(newer: str, counter: str) -> None:
    first = collector_script("machine", "system", name="One")
    second = collector_script("machine", "system", name="Two")
    old = state("d1", report(["A.B", "1.0", "2.0"]), updated="2026-11-29T08:00:00Z")
    detection = "pending" if counter == "pending" else "success"
    new = state("d1", newer, updated="2026-11-30T08:00:00Z", detection=detection)
    result = winget.aggregate([found(first, old), found(second, new)], NOW)
    assert result["packages"] == []
    health = result["health"]["machine"]
    assert health["errors"] == ({"timeout": 1} if counter == "errors" else {})
    assert health["pending"] == (1 if counter == "pending" else 0)


def test_counts_are_capped() -> None:
    cap = winget.MAX_COUNT
    report = winget.parse_report(json.dumps({"v": 1, "u": [], "n": 10**30, "x": cap, "t": cap + 1}))
    assert (report.found, report.skipped, report.dropped) == (cap, cap, cap)
    error = winget.parse_report(json.dumps({"v": 1, "e": "timeout", "x": 10**30}))
    assert error.skipped == cap


def test_health_keeps_the_most_common_detail_of_each_error() -> None:
    script = collector_script("machine", "system")

    def failed(device: str, detail: str) -> dict:
        return state(device, json.dumps({"v": 1, "e": "winget_failed", "d": detail}))

    rows = [
        failed("d1", "0x8A15000F"),
        failed("d2", "0x8a15000f"),
        failed("d3", "0x00000001"),
        failed("d4", ""),
        state("d5", json.dumps({"v": 1, "e": "no_winget", "d": ""})),
    ]
    health = winget.aggregate([found(script, *rows)], NOW)["health"]["machine"]
    assert health["errors"] == {"winget_failed": 4, "no_winget": 1}
    assert health["error_details"] == {"winget_failed": "0x8A15000F"}
    assert winget.aggregate([], NOW)["health"]["machine"]["error_details"] == {}


@pytest.mark.parametrize("detection", ["unknown", "notApplicable", "success"])
def test_a_state_without_output_is_counted_apart(detection: str) -> None:
    script = collector_script("machine", "system")
    rows = [state("d1", "", detection=detection), state("d2", "", detection="pending")]
    health = winget.aggregate([found(script, *rows)], NOW)["health"]["machine"]
    assert (health["no_output"], health["pending"], health["reporting"]) == (1, 1, 0)
    assert health["errors"] == {} and health["unreadable"] == 0
