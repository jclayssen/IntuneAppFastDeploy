import time

import pytest
from fastapi.testclient import TestClient

from iafd import auth as auth_module
from iafd.auth import COOKIE, FLOW_COOKIE, Auth, AuthError
from iafd.config import Settings
from iafd.web import create_app


class FakeMsal:
    """Stands in for the MSAL client: no network, predictable answers."""

    def __init__(self):
        self.accounts = []
        self.silent = {"access_token": "token-1"}
        self.scope = "https://graph.microsoft.com/DeviceManagementApps.ReadWrite.All openid profile"

    def initiate_auth_code_flow(self, scopes, redirect_uri=None, prompt=None):
        self.scopes, self.redirect_uri = scopes, redirect_uri
        return {"state": "s1", "auth_uri": "https://login.test/authorize?state=s1"}

    def acquire_token_by_auth_code_flow(self, flow, query):
        if query.get("code") != "good":
            return {"error": "invalid_grant", "error_description": "bad code"}
        self.accounts = [{"local_account_id": "oid-1", "home_account_id": "home-1"}]
        answer = {
            "access_token": "token-0",
            "id_token_claims": {"oid": "oid-1", "name": "Ada", "preferred_username": "Ada@X.test"},
        }
        if self.scope is not None:
            answer["scope"] = self.scope
        return answer

    def get_accounts(self):
        return self.accounts

    def acquire_token_silent(self, scopes, account=None):
        return self.silent

    def remove_account(self, account):
        self.accounts.remove(account)


def make(**overrides):
    settings = Settings(tenant_id="tenant", client_id="client", **overrides)
    auth = Auth(settings)
    auth._client = FakeMsal()
    return auth


def test_sign_in_creates_a_session_and_tokens_are_refreshed_silently():
    auth = make(public_url="https://deploy.example.test")
    assert auth.begin_login() == "https://login.test/authorize?state=s1"
    assert auth._client.redirect_uri == "https://deploy.example.test/auth/callback"
    session = auth.finish_login({"state": "s1", "code": "good"})
    assert session.user_name == "Ada" and session.login == "ada@x.test"
    assert auth.session(session.id) is session
    assert auth.token(session) == "token-1"
    auth.logout(session.id)
    assert auth.session(session.id) is None and auth._client.accounts == []


def test_a_login_answer_cannot_be_replayed_or_forged():
    auth = make()
    auth.begin_login()
    with pytest.raises(AuthError, match="error.login_expired"):
        auth.finish_login({"state": "other", "code": "good"})
    auth.finish_login({"state": "s1", "code": "good"})
    with pytest.raises(AuthError, match="error.login_expired"):
        auth.finish_login({"state": "s1", "code": "good"})


def test_login_callback_is_bound_to_the_browser_that_started_it():
    auth = make()
    auth.begin_login("browser-a")

    with pytest.raises(AuthError, match="error.login_expired"):
        auth.finish_login({"state": "s1", "code": "good"}, "browser-b")

    session = auth.finish_login({"state": "s1", "code": "good"}, "browser-a")
    assert session.user_id == "oid-1"


def test_pending_sign_ins_are_capped_and_the_oldest_are_forgotten(monkeypatch):
    monkeypatch.setattr(auth_module, "MAX_PENDING_LOGINS", 3)
    auth = make()
    states = iter(f"s{index}" for index in range(1, 100))
    auth._client.initiate_auth_code_flow = lambda *_, **__: {
        "state": (state := next(states)),
        "auth_uri": f"https://login.test/authorize?state={state}",
    }
    for _ in range(5):
        auth.begin_login()

    assert list(auth._flows) == ["s3", "s4", "s5"]
    with pytest.raises(AuthError, match="error.login_expired"):
        auth.finish_login({"state": "s1", "code": "good"})
    assert auth.finish_login({"state": "s5", "code": "good"}).user_id == "oid-1"


def test_refused_code_and_user_restriction():
    auth = make()
    auth.begin_login()
    with pytest.raises(AuthError, match="error.login_failed"):
        auth.finish_login({"state": "s1", "code": "bad"})
    restricted = make(allowed_users=["boss@x.test"])
    restricted.begin_login()
    with pytest.raises(AuthError, match="error.user_not_allowed"):
        restricted.finish_login({"state": "s1", "code": "good"})


def test_lost_refresh_token_ends_the_session():
    auth = make()
    auth.begin_login()
    session = auth.finish_login({"state": "s1", "code": "good"})
    auth._client.silent = None
    with pytest.raises(AuthError, match="error.session_expired"):
        auth.token(session)
    assert auth.session(session.id) is None


def test_missing_configuration_is_reported():
    with pytest.raises(AuthError, match="error.not_configured"):
        Auth(Settings()).begin_login()


# ------------------------------------------------- permissions come from the Entra app registration


def test_sign_in_asks_for_what_the_app_registration_grants_and_nothing_by_name():
    auth = make()
    auth.begin_login()
    # ".default": the permissions consented on the app registration, whatever they are.
    assert auth._client.scopes == ["https://graph.microsoft.com/.default"]


def signed_in(scope, **overrides):
    auth = make(**overrides)
    auth._client.scope = scope
    auth.begin_login()
    return auth, auth.finish_login({"state": "s1", "code": "good"})


def test_the_session_knows_the_permissions_the_token_carries():
    _, session = signed_in(
        "https://graph.microsoft.com/DeviceManagementApps.ReadWrite.All "
        "https://graph.microsoft.com/DeviceManagementManagedDevices.Read.All "
        "https://graph.microsoft.com/.default openid profile offline_access email"
    )
    assert session.permissions == {
        "DeviceManagementApps.ReadWrite.All",
        "DeviceManagementManagedDevices.Read.All",
    }


def test_permission_names_are_read_with_or_without_the_resource_in_front():
    _, session = signed_in("DeviceManagementApps.ReadWrite.All GroupMember.Read.All")
    assert session.permissions == {"DeviceManagementApps.ReadWrite.All", "GroupMember.Read.All"}


def test_sign_in_is_refused_when_the_permission_everything_needs_is_not_granted():
    auth = make()
    auth._client.scope = "https://graph.microsoft.com/User.Read openid profile"
    auth.begin_login()
    with pytest.raises(AuthError, match="error.base_permission_missing") as caught:
        auth.finish_login({"state": "s1", "code": "good"})
    assert caught.value.detail == "DeviceManagementApps.ReadWrite.All"


def test_an_answer_that_lists_no_permission_does_not_block_sign_in():
    _, session = signed_in(None)
    assert session.permissions == frozenset()


def test_the_token_is_kept_until_it_is_about_to_expire():
    auth, session = signed_in("DeviceManagementApps.ReadWrite.All", session_hours=1)
    auth._client.expires_in = 3600
    auth._client.silent = {"access_token": "token-1", "expires_in": 3600}
    assert auth.token(session) == "token-1"
    # Asked again within its lifetime: MSAL is not called.
    auth._client.silent = {"access_token": "token-2", "expires_in": 3600}
    assert auth.token(session) == "token-1"
    session.token_expires = 0
    assert auth.token(session) == "token-2"


def test_a_renewed_token_brings_the_permissions_granted_since():
    auth, session = signed_in("DeviceManagementApps.ReadWrite.All")
    auth._client.silent = {
        "access_token": "token-1",
        "expires_in": 3600,
        "scope": "DeviceManagementApps.ReadWrite.All GroupMember.Read.All",
    }
    auth.token(session)
    assert "GroupMember.Read.All" in session.permissions
    # A cached answer says nothing about permissions: what is known is kept.
    session.token_expires = 0
    auth._client.silent = {"access_token": "token-2", "expires_in": 3600}
    auth.token(session)
    assert "GroupMember.Read.All" in session.permissions


def test_a_name_given_for_another_resource_is_not_a_graph_permission():
    _, session = signed_in(
        "https://graph.microsoft.com/DeviceManagementApps.ReadWrite.All "
        "https://other.example/Group.ReadWrite.All "
        "https://graph.microsoft.com/extra/GroupMember.Read.All"
    )
    assert session.permissions == {"DeviceManagementApps.ReadWrite.All"}


def test_the_resource_follows_the_cloud_the_tool_is_set_for():
    _, session = signed_in(
        "https://graph.microsoft.us/DeviceManagementApps.ReadWrite.All "
        "https://graph.microsoft.com/GroupMember.Read.All",
        graph_url="https://graph.microsoft.us/beta",
    )
    assert session.permissions == {"DeviceManagementApps.ReadWrite.All"}


def test_signing_out_takes_the_kept_token_away():
    auth, session = signed_in("DeviceManagementApps.ReadWrite.All")
    auth._client.silent = {"access_token": "token-1", "expires_in": 3600}
    assert auth.token(session) == "token-1"
    auth.logout(session.id)
    # A job that still holds the session gets nothing: the account is gone from MSAL too.
    with pytest.raises(AuthError, match="error.session_expired"):
        auth.token(session)


def test_an_expired_session_leaves_no_refresh_token_behind(monkeypatch):
    """MSAL keeps the refresh token of an account until it is removed: a session that
    simply runs out must not leave it in memory until the next restart."""
    auth = make(session_hours=1)
    auth.begin_login()
    session = auth.finish_login({"state": "s1", "code": "good"})
    now = time.time()
    monkeypatch.setattr("iafd.auth.time.time", lambda: now + 7200)
    assert auth.session(session.id) is None
    assert auth._client.accounts == []
    assert session.access_token == ""


def test_expired_sessions_are_swept_even_if_never_used_again(monkeypatch):
    auth = make(session_hours=1)
    auth.begin_login()
    old = auth.finish_login({"state": "s1", "code": "good"})
    now = time.time()
    monkeypatch.setattr("iafd.auth.time.time", lambda: now + 7200)
    auth.session("someone-else")
    assert old.id not in auth._sessions
    assert auth._client.accounts == []


def test_a_refused_renewal_forgets_the_account():
    auth = make()
    auth.begin_login()
    session = auth.finish_login({"state": "s1", "code": "good"})
    session.token_expires = 0
    auth._client.silent = {"error": "invalid_grant"}
    with pytest.raises(AuthError, match="error.session_expired"):
        auth.token(session)
    assert auth._client.accounts == []


def test_a_sign_in_without_an_object_id_is_refused():
    auth = make()
    original = auth._client.acquire_token_by_auth_code_flow

    def no_oid(flow, query):
        answer = original(flow, query)
        answer["id_token_claims"].pop("oid")
        return answer

    auth._client.acquire_token_by_auth_code_flow = no_oid
    auth.begin_login()
    with pytest.raises(AuthError, match="error.login_failed"):
        auth.finish_login({"state": "s1", "code": "good"})


def test_signing_out_of_one_browser_keeps_the_other_session_working():
    auth = make()
    auth.begin_login()
    first = auth.finish_login({"state": "s1", "code": "good"})
    auth.begin_login()
    second = auth.finish_login({"state": "s1", "code": "good"})
    auth.logout(first.id)
    second.token_expires = 0
    assert auth.token(second) == "token-1"
    auth.logout(second.id)
    assert auth._client.accounts == []


def test_the_sign_in_routes_bind_the_callback_to_the_browser_cookie(tmp_path):
    auth = make(config_dir=tmp_path, work_dir=tmp_path / "work")
    app = create_app(auth.settings, auth=auth)
    with (
        TestClient(app, follow_redirects=False) as browser,
        TestClient(app, follow_redirects=False) as other,
    ):
        started = browser.get("/auth/login")
        assert started.status_code == 302
        assert started.headers["location"].startswith("https://login.test/authorize")
        set_cookie = started.headers["set-cookie"]
        assert set_cookie.startswith(f"{FLOW_COOKIE}=") and "httponly" in set_cookie.lower()

        # The same answer from Microsoft, shown in a browser that did not start the sign-in.
        stolen = other.get("/auth/callback", params={"state": "s1", "code": "good"})
        assert stolen.headers["location"] == "/?login_error=error.login_expired"
        assert COOKIE not in stolen.cookies

        finished = browser.get("/auth/callback", params={"state": "s1", "code": "good"})
        assert finished.headers["location"] == "/"
        assert finished.cookies.get(COOKIE)
        assert FLOW_COOKIE not in browser.cookies  # cleared once used


def test_a_sign_in_never_reuses_a_binding_the_browser_sent(tmp_path):
    auth = make(config_dir=tmp_path, work_dir=tmp_path / "work")
    with TestClient(create_app(auth.settings, auth=auth), follow_redirects=False) as browser:
        browser.cookies.set(FLOW_COOKIE, "planted-by-someone-else")
        started = browser.get("/auth/login")
        assert "planted-by-someone-else" not in started.headers["set-cookie"]
        assert auth._flows["s1"][2] != "planted-by-someone-else"
