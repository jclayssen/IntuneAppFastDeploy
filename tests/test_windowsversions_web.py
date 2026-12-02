"""Loading the Windows Update status reports and the device contacts, against the fake Intune."""

import csv
import io
import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from iafd import csvexport, scripttemplates, windowsversions, windowsversionsweb
from iafd.graph import Graph, GraphError

from .demo import build
from .fake_intune import BASE, FakeIntune
from .windowsbuild_data import seed, severity_info

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def report(build: str) -> str:
    return json.dumps({"DisplayVersion": "24H2", "Build": build, "LastUpdateKB": "KB5072033"})


def state(device: str, build: str, updated: str) -> dict:
    return {
        "device": device,
        "preRemediationDetectionScriptOutput": report(build),
        "lastStateUpdateDateTime": updated,
    }


@pytest.fixture
def intune():
    return FakeIntune()


@pytest.fixture
def graph(intune):
    graph = Graph(lambda: "test-token", BASE, transport=intune.transport(), sleep=lambda _: None)
    yield graph
    graph.close()


def marked(intune, name, states):
    return intune.add_health_script(name, scripttemplates.render("windows_update"), states=states)


def test_reports_come_from_marked_scripts_only(intune, graph):
    marked(intune, "wu", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    intune.add_health_script(
        "up",
        scripttemplates.render("uptime"),
        states=[state("dev-1", "26100.1", "2026-11-28T07:30:00Z")],
    )
    found = windowsversionsweb.status_reports(graph, NOW)
    assert list(found) == ["dev-1"]
    assert found["dev-1"]["reported_at"].startswith("2026-11-28")


def test_the_newest_report_wins_across_two_scripts(intune, graph):
    marked(intune, "old", [state("dev-1", "26100.7000", "2026-11-20T07:30:00Z")])
    marked(intune, "new", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    found = windowsversionsweb.status_reports(graph, NOW)
    assert found["dev-1"]["reported_at"].startswith("2026-11-28")


def test_a_script_listed_without_content_is_read_on_its_own(intune, graph):
    marked(intune, "wu", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    intune.list_without_content = True
    found = windowsversionsweb.status_reports(graph, NOW)
    assert list(found) == ["dev-1"]
    assert any(
        method == "GET" and path.startswith("/deviceManagement/deviceHealthScripts/")
        for method, path in intune.calls
    )


def test_the_inventory_asks_for_the_contact_fields(intune, graph):
    intune.add_device("PC-1", "ana.martin@contoso.com", [])
    seen = []
    original = graph.get_all

    def spy(path, params=None):
        seen.append((path, params))
        return original(path, params)

    graph.get_all = spy
    devices = graph.managed_devices()
    select = next(p["$select"] for path, p in seen if path.endswith("/managedDevices"))
    for field in ("userDisplayName", "emailAddress", "skuFamily"):
        assert field in select
    assert devices[0]["userDisplayName"] == "ana.martin"
    assert devices[0]["emailAddress"] == "ana.martin@contoso.com"
    assert devices[0]["skuFamily"] == "Enterprise"


def test_two_reports_with_the_same_time_keep_the_first_found(intune, graph):
    stamp = "2026-11-28T07:30:00Z"
    marked(intune, "first", [state("dev-1", "26100.1111", stamp)])
    marked(intune, "second", [state("dev-1", "26100.2222", stamp)])
    found = windowsversionsweb.status_reports(graph, NOW)
    assert found["dev-1"]["build"] == "26100.1111"


def test_a_failing_script_list_propagates(intune, graph):
    def broken():
        raise GraphError(500, "boom", "")

    graph.health_scripts = broken
    with pytest.raises(GraphError):
        windowsversionsweb.status_reports(graph, NOW)


def test_failing_states_of_one_script_propagate(intune, graph):
    marked(intune, "ok", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    bad = marked(intune, "bad", [])
    original = graph.health_script_states

    def states(script_id):
        if script_id == bad["id"]:
            raise GraphError(500, "boom", "")
        return original(script_id)

    graph.health_script_states = states
    with pytest.raises(GraphError):
        windowsversionsweb.status_reports(graph, NOW)


def test_a_malformed_state_leaves_out_its_device_only(intune, graph, caplog):
    """One device whose state Graph returns in an odd shape must not empty the whole page."""
    marked(intune, "wu", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    original = graph.health_script_states

    def states(script_id):
        listed = original(script_id)
        good = listed[0]
        odd = [
            "not an object",
            {**good, "managedDevice": "PC-2"},
            {**good, "managedDevice": None, "id": 5},
            {**good, "preRemediationDetectionScriptOutput": {"Build": "26100.1"}},
            {**good, "managedDevice": {"id": ["dev-3"]}},
            {**good, "managedDevice": None, "id": ""},
        ]
        return [*odd, *listed]

    graph.health_script_states = states

    with caplog.at_level("WARNING", logger="iafd.windowsversions"):
        found = windowsversionsweb.status_reports(graph, NOW)

    assert list(found) == ["dev-1"]
    assert "left out" in caplog.text


def test_a_script_with_an_invalid_id_is_skipped_without_a_request(intune, graph):
    marked(intune, "wu", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    odd = {"id": "../x", "detectionScriptContent": None}
    original = graph.health_scripts
    graph.health_scripts = lambda: [odd, *original()]
    intune.calls.clear()
    found = windowsversionsweb.status_reports(graph, NOW)
    assert list(found) == ["dev-1"]
    assert not any("x" == path.rsplit("/", 1)[-1] for _, path in intune.calls)


def test_a_script_listed_with_null_content_is_read_on_its_own(intune, graph):
    marked(intune, "wu", [state("dev-1", "26100.7300", "2026-11-28T07:30:00Z")])
    intune.list_null_content = True
    assert list(windowsversionsweb.status_reports(graph, NOW)) == ["dev-1"]


# ------------------------------------------------------------------------------ routes

APPS = "DeviceManagementApps.ReadWrite.All"
INVENTORY = "DeviceManagementManagedDevices.Read.All"
CONFIGURATION = "DeviceManagementConfiguration.Read.All"
PAGE = "/api/windows-versions"
EXPORT = "/api/windows-versions/export"
COLUMNS = 29


def make_client(**kwargs):
    test_client = TestClient(build(**kwargs))
    test_client.headers["X-IAFD"] = "1"
    seed(test_client.app.state.intune, datetime.now(UTC))
    return test_client


@pytest.fixture
def client():
    with make_client() as test_client:
        yield test_client


def export(client, ids, language=None, sep=None):
    body = {"device_ids": ids}
    if language:
        body["language"] = language
    if sep:
        body["sep"] = sep
    return client.post(EXPORT, json=body)


def rows_of(answer, delimiter=",") -> list[list[str]]:
    assert answer.status_code == 200, answer.text
    text = answer.content.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))


def texts_of(language: str) -> dict:
    return json.loads((windowsversionsweb.LOCALES / f"{language}.json").read_text("utf-8"))


def exported(client, language, sep) -> tuple[dict, dict]:
    """The page's devices by name, and the export of all of them: by name, {header: cell}."""
    devices = {d["name"]: d for d in client.get(PAGE).json()["devices"]}
    rows = rows_of(export(client, [d["id"] for d in devices.values()], language, sep), sep)
    return devices, {row[0]: dict(zip(rows[0], row, strict=True)) for row in rows[1:]}


@pytest.mark.parametrize("method, path", [("GET", PAGE), ("POST", EXPORT)])
def test_the_section_is_locked_without_the_permission(method, path):
    with make_client(permissions=[APPS, INVENTORY]) as locked:
        answer = locked.request(method, path, json={"device_ids": []})
        assert answer.status_code == 403
        assert answer.json()["error"]["code"] == "error.permission_missing"
        assert CONFIGURATION in answer.json()["error"]["detail"]
        assert locked.app.state.intune.catalog_queries == []


def test_read_permission_alone_opens_it():
    with make_client(permissions=[APPS, INVENTORY, CONFIGURATION]) as opened:
        assert opened.get(PAGE).status_code == 200


def test_the_page_lists_every_device_with_its_state(client):
    body = client.get(PAGE).json()
    ids = [d["id"] for d in body["devices"]]
    assert sorted(ids) == sorted(client.app.state.intune.devices)
    assert body["catalog_available"] is True and body["lag_days"] >= 0
    behind = [d for d in body["devices"] if d["os_version"] == "10.0.26100.6899"]
    assert len(behind) == 1 and behind[0]["state"] == "behind"
    assert body["groups"] and body["fetched_at"]
    assert body["scripts"]["allowed"] is True and body["scripts"]["error"] is False


def test_without_the_scripts_permission_the_page_still_answers():
    with make_client(permissions=[APPS, INVENTORY, CONFIGURATION]) as opened:
        body = opened.get(PAGE).json()
        assert body["scripts"] == {"allowed": False, "found": 0, "error": False}
        assert not any("deviceHealthScripts" in path for _, path in opened.app.state.intune.calls)


def test_the_reports_reach_the_rows(client):
    intune = client.app.state.intune
    device_id = next(iter(intune.devices))
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    marked(intune, "wu", [state(device_id, "26100.7300", now)])
    body = client.get(PAGE).json()
    assert body["scripts"]["found"] >= 1
    row = next(d for d in body["devices"] if d["id"] == device_id)
    assert row["report"]["build"] == "26100.7300"


def test_a_scripts_read_that_fails_is_reported(client, monkeypatch):
    def refuse(self):
        raise GraphError(403, "no", "")

    monkeypatch.setattr(Graph, "health_scripts", refuse)
    body = client.get(PAGE).json()
    assert body["scripts"] == {"allowed": True, "found": 0, "error": True}


def test_a_catalog_that_cannot_be_read_leaves_every_device_unknown(client, monkeypatch):
    def refuse(self):
        raise GraphError(403, "no", "")

    monkeypatch.setattr(Graph, "windows_update_catalog", refuse)
    answer = client.get(PAGE)
    assert answer.status_code == 200
    body = answer.json()
    assert body["catalog_available"] is False
    assert body["devices"] and not any(d["state"] == "up_to_date" for d in body["devices"])


def test_both_sub_tabs_share_the_cached_catalog(client):
    assert client.get("/api/windows-build").status_code == 200
    assert client.get(PAGE).status_code == 200
    assert len(client.app.state.intune.catalog_queries) == 1


def test_the_export_neutralises_formulas_quotes_and_line_breaks(client):
    intune = client.app.state.intune
    first, second = (intune.devices[key] for key in list(intune.devices)[:2])
    first["deviceName"] = '=HYPERLINK("x")'
    first["userDisplayName"] = "-a,b"
    second["deviceName"] = "PC-1\n=cmd"
    answer = export(client, [first["id"], second["id"]])
    assert answer.content.startswith(b"\xef\xbb\xbf")
    assert "windows-versions.csv" in answer.headers["content-disposition"]
    assert answer.headers["content-type"].startswith("text/csv")
    rows = rows_of(answer)
    assert len(rows) == 3 and {len(row) for row in rows} == {COLUMNS}
    assert rows[1][0] == '\'=HYPERLINK("x")' and rows[1][1] == "'-a,b"
    # The line break stays inside its quoted cell: "=cmd" never starts a cell of its own.
    assert rows[2][0] == "PC-1\n=cmd"
    assert '"PC-1\n=cmd"' in answer.content.decode("utf-8-sig")
    for row in rows:
        assert not any(cell.startswith(("=", "+", "-", "@", "\t", "\r")) for cell in row)


def test_a_french_export_is_split_with_semicolons_and_an_english_one_with_commas(client):
    ids = list(client.app.state.intune.devices)[:2]
    french = rows_of(export(client, ids, "fr", ";"), ";")
    assert len(french) == 3 and {len(row) for row in french} == {COLUMNS}
    assert french[0][0] == texts_of("fr")["winver.csv_device"]
    english = rows_of(export(client, ids, "en", ","))
    assert len(english) == 3 and {len(row) for row in english} == {COLUMNS}
    assert english[0][0] == texts_of("en")["winver.csv_device"]
    # Anything but ";" is a comma, as in the export of the Scripts tab.
    assert rows_of(export(client, ids, "en", "|")) == english


def test_the_export_writes_the_values_as_the_page_shows_them(client):
    intune = client.app.state.intune
    intune.devices[next(iter(intune.devices))]["skuFamily"] = "ServerDatacenter"
    intune.windows_update_catalog[0]["cveSeverityInformation"] = severity_info((), "Critical")
    devices, cells = exported(client, "fr", ";")
    text = texts_of("fr").__getitem__

    def column(name: str, key: str) -> str:
        return cells[name][text(f"winver.csv_{key}")]

    def yes_no(value: object) -> str:
        return "" if value is None else text("winver.yes" if value else "winver.no")

    for name, device in devices.items():
        group, reason, severity = device["group"], device["reason"], device["severity"]
        report = device["report"] or {}
        not_reported = text("winver.group_not_reported")
        assert column(name, "version") == (not_reported if group == "not_reported" else group)
        assert column(name, "state") == text(f"winver.state_{device['state']}")
        assert column(name, "reason") == (text(f"winver.reason_{reason}") if reason else "")
        assert column(name, "severity") == (text(f"winver.severity_{severity}") if severity else "")
        assert column(name, "os_version") == device["os_version"]
        assert column(name, "not_syncing") == yes_no(device["not_syncing"])
        assert column(name, "hotpatch") == yes_no(device["hotpatch"])
        assert column(name, "vbs") == yes_no(report.get("vbs"))
        assert column(name, "service_start") == (report.get("service_start") or "")
        assert column(name, "last_update_month") == (report.get("last_update_month") or "")
        days = report.get("days_since")
        assert column(name, "days_since_update") == ("" if days is None else str(days))
    shown = {cell for row in cells.values() for cell in row.values()}
    expected = {"Windows Server", "Windows 11 24H2", "Version non remontée", "En retard"}
    assert expected | {"Indéterminé", "Critique", "Oui", "Non", "Disabled", "2026-11"} <= shown
    assert {"behind", "unknown", "critical", "not_reported"}.isdisjoint(shown)


def test_the_export_keeps_the_order_and_skips_unknown_ids(client):
    devices = client.app.state.intune.devices
    ids = list(devices)[:3]
    rows = rows_of(export(client, [ids[2], "nobody", ids[0]]))
    assert [r[0] for r in rows[1:]] == [
        devices[ids[2]]["deviceName"],
        devices[ids[0]]["deviceName"],
    ]


def test_the_export_headers_follow_the_language_asked(client):
    english = rows_of(export(client, [], "en"))[0]
    french = rows_of(export(client, [], "fr"))[0]
    assert english != french and len(english) == len(french) == COLUMNS
    # Not a language of the tool: the default one (fr in the demo).
    assert rows_of(export(client, [], "../x"))[0] == french


@pytest.mark.parametrize("ids", ["x", [1], ["a"] * (csvexport.MAX_ROWS + 1), None])
def test_a_bad_export_body_is_refused(client, ids):
    answer = client.post(EXPORT, json={"device_ids": ids})
    assert answer.status_code == 400
    assert answer.json()["error"]["code"] == "error.windows_versions_bad_export"


def test_the_export_takes_as_many_devices_as_the_scripts_export(client):
    ids = list(client.app.state.intune.devices)
    rows = rows_of(export(client, ids + ["nobody"] * (csvexport.MAX_ROWS - len(ids))))
    assert len(rows) == len(ids) + 1


def test_the_export_has_a_text_for_every_code_of_the_classification():
    assert set(windowsversionsweb.STATE_TEXTS) == set(windowsversions.STATES)
    assert set(windowsversionsweb.REASON_TEXTS) == set(windowsversions.REASONS)
    assert set(windowsversionsweb.SEVERITY_TEXTS) == set(windowsversions.SEVERITIES)


def test_csv_cell_only_prefixes_what_a_spreadsheet_would_run():
    cell = csvexport.cell
    risky = ["=1", "+1", "-1", "@a", "\tx", "\rx"]
    assert [cell(v) for v in risky] == [f"'{v}" for v in risky]
    assert cell("plain") == "plain" and cell(None) == "" and cell(12) == "12"
    assert cell("a\n=b") == "a\n=b"


@pytest.mark.parametrize(
    "value", ["\n=1", " =1", "  -1", " \t+1", "\r\n@a", "\N{IDEOGRAPHIC SPACE}=1"]
)
def test_csv_cell_sees_a_formula_behind_leading_blanks_and_line_breaks(value):
    """A spreadsheet may drop the blanks and line breaks before a cell and run what follows."""
    assert csvexport.cell(value) == f"'{value}"


@pytest.mark.parametrize("value", [" plain", " 12", "a =1", "a\n=1"])
def test_csv_cell_leaves_text_with_leading_blanks_alone(value):
    assert csvexport.cell(value) == value
