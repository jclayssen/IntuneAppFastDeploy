import pytest

from iafd import appmodel, sameapp
from iafd.graph import Graph

from .fake_intune import BASE, FakeIntune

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


@pytest.fixture
def intune():
    return FakeIntune()


@pytest.fixture
def graph(intune):
    client = Graph(lambda: "test-token", BASE, transport=intune.transport(), sleep=lambda _: None)
    yield client
    client.close()


def add_zip(intune, version, name=None):
    return intune.add_app(
        displayName=name or f"7-Zip {version} (x64 edition)",
        displayVersion=version,
        publisher="Igor Pavlov",
    )


def supersede(intune, newer, older):
    intune.relationships[newer["id"]] = [
        {
            "@odata.type": appmodel.SUPERSEDENCE,
            "targetId": older["id"],
            "supersedenceType": "update",
        }
    ]


def test_find_picks_the_newest_of_the_chain(intune, graph):
    old, new = add_zip(intune, "22.01"), add_zip(intune, "23.01")
    supersede(intune, new, old)
    found = sameapp.find(graph, analysis())
    assert [c["id"] for c in found["candidates"]] == [new["id"]]
    assert found["already"] == []
    assert found["chosen"] == new["id"]


def test_find_lists_an_equal_or_newer_app_as_already_there(intune, graph):
    equal, newer = add_zip(intune, "24.08"), add_zip(intune, "25.00", "7-Zip 25.00 (x64 edition)")
    found = sameapp.find(graph, analysis())
    assert found["candidates"] == []
    assert {a["id"] for a in found["already"]} == {equal["id"], newer["id"]}
    assert found["chosen"] is None


def test_find_does_not_preselect_among_several(intune, graph):
    add_zip(intune, "22.01")
    add_zip(intune, "23.01")
    found = sameapp.find(graph, analysis())
    assert len(found["candidates"]) == 2
    assert found["chosen"] is None


def test_find_does_not_preselect_an_uncomparable_version(intune, graph):
    app_ = add_zip(intune, "")
    found = sameapp.find(graph, analysis())
    assert [c["id"] for c in found["candidates"]] == [app_["id"]]
    assert found["chosen"] is None


def test_find_ignores_other_software(intune, graph):
    intune.add_app(displayName="Notepad++", displayVersion="8.0", publisher="Don Ho")
    assert sameapp.find(graph, analysis()) == {"candidates": [], "already": [], "chosen": None}


def test_find_reads_the_relationships_of_a_limited_number_of_matches(intune, graph):
    for i in range(sameapp.MAX_MATCHES + 3):
        add_zip(intune, f"1.{i}")
    found = sameapp.find(graph, analysis())
    assert len(found["candidates"]) == sameapp.MAX_MATCHES


def test_a_failing_list_gives_nothing(intune, graph, caplog):
    intune.refuse_app_list = True
    found = sameapp.find(graph, analysis())
    assert found == {"candidates": [], "already": [], "chosen": None}
    assert "iafd.sameapp" in caplog.text
