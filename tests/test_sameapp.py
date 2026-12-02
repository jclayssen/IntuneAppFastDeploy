import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from iafd import appmodel, sameapp
from iafd.graph import Graph, GraphError

from .demo import build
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


def test_a_version_too_long_to_be_one_is_not_compared():
    """Intune holds whatever was typed: a number of thousands of digits is no version."""
    huge = "1" * 5000
    assert sameapp.compare_versions(huge, "1.0") is None
    assert sameapp.compare_versions("1." + huge, "1.0") is None
    assert sameapp.compare_versions("1.2.3", "1.2") == 1


def test_an_installer_for_another_architecture_is_not_the_same_software():
    installer = {**analysis(), "architecture": "x64"}
    assert not sameapp.same_software({**app(), "applicableArchitectures": "x86"}, installer)
    assert sameapp.same_software({**app(), "applicableArchitectures": "x86,x64"}, installer)
    assert sameapp.same_software({**app(), "applicableArchitectures": ""}, installer)
    assert sameapp.same_software(app(), installer)


def test_the_architecture_also_guards_a_matching_upgrade_code():
    installer = {**analysis(upgrade_code=UPGRADE), "architecture": "x64"}
    other = {**app(upgrade_code=UPGRADE_APP), "applicableArchitectures": "arm64"}
    assert not sameapp.same_software(other, installer)


def test_an_installer_for_any_architecture_follows_the_name_rule():
    installer = {**analysis(), "architecture": "any"}
    assert sameapp.same_software({**app(), "applicableArchitectures": "x86"}, installer)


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


def test_find_does_not_preselect_when_a_newer_app_is_also_there(intune, graph):
    add_zip(intune, "25.00")
    older = add_zip(intune, "23.01")
    found = sameapp.find(graph, analysis())
    assert [c["id"] for c in found["candidates"]] == [older["id"]]
    assert len(found["already"]) == 1
    assert found["chosen"] is None


def test_find_keeps_the_newest_matches_when_capping(intune, graph):
    for i in range(sameapp.MAX_MATCHES + 2):
        add_zip(intune, f"1.{i}")
    head = add_zip(intune, "23.01")
    # The head supersedes every other app and is listed last by Graph.
    intune.relationships[head["id"]] = [
        {"@odata.type": appmodel.SUPERSEDENCE, "targetId": a["id"], "supersedenceType": "update"}
        for a in intune.apps.values()
        if a["id"] != head["id"]
    ]
    found = sameapp.find(graph, analysis())
    assert [c["id"] for c in found["candidates"]] == [head["id"]]


def test_find_drops_an_app_whose_id_cannot_go_in_a_url(intune, graph):
    good = add_zip(intune, "23.01")
    for bad in ("..", "a/b"):
        intune.apps[bad] = {**good, "id": bad, "displayVersion": "22.01"}
        intune.relationships[bad] = []
    found = sameapp.find(graph, analysis())
    assert [c["id"] for c in found["candidates"]] == [good["id"]]


def test_find_survives_an_app_whose_version_is_too_long(intune, graph):
    odd = add_zip(intune, "9" * 5000, "7-Zip (x64 edition)")
    found = sameapp.find(graph, analysis())
    assert [c["id"] for c in found["candidates"]] == [odd["id"]]
    assert found["chosen"] is None


def test_find_lists_but_does_not_preselect_the_same_upgrade_code_of_another_publisher(
    intune, graph
):
    """The upgrade code is chosen by whoever builds the MSI: it proves nothing alone."""
    other = intune.add_app(
        displayName="Something Else",
        displayVersion="1.0",
        publisher="Someone Else",
        msiInformation={"upgradeCode": UPGRADE_APP},
    )
    found = sameapp.find(graph, analysis(upgrade_code=UPGRADE))
    assert [c["id"] for c in found["candidates"]] == [other["id"]]
    assert found["chosen"] is None


def test_find_preselects_the_same_upgrade_code_of_the_same_publisher(intune, graph):
    same = intune.add_app(
        displayName="7-Zip 23.01 (x64 edition)",
        displayVersion="23.01",
        publisher="Igor Pavlov",
        msiInformation={"upgradeCode": UPGRADE_APP},
    )
    assert sameapp.find(graph, analysis(upgrade_code=UPGRADE))["chosen"] == same["id"]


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


@pytest.fixture
def client():
    with TestClient(build()) as test_client:
        test_client.headers["X-IAFD"] = "1"
        yield test_client


def wait(client, job_id, states):
    for _ in range(200):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["state"] in states:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job stuck in {job['state']}")


def upload(client, sample, **data):
    response = client.post(
        "/api/analyze/upload",
        files={"file": ("7z2408-x64.msi", sample("7z.msi").read_bytes())},
        data=data,
    )
    assert response.status_code == 200, response.text
    job = wait(client, response.json()["id"], {"ready", "error"})
    assert job["state"] == "ready", job
    return job


def app_id_named(client, name):
    return next(a["id"] for a in client.get("/api/apps").json()["apps"] if a["name"] == name)


def test_a_new_version_supersedes_the_app_already_in_intune(client, sample):
    chosen = app_id_named(client, "7-Zip 23.01 (x64 edition)")
    job = upload(client, sample)
    result = job["result"]
    assert result["match"]["chosen"] == chosen
    assert result["existing"]["version"] == "23.01.00.0"
    assert result["form"]["display_name"] == "7-Zip 24.08 (x64 edition)"

    form = {**result["form"], "mode": "supersede", "rollout": "none"}
    started = client.post(f"/api/jobs/{job['id']}/publish", json=form)
    assert started.status_code == 200, started.text
    done = wait(client, job["id"], {"done", "ready"})
    assert done["state"] == "done", done
    detail = client.get(f"/api/apps/{done['result']['outcome']['app_id']}").json()
    assert detail["older"][0]["id"] == chosen


def test_publishing_as_a_separate_app_leaves_the_current_one_alone(client, sample):
    chosen = app_id_named(client, "7-Zip 23.01 (x64 edition)")
    job = upload(client, sample)
    response = client.post(f"/api/jobs/{job['id']}/existing", json={"app_id": None})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["existing"] is None and result["older"] == []
    assert result["match"]["chosen"] is None
    assert result["match"]["candidates"]

    form = {**result["form"], "mode": "new", "rollout": "none"}
    assert client.post(f"/api/jobs/{job['id']}/publish", json=form).status_code == 200
    done = wait(client, job["id"], {"done", "ready"})
    assert done["state"] == "done", done
    detail = client.get(f"/api/apps/{done['result']['outcome']['app_id']}").json()
    assert detail["older"] == []
    assert client.get(f"/api/apps/{chosen}").json()["newer"] == []


def test_a_successful_switch_clears_an_earlier_publish_error(client, sample, monkeypatch):
    from iafd import publish

    def failing(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(publish, "publish_supersede", failing)
    chosen = app_id_named(client, "7-Zip 23.01 (x64 edition)")
    job = upload(client, sample)
    form = {**job["result"]["form"], "mode": "supersede", "rollout": "none"}
    assert client.post(f"/api/jobs/{job['id']}/publish", json=form).status_code == 200
    failed = wait(client, job["id"], {"ready", "error", "done"})
    assert failed["state"] == "ready" and failed["error"]

    response = client.post(f"/api/jobs/{job['id']}/existing", json={"app_id": None})
    assert response.status_code == 200, response.text
    assert response.json()["error"] is None
    assert chosen


def test_the_choice_can_go_back_to_a_found_app(client, sample):
    chosen = app_id_named(client, "7-Zip 23.01 (x64 edition)")
    job = upload(client, sample)
    client.post(f"/api/jobs/{job['id']}/existing", json={"app_id": None})
    response = client.post(f"/api/jobs/{job['id']}/existing", json={"app_id": chosen})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["match"]["chosen"] == chosen
    assert result["existing"]["id"] == chosen


def test_only_a_found_app_can_be_chosen(client, sample):
    notepad = app_id_named(client, "Notepad++")
    job = upload(client, sample)
    refused = client.post(f"/api/jobs/{job['id']}/existing", json={"app_id": notepad})
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "error.not_a_candidate"
    assert client.get(f"/api/jobs/{job['id']}").json()["state"] == "ready"

    started = upload(client, sample, app_id=notepad)
    refused = client.post(f"/api/jobs/{started['id']}/existing", json={"app_id": notepad})
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "error.not_a_candidate"


def test_the_choice_cannot_change_while_publishing(client, sample, monkeypatch):
    from iafd import publish

    release = threading.Event()
    reached = threading.Event()

    def blocked(*args, **kwargs):
        reached.set()
        release.wait(10)
        return {"app_id": "x"}

    monkeypatch.setattr(publish, "publish_supersede", blocked)
    job = upload(client, sample)
    form = {**job["result"]["form"], "mode": "supersede", "rollout": "none"}
    assert client.post(f"/api/jobs/{job['id']}/publish", json=form).status_code == 200
    try:
        assert reached.wait(10)
        refused = client.post(f"/api/jobs/{job['id']}/existing", json={"app_id": None})
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "error.job_not_ready"
    finally:
        release.set()
    wait(client, job["id"], {"done", "ready"})


def test_an_installer_older_than_intune_only_warns(client, sample):
    newer = app_id_named(client, "7-Zip 23.01 (x64 edition)")
    client.app.state.intune.apps[newer]["displayVersion"] = "25.00.00.0"
    result = upload(client, sample)["result"]
    assert result["match"]["chosen"] is None
    assert [a["id"] for a in result["match"]["already"]] == [newer]
    assert result["existing"] is None


def test_a_failing_lookup_does_not_block_a_new_app(client, sample):
    # A first upload proves an Intune role, kept for the session; only then the list fails
    # (failing first, it would refuse the upload: no proof, no work).
    upload(client, sample)
    client.app.state.intune.refuse_app_list = True
    result = upload(client, sample)["result"]
    assert result["match"]["candidates"] == []
    assert result["existing"] is None


@pytest.mark.parametrize(
    "failure", [GraphError(503, "unavailable", "boom"), httpx.ReadTimeout("slow")]
)
def test_a_failing_read_of_the_found_app_does_not_block_a_new_app(
    client, sample, monkeypatch, failure
):
    def refuse(self, app_id):
        raise failure

    monkeypatch.setattr(Graph, "get_app", refuse)
    result = upload(client, sample)["result"]
    assert result["match"]["chosen"] is None
    assert result["match"]["candidates"]
    assert result["existing"] is None
