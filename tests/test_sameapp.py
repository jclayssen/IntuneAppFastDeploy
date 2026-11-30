import pytest

from iafd import sameapp

UPGRADE = "{23170F69-40C1-2702-0000-000004000000}"
UPGRADE_APP = "23170f69-40c1-2702-0000-000004000000"


def analysis(name="7-Zip 24.08 (x64 edition)", publisher="Igor Pavlov", upgrade_code=""):
    return {
        "kind": "msi" if upgrade_code else "exe",
        "file_name": "7z.msi",
        "product_name": name,
        "publisher": publisher,
        "version": "24.08",
        "msi": {"upgrade_code": upgrade_code} if upgrade_code else {},
    }


def app(name="7-Zip 23.01 (x64 edition)", publisher="Igor Pavlov", upgrade_code=None):
    return {
        "displayName": name,
        "publisher": publisher,
        "msiInformation": {"upgradeCode": upgrade_code} if upgrade_code else None,
    }


@pytest.mark.parametrize(
    "name, key",
    [
        ("7-Zip 24.08 (x64 edition)", "7-zip (x64 edition)"),
        ("7-Zip", "7-zip"),
        ("VLC media player 3.0.20", "vlc media player"),
        ("App v2.1", "app"),
        ("Notepad++", "notepad++"),
    ],
)
def test_software_key_drops_dotted_versions_only(name, key):
    assert sameapp.software_key(name) == key


@pytest.mark.parametrize(
    "a, b, result",
    [
        ("24.08.00.0", "23.01.00.0", 1),
        ("24.08", "24.08.00.0", 0),
        ("26.06", "26.10", -1),
        ("1.10", "1.9", 1),
        ("", "1.0", None),
        ("8.7.0-beta", "8.7.0", None),
    ],
)
def test_compare_versions(a, b, result):
    assert sameapp.compare_versions(a, b) == result


def test_same_upgrade_code_matches_whatever_the_name():
    assert sameapp.same_software(
        app(name="Other", upgrade_code=UPGRADE_APP), analysis(upgrade_code=UPGRADE)
    )


def test_different_upgrade_codes_never_match():
    other = "{AAAAAAAA-40C1-2702-0000-000004000000}"
    assert not sameapp.same_software(app(upgrade_code=UPGRADE_APP), analysis(upgrade_code=other))


def test_same_name_and_publisher_match():
    assert sameapp.same_software(app(), analysis())


def test_same_name_other_publisher_does_not_match():
    assert not sameapp.same_software(app(publisher="Someone Else"), analysis())


def test_a_missing_publisher_is_not_a_difference():
    assert sameapp.same_software(app(publisher=None), analysis())
    assert sameapp.same_software(app(), analysis(publisher=""))


def test_exe_and_msi_names_of_7zip_do_not_match():
    assert not sameapp.same_software(app(), analysis(name="7-Zip"))


def test_an_empty_name_matches_nothing():
    assert not sameapp.same_software(app(name=""), analysis(name=""))
