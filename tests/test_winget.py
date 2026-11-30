"""Tests for winget's version ordering (shared fixture with the PowerShell tests)."""

import json
from pathlib import Path

import pytest

from iafd import winget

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
        ["Ok.App", "1", "v2"],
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
