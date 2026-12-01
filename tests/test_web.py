"""The HTTP layer, with sign-in bypassed and Intune replaced by the fake."""

import re
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from iafd.config import Settings
from iafd.web import create_app

from .demo import build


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


def test_unauthenticated_requests_are_refused(tmp_path):
    settings = Settings(tenant_id="t", client_id="c", config_dir=tmp_path, work_dir=tmp_path / "w")
    with TestClient(create_app(settings)) as anonymous:
        assert anonymous.get("/api/config").json()["configured"] is True
        for path in ("/api/me", "/api/apps", "/api/jobs/x", "/api/groups"):
            response = anonymous.get(path)
            assert response.status_code == 401, path
            assert response.json()["error"]["code"] == "error.sign_in_required"
        assert (
            anonymous.post("/api/analyze", json={"url": "https://x.test/a.exe"}).status_code == 401
        )
        assert anonymous.get("/").status_code == 200
        policy = anonymous.get("/").headers["content-security-policy"]
        for part in ("frame-ancestors 'none'", "base-uri 'none'", "object-src 'none'"):
            assert part in policy


def test_writes_need_the_anti_csrf_header(client):
    del client.headers["X-IAFD"]
    response = client.put("/api/apps/app-2/rollout", json={})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "error.csrf"


def test_app_list_and_detail(client):
    apps = client.get("/api/apps").json()["apps"]
    assert [app["name"] for app in apps][0].startswith("7-Zip 22.01")
    detail = client.get("/api/apps/app-2").json()
    assert detail["stage"] == "assigned"
    assert detail["older"][0]["id"] == "app-1"
    assert detail["app"]["detection"]["type"] == "msi"


def test_only_the_older_version_is_marked_superseded(client):
    # 7-Zip 23.01 (app-2) supersedes 22.01 (app-1). Intune counts on the newer app the
    # apps it supersedes (supersededAppCount), and on the older one the apps that
    # supersede it (supersedingAppCount): the badge belongs to the older one.
    apps = {app["id"]: app for app in client.get("/api/apps").json()["apps"]}
    assert apps["app-1"]["superseded"] is True
    assert apps["app-2"]["superseded"] is False


def test_rollout_groups_are_validated(client):
    bad = {"pilot": {"targets": [{"type": "group", "id": "nope"}]}}
    response = client.put("/api/apps/app-2/rollout", json=bad)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "error.bad_group_id"


def test_rollout_groups_are_only_saved_for_an_app_the_caller_can_read(client):
    """The groups saved here are assigned later with another admin's token: the
    caller must reach the app in Intune with their own rights first."""
    body = {"name": "Ghost"}
    refused = client.put("/api/apps/no-such-app/rollout", json=body)
    assert refused.status_code == 502
    assert client.put("/api/apps/bad%3F%24x/rollout", json=body).json()["error"]["code"] == (
        "error.bad_id"
    )
    detail = client.get("/api/apps/app-2").json()
    assert detail["rollout"]["name"] != "Ghost"
    assert client.put("/api/apps/app-2/rollout", json={"name": "7-Zip"}).status_code == 200


def test_upload_review_and_publish(client, tmp_path):
    exe = b"MZ" + b"\\x00" * 4096
    response = client.post(
        "/api/analyze/upload",
        files={"file": ("npp.8.7.0.Installer.x64.exe", exe)},
        data={"app_id": "app-3"},
    )
    assert response.status_code == 200, response.text
    job = wait(client, response.json()["id"], {"ready", "error"})
    assert job["state"] == "ready", job
    form = job["result"]["form"]
    assert form["install_command"] == '"npp.8.7.0.Installer.x64.exe" /S'
    assert "path" not in job["result"] and "existing" in job["result"]

    package = client.get(f"/api/jobs/{job['id']}/intunewin")
    assert package.status_code == 200 and package.content[:2] == b"PK"

    form.update(mode="supersede", rollout="prod", version="8.7.0")
    form["detection"]["value"] = "8.7.0"
    started = client.post(f"/api/jobs/{job['id']}/publish", json=form)
    assert started.status_code == 200, started.text
    done = wait(client, job["id"], {"done", "ready"})
    assert done["state"] == "done", done
    new_id = done["result"]["outcome"]["app_id"]
    detail = client.get(f"/api/apps/{new_id}").json()
    assert detail["app"]["version"] == "8.7.0"
    assert detail["older"][0]["id"] == "app-3"


def test_incomplete_form_is_refused_with_a_translatable_error(client):
    response = client.post(
        "/api/analyze/upload", files={"file": ("new.exe", b"MZ" + b"\\x00" * 100)}, data={}
    )
    job = wait(client, response.json()["id"], {"ready", "error"})
    form = job["result"]["form"]
    refused = client.post(f"/api/jobs/{job['id']}/publish", json=form)
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "error.publisher_required"


def test_a_web_page_is_not_an_installer(client, monkeypatch):
    from iafd import web

    def fake_download(url, dest, limit, progress=None, allowed_networks=(), reserve=None):
        from iafd.download import download

        transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"<html>"))
        return download(url, dest, limit, progress, transport=transport, reserve=reserve)

    monkeypatch.setattr(web, "download", fake_download)
    response = client.post("/api/analyze", json={"url": "https://example.test/download"})
    job = wait(client, response.json()["id"], {"ready", "error"})
    assert job["state"] == "error"
    assert job["error"]["code"] == "error.not_installer"


def test_language_files_cannot_be_used_to_read_other_files(client):
    assert client.get("/locales/fr.json").json()["_name"] == "Français"
    for name in ("..%2F..%2Fconfig", "..%2Fstatic%2Fapp", "nope", "%2Fetc%2Fpasswd"):
        assert client.get(f"/locales/{name}.json").status_code == 404, name


def test_sign_out_button_is_hidden_until_someone_signs_in(tmp_path):
    settings = Settings(tenant_id="t", client_id="c", config_dir=tmp_path, work_dir=tmp_path / "w")
    with TestClient(create_app(settings)) as anonymous:
        page = anonymous.get("/").text
        css = anonymous.get("/style.css").text
    # The page ships the button hidden; the interface only reveals it once /api/me answers.
    assert re.search(r'<button id="logout"[^>]*\shidden[\s>]', page)
    # "button { display: ... }" beats the browser's own rule for the hidden attribute:
    # without this rule the attribute has no effect and the button shows on the sign-in screen.
    assert re.search(r"\[hidden\]\s*\{\s*display:\s*none\s*!important;?\s*\}", css)


def test_app_detail_tells_the_install_context_and_the_notification_setting(client):
    detail = client.get("/api/apps/app-2").json()
    assert detail["app"]["run_as"] == "system"
    assert detail["rollout"]["notifications"] == "showAll"
    assert detail["assignments"][0]["notifications"] is None  # made outside the tool

    client.app.state.intune.apps["app-2"]["installExperience"] = {"runAsAccount": "user"}
    assert client.get("/api/apps/app-2").json()["app"]["run_as"] == "user"


def test_notification_setting_is_saved_with_the_groups_and_validated(client):
    quiet = {"name": "7-Zip", "notifications": "hideAll"}
    saved = client.put("/api/apps/app-2/rollout", json=quiet)
    assert saved.status_code == 200, saved.text
    assert client.get("/api/apps/app-2").json()["rollout"]["notifications"] == "hideAll"
    # Saving the groups alone does not reset it.
    client.put("/api/apps/app-2/rollout", json={"name": "7-Zip"})
    assert client.get("/api/apps/app-2").json()["rollout"]["notifications"] == "hideAll"

    refused = client.put("/api/apps/app-2/rollout", json={"notifications": "nothing"})
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "error.bad_notifications"


def test_review_form_of_an_update_carries_the_current_settings(client):
    intune = client.app.state.intune
    intune.apps["app-3"]["installExperience"] = {"runAsAccount": "user"}
    client.put("/api/apps/app-3/rollout", json={"name": "Notepad++", "notifications": "showReboot"})
    response = client.post(
        "/api/analyze/upload",
        files={"file": ("npp.8.7.0.Installer.x64.exe", b"MZ" + b"\\x00" * 4096)},
        data={"app_id": "app-3"},
    )
    job = wait(client, response.json()["id"], {"ready", "error"})
    assert job["state"] == "ready", job
    assert job["result"]["form"]["run_as"] == "user"
    assert job["result"]["rollout"]["notifications"] == "showReboot"

    form = job["result"]["form"]
    form.update(mode="supersede", rollout="none", version="8.7.0", notifications="loud")
    form["detection"]["value"] = "8.7.0"
    apps_before = len(intune.apps)
    refused = client.post(f"/api/jobs/{job['id']}/publish", json=form)
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "error.bad_notifications"
    assert len(intune.apps) == apps_before  # nothing was created


def test_advanced_settings_of_the_current_app_reach_the_review_screen(client):
    intune = client.app.state.intune
    intune.apps["app-3"].update(
        minimumMemoryInMB=4096,
        minimumSupportedWindowsRelease="21H1",
        installExperience={"runAsAccount": "system", "maxRunTimeInMinutes": 90},
    )
    assert "Windows11_23H2" in client.get("/api/config").json()["windows_releases"]
    assert client.get("/api/apps/app-3").json()["app"]["advanced"]["memory_mb"] == 4096

    response = client.post(
        "/api/analyze/upload",
        files={"file": ("npp.8.7.0.Installer.x64.exe", b"MZ" + b"\\x00" * 4096)},
        data={"app_id": "app-3"},
    )
    job = wait(client, response.json()["id"], {"ready", "error"})
    form = job["result"]["form"]
    assert form["advanced"] == {
        "disk_space_mb": None,
        "memory_mb": 4096,
        "processors": None,
        "cpu_speed_mhz": None,
        "windows_release": "21H1",
        "restart_behavior": "basedOnReturnCode",
        "max_run_time": 90,
        "allow_uninstall": False,
    }

    form.update(mode="inplace", version="8.7.0")
    form["detection"]["value"] = "8.7.0"
    form["advanced"]["processors"] = "two"
    refused = client.post(f"/api/jobs/{job['id']}/publish", json=form)
    assert refused.status_code == 400
    assert refused.json()["error"] == {
        "code": "error.advanced_number",
        "detail": "minimumNumberOfProcessors",
    }

    form["advanced"].update(processors="2", disk_space_mb="750")
    started = client.post(f"/api/jobs/{job['id']}/publish", json=form)
    assert started.status_code == 200, started.text
    done = wait(client, job["id"], {"done", "ready"})
    assert done["state"] == "done", done
    app = intune.apps["app-3"]
    assert app["minimumNumberOfProcessors"] == 2 and app["minimumFreeDiskSpaceInMB"] == 750
    assert app["minimumMemoryInMB"] == 4096 and app["minimumSupportedWindowsRelease"] == "21H1"
    assert app["installExperience"] == {"runAsAccount": "system", "maxRunTimeInMinutes": 90}


def test_advanced_settings_are_changed_from_the_application_page(client):
    intune = client.app.state.intune
    intune.apps["app-3"].update(
        minimumMemoryInMB=4096,
        minimumSupportedWindowsRelease="21H1",
        installExperience={"runAsAccount": "user", "maxRunTimeInMinutes": 90},
    )
    before = dict(intune.apps["app-3"])
    advanced = client.get("/api/apps/app-3").json()["app"]["advanced"]
    advanced.update(memory_mb="8192", disk_space_mb="750", restart_behavior="suppress")

    response = client.put("/api/apps/app-3/advanced", json={"advanced": advanced})

    assert response.status_code == 200, response.text
    assert response.json()["app"]["advanced"] == {
        **advanced,
        "memory_mb": 8192,
        "disk_space_mb": 750,
    }
    # One request, with the changes only: no installer, no detection rule.
    assert intune.patches == [
        {
            "@odata.type": "#microsoft.graph.win32LobApp",
            "minimumFreeDiskSpaceInMB": 750,
            "minimumMemoryInMB": 8192,
            "installExperience": {
                "runAsAccount": "user",
                "maxRunTimeInMinutes": 90,
                "deviceRestartBehavior": "suppress",
            },
        }
    ]
    after = intune.apps["app-3"]
    untouched = set(before) - {"minimumMemoryInMB", "installExperience"}
    assert {key: after[key] for key in untouched} == {key: before[key] for key in untouched}


def test_saving_unchanged_advanced_settings_sends_nothing_to_intune(client):
    intune = client.app.state.intune
    advanced = client.get("/api/apps/app-3").json()["app"]["advanced"]
    response = client.put("/api/apps/app-3/advanced", json={"advanced": advanced})
    assert response.status_code == 200, response.text
    assert response.json()["app"]["advanced"] == advanced
    assert intune.patches == []


@pytest.mark.parametrize(
    ("body", "code", "detail"),
    [
        ({"advanced": {"processors": "two"}}, "error.advanced_number", "minimumNumberOfProcessors"),
        ({"advanced": {"max_run_time": 5000}}, "error.advanced_number", "maxRunTimeInMinutes"),
        ({"advanced": {"windows_release": "Windows12"}}, "error.bad_windows_release", ""),
        ({"advanced": "everything"}, "error.bad_advanced", ""),
        ({}, "error.bad_advanced", ""),
    ],
)
def test_invalid_advanced_settings_change_nothing_in_intune(client, body, code, detail):
    intune = client.app.state.intune
    refused = client.put("/api/apps/app-3/advanced", json=body)
    assert refused.status_code == 400
    assert refused.json()["error"] == {"code": code, "detail": detail}
    assert intune.patches == []


def test_advanced_settings_of_an_unknown_or_badly_named_app_are_refused(client):
    intune = client.app.state.intune
    # Reported like everywhere else: what Intune answered, behind the tool's own error.
    unknown = client.put("/api/apps/nope/advanced", json={"advanced": {}})
    assert unknown.status_code == 502
    assert unknown.json()["error"]["code"] == "error.graph"
    bad = client.put("/api/apps/a%27b/advanced", json={"advanced": {}})
    assert bad.status_code == 400
    assert intune.patches == []


def test_advanced_settings_need_a_session_and_the_anti_csrf_header(client):
    del client.headers["X-IAFD"]
    assert client.put("/api/apps/app-3/advanced", json={"advanced": {}}).status_code == 403
    assert client.app.state.intune.patches == []


def test_an_emptied_requirement_is_removed_in_intune(client):
    intune = client.app.state.intune
    intune.apps["app-3"].update(minimumMemoryInMB=4096, minimumFreeDiskSpaceInMB=500)
    advanced = client.get("/api/apps/app-3").json()["app"]["advanced"]
    advanced["memory_mb"] = ""

    response = client.put("/api/apps/app-3/advanced", json={"advanced": advanced})

    assert response.status_code == 200, response.text
    assert intune.patches == [
        {"@odata.type": "#microsoft.graph.win32LobApp", "minimumMemoryInMB": None}
    ]
    assert response.json()["app"]["advanced"]["memory_mb"] is None
    assert response.json()["app"]["advanced"]["disk_space_mb"] == 500


@pytest.mark.parametrize("app_id", ["%2E%2E", "%2E", "..."])
def test_an_identifier_made_of_dots_never_reaches_intune(client, app_id):
    intune = client.app.state.intune
    calls_before = len(intune.calls)
    refused = client.put(f"/api/apps/{app_id}/advanced", json={"advanced": {"memory_mb": "1"}})
    assert refused.status_code in (400, 404)
    assert len(intune.calls) == calls_before
    assert intune.patches == []


def test_advanced_settings_of_an_app_that_is_not_win32_are_refused(client):
    intune = client.app.state.intune
    intune.apps["app-3"]["@odata.type"] = "#microsoft.graph.windowsMobileMSI"
    refused = client.put("/api/apps/app-3/advanced", json={"advanced": {"memory_mb": "1"}})
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "error.not_win32"
    assert intune.patches == []


def test_apply_groups_assigns_what_was_saved_and_hides_the_button_once_live(client):
    detail = client.get("/api/apps/app-3").json()
    assert detail["can_apply"] is False  # nothing configured: nothing to apply

    group = "33333333-3333-3333-3333-333333333333"
    pilot = {"intent": "required", "targets": [{"type": "group", "id": group}]}
    saved = client.put("/api/apps/app-3/rollout", json={"name": "Notepad++", "pilot": pilot})
    assert saved.status_code == 200, saved.text
    assert client.get("/api/apps/app-3").json()["can_apply"] is True

    applied = client.post("/api/apps/app-3/apply")
    assert applied.status_code == 200, applied.text
    after = applied.json()
    assert after["can_apply"] is False
    assert any(item["id"] == group for item in after["assignments"])


def test_apply_groups_on_an_app_without_saved_groups_is_refused(client):
    assert client.get("/api/apps/app-3").json()["can_apply"] is False
    response = client.post("/api/apps/app-3/apply")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "error.nothing_to_apply"


def test_removing_every_group_offers_to_clear_intune_and_lists_it(client):
    everyone = {"intent": "required", "targets": [{"type": "allDevices"}]}
    client.put("/api/apps/app-3/rollout", json={"name": "Notepad++", "pilot": everyone})
    client.post("/api/apps/app-3/apply")

    client.put("/api/apps/app-3/rollout", json={"name": "Notepad++"})
    detail = client.get("/api/apps/app-3").json()
    assert detail["can_apply"] is True
    assert [item["type"] for item in detail["sync"]["removed"]] == ["allDevices"]
    assert detail["sync"]["added"] == []

    after = client.post("/api/apps/app-3/apply").json()
    assert after["assignments"] == []
    assert after["can_apply"] is False


def test_a_target_already_assigned_by_the_pilot_leaves_nothing_to_apply(client):
    everyone = {"intent": "required", "targets": [{"type": "allDevices"}]}
    body = {"name": "Notepad++", "pilot": everyone}
    assert client.put("/api/apps/app-3/rollout", json=body).status_code == 200
    assert client.post("/api/apps/app-3/apply").status_code == 200

    # Intune keeps one assignment per target: "all devices" on production too changes nothing.
    body["prod"] = everyone
    assert client.put("/api/apps/app-3/rollout", json=body).status_code == 200
    detail = client.get("/api/apps/app-3").json()
    assert detail["stage"] == "production"
    assert detail["can_apply"] is False
    assert detail["can_promote"] is False


def test_the_theme_is_kept_on_the_account_and_validated(client):
    assert client.get("/api/me").json()["preferences"] == {}
    saved = client.put("/api/me/preferences", json={"theme": "dark"})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"theme": "dark"}
    assert client.get("/api/me").json()["preferences"] == {"theme": "dark"}

    refused = client.put("/api/me/preferences", json={"theme": "pink"})
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "error.bad_theme"
    assert client.get("/api/me").json()["preferences"] == {"theme": "dark"}


def test_preferences_are_kept_per_account(tmp_path):
    from iafd.store import PreferencesStore

    store = PreferencesStore(tmp_path)
    store.set_theme("user-a", "dark")
    store.set_theme("user-b", "light")
    assert PreferencesStore(tmp_path).get("user-a") == {"theme": "dark"}
    assert PreferencesStore(tmp_path).get("user-b") == {"theme": "light"}
    assert PreferencesStore(tmp_path).get("nobody") == {}
