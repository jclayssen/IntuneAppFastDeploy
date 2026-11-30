"""Tests for winget's version ordering (shared fixture with the PowerShell tests)."""

import json
from pathlib import Path

import pytest

from iafd import winget

CASES = json.loads((Path(__file__).parent / "fixtures" / "winget_versions.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(("a", "b", "expected"), CASES)
def test_versions_follow_winget_ordering(a: str, b: str, expected: int) -> None:
    assert winget.compare_versions(a, b) == expected
    assert winget.compare_versions(b, a) == -expected


def test_the_highest_version_is_kept() -> None:
    assert winget.max_version(["1.9", "1.10", "1.10-beta"]) == "1.10"
    assert winget.max_version([]) == ""
