"""The optional app-only identity of the automations: a certificate on a registration of
its own, a switch in the environment that cuts it, and sessions that only the timer holds."""

from __future__ import annotations

import base64
import json

import pytest

from iafd import apponly, certapp
from iafd.actor import Actor
from iafd.apponly import AppIdentity, AppOnlyError
from iafd.config import Settings

from .fake_alerts import certificate_pem


def jwt(payload: dict) -> str:
    def part(value: dict) -> str:
        raw = json.dumps(value).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return f"{part({'alg': 'RS256'})}.{part(payload)}.signature"


class TokenMsal:
    """``msal.ConfidentialClientApplication`` answering with a token that carries roles."""

    built: list[dict] = []
    answer: dict = {}

    def __init__(self, client_id, authority=None, client_credential=None, **kwargs):
        TokenMsal.built.append({"client_id": client_id, "authority": authority})

    def acquire_token_for_client(self, scopes):
        return TokenMsal.answer


ROLES = ["DeviceManagementApps.ReadWrite.All", "GroupMember.Read.All"]


@pytest.fixture(autouse=True)
def fake_msal(monkeypatch):
    TokenMsal.built = []
    TokenMsal.answer = {"access_token": jwt({"roles": ROLES, "exp": 2_000_000_000})}
    monkeypatch.setattr(certapp, "ConfidentialClientApplication", TokenMsal)


@pytest.fixture
def cert_file(tmp_path):
    key, cert = certificate_pem(days=90, name="iafd-app-only")
    path = tmp_path / "app.pem"
    path.write_text(key + cert, encoding="ascii")
    return path


def settings() -> Settings:
    return Settings(tenant_id="tenant-guid", client_id="sign-in-guid")


def identity(cert_file, **env) -> AppIdentity:
    environ = {"APP_ONLY_CLIENT_ID": "app-only-guid", "APP_ONLY_CERT_FILE": str(cert_file), **env}
    return AppIdentity(settings(), environ)


def test_nothing_set_means_not_configured_and_names_what_is_missing():
    app = AppIdentity(Settings(), {})

    assert app.state() == "not_configured"
    assert app.missing() == ["TENANT_ID", "APP_ONLY_CLIENT_ID", "APP_ONLY_CERT_FILE"]
    assert app.not_after() is None


def test_a_configured_identity_is_ready_and_reads_its_certificate_end(cert_file):
    app = identity(cert_file)

    assert app.state() == "ready"
    assert app.missing() == []
    assert app.not_after() is not None


@pytest.mark.parametrize("value", ["1", "true", "yes", "TRUE", " on "])
def test_the_environment_switch_cuts_it_whatever_else_is_set(cert_file, value):
    app = identity(cert_file, APP_ONLY_DISABLED=value)

    assert app.state() == "disabled"
    with pytest.raises(AppOnlyError) as raised:
        app.session("win32_apps")
    assert raised.value.code == "error.app_only_disabled"
    assert TokenMsal.built == []  # Entra is not even asked


@pytest.mark.parametrize("value", ["", "0", "false", "no"])
def test_other_values_of_the_switch_leave_it_on(cert_file, value):
    assert identity(cert_file, APP_ONLY_DISABLED=value).state() == "ready"


@pytest.mark.parametrize("variable", ["CLIENT_ID", "MAIL_APP_CLIENT_ID"])
def test_the_sign_in_or_mail_registration_is_never_reused(cert_file, variable):
    environ = {variable: "app-only-guid"}
    app = (
        AppIdentity(
            Settings(tenant_id="tenant-guid", client_id="app-only-guid"),
            {
                "APP_ONLY_CLIENT_ID": "app-only-guid",
                "APP_ONLY_CERT_FILE": str(cert_file),
            },
        )
        if variable == "CLIENT_ID"
        else identity(cert_file, **environ)
    )

    assert app.state() == "same_registration"
    with pytest.raises(AppOnlyError) as raised:
        app.session("win32_apps")
    assert raised.value.code == "error.app_only_same_registration"


def test_a_session_acts_as_the_tool_with_the_application_permissions(cert_file):
    session = identity(cert_file).session("win32_apps")

    assert session.kind == "app"
    assert session.login == "app:win32_apps"
    assert session.permissions == frozenset(ROLES)
    assert session.access_token
    assert Actor.of_session(session).label() == "app:win32_apps"
    (built,) = TokenMsal.built
    assert built["client_id"] == "app-only-guid"
    assert built["authority"] == "https://login.microsoftonline.com/tenant-guid"


def test_a_session_is_never_one_a_browser_could_use(cert_file):
    session = identity(cert_file).session("win32_apps")

    assert session.id.startswith("app:")
    assert session.home_account_id == ""


@pytest.mark.parametrize(
    "token",
    ["not-a-jwt", "a.b.c", jwt({"roles": "DeviceManagementApps.ReadWrite.All"}), jwt({})],
)
def test_a_token_whose_roles_cannot_be_read_grants_nothing(cert_file, token):
    TokenMsal.answer = {"access_token": token}

    assert identity(cert_file).session("win32_apps").permissions == frozenset()


def test_roles_that_are_not_text_are_left_out(cert_file):
    TokenMsal.answer = {"access_token": jwt({"roles": ["A.Read.All", 3, None, "x" * 300]})}

    assert identity(cert_file).session("win32_apps").permissions == frozenset({"A.Read.All"})


def test_entra_refusing_the_certificate_is_an_error_with_its_codes_only(cert_file):
    TokenMsal.answer = {
        "error": "invalid_client",
        "error_codes": [700027],
        "error_description": "AADSTS700027 secret trace id",
    }

    with pytest.raises(AppOnlyError) as raised:
        identity(cert_file).session("win32_apps")
    assert raised.value.code == "error.app_only_token"
    assert "700027" in raised.value.detail
    assert "trace" not in raised.value.detail


def test_a_file_without_its_key_is_a_certificate_error(tmp_path):
    _, cert = certificate_pem()
    path = tmp_path / "app.pem"
    path.write_text(cert, encoding="ascii")

    with pytest.raises(AppOnlyError) as raised:
        identity(path).session("win32_apps")
    assert raised.value.code == "error.app_only_certificate"


def test_the_token_of_a_graph_is_asked_for_the_graph_resource(cert_file, monkeypatch):
    asked = []
    app = identity(cert_file)
    monkeypatch.setattr(app.cert, "token", lambda scope: asked.append(scope) or "t")

    assert app.token() == "t"
    assert asked == ["https://graph.microsoft.com/.default"]


def test_only_some_automations_may_ever_act_as_the_tool():
    assert apponly.APP_KINDS == frozenset({"win32_apps", "winget_apps"})


def test_the_describe_of_the_page_names_no_secret(cert_file):
    described = identity(cert_file).describe()

    assert described["state"] == "ready"
    assert described["client_id"] == "app-only-guid"
    assert described["not_after"]
    assert str(cert_file) not in json.dumps(described)


def test_a_graph_of_the_tool_refuses_every_delete_before_sending_it():
    import httpx

    from iafd.graph import Graph, GraphError

    sent = []

    def answer(request):
        sent.append(request.method)
        return httpx.Response(200, json={})

    graph = Graph(lambda: "t", transport=httpx.MockTransport(answer), sleep=lambda _: None)
    graph.deletes_allowed = False

    with pytest.raises(GraphError) as raised:
        graph.request("DELETE", "/deviceAppManagement/mobileApps/x")
    assert raised.value.code == "app_only_no_delete"
    graph.request("GET", "/me")
    assert sent == ["GET"]
    with pytest.raises(GraphError):
        graph.request("delete", "/groups/x")
