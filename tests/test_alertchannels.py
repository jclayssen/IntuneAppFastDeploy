"""The four notification channels: SMTP, Graph mail, Teams Workflows, a generic webhook."""

import datetime as dt
import email
import hashlib
import hmac
import json
import smtplib
import ssl

import pytest

from iafd import alertchannels
from iafd.alertchannels import (
    AlertError,
    GraphMailChannel,
    MailApp,
    SmtpChannel,
    TeamsChannel,
    WebhookChannel,
    valid_address,
)
from iafd.config import Settings

from .fake_alerts import FakeMsal, Hooks, SmtpServer, certificate_pem, message

TEAMS_URL = "https://prod-01.westeurope.logic.azure.com:443/workflows/abc/triggers/manual/paths/invoke?api-version=2016-06-01&sig=SECRET"
HOOK_URL = "https://hooks.contoso.com/iafd?token=SECRET"


@pytest.fixture(autouse=True)
def _no_real_msal(monkeypatch):
    FakeMsal.built.clear()
    monkeypatch.setattr(alertchannels, "ConfidentialClientApplication", FakeMsal)


def settings(**changes) -> Settings:
    return Settings(tenant_id="tenant-guid", client_id="sign-in-app", **changes)


@pytest.fixture
def cert_file(tmp_path):
    key, cert = certificate_pem(days=200)
    path = tmp_path / "mail.pem"
    path.write_text(key + cert, encoding="ascii")
    return path


def mail_app(cert_file, **env) -> MailApp:
    environ = {"MAIL_APP_CLIENT_ID": "mail-app-guid", "MAIL_APP_CERT_FILE": str(cert_file), **env}
    return MailApp(settings(), environ)


# --------------------------------------------------------------------------- addresses


@pytest.mark.parametrize(
    "address", ["it@contoso.com", "first.last+iafd@mail.contoso.co.uk", "o'brien@x.io"]
)
def test_plain_mail_addresses_are_accepted(address):
    assert valid_address(address)


@pytest.mark.parametrize(
    "address",
    [
        "",
        "no-at.contoso.com",
        "a@b",
        "a b@contoso.com",
        "a@contoso.com\r\nBcc: x@evil.com",
        "Name <a@contoso.com>",
        "a@-contoso.com",
        "a@contoso.com,b@contoso.com",
        "é@contoso.com",
        "a" * 250 + "@contoso.com",
    ],
)
def test_anything_else_is_refused(address):
    assert not valid_address(address)


# --------------------------------------------------------------------------- mail app


def test_the_mail_app_says_what_is_missing():
    app = MailApp(Settings(), {})
    assert app.missing() == ["TENANT_ID", "MAIL_APP_CLIENT_ID", "MAIL_APP_CERT_FILE"]


def test_the_mail_app_signs_in_with_its_certificate_and_a_sha256_thumbprint(cert_file):
    app = mail_app(cert_file)

    assert app.missing() == []
    assert app.token("https://graph.microsoft.com/.default") == (
        "token-for-https://graph.microsoft.com/.default"
    )
    (built,) = FakeMsal.built
    assert built["client_id"] == "mail-app-guid"
    assert built["authority"] == "https://login.microsoftonline.com/tenant-guid"
    credential = built["credential"]
    assert credential["private_key"].startswith("-----BEGIN PRIVATE KEY-----")
    assert credential["public_certificate"].startswith("-----BEGIN CERTIFICATE-----")
    assert "thumbprint" not in credential  # MSAL then uses SHA-256, not SHA-1


def test_the_mail_app_is_built_once_until_its_certificate_changes(cert_file):
    app = mail_app(cert_file)
    app.token("scope-a")
    app.token("scope-b")
    assert len(FakeMsal.built) == 1

    key, cert = certificate_pem(days=400)
    cert_file.write_text(cert + key, encoding="ascii")  # the order does not matter
    app.token("scope-a")
    assert len(FakeMsal.built) == 2


def test_the_mail_app_reads_when_its_certificate_ends(cert_file):
    ends = mail_app(cert_file).not_after()
    assert ends is not None
    assert dt.timedelta(days=199) < ends - dt.datetime.now(dt.UTC) < dt.timedelta(days=201)


def test_a_certificate_without_its_key_is_refused(tmp_path):
    _, cert = certificate_pem()
    path = tmp_path / "mail.pem"
    path.write_text(cert, encoding="ascii")
    app = mail_app(path)

    with pytest.raises(AlertError) as raised:
        app.token("scope")
    assert raised.value.code == "error.alert_certificate"
    assert app.not_after() is None
    assert FakeMsal.built == []


def test_a_key_of_another_certificate_is_refused(tmp_path):
    key, _ = certificate_pem()
    _, cert = certificate_pem()
    path = tmp_path / "mail.pem"
    path.write_text(key + cert, encoding="ascii")

    with pytest.raises(AlertError) as raised:
        mail_app(path).token("scope")
    assert raised.value.code == "error.alert_certificate"


def test_a_refused_token_names_the_entra_error_only(cert_file, monkeypatch, caplog):
    class Refusing(FakeMsal):
        def acquire_token_for_client(self, scopes):
            return {
                "error": "invalid_client",
                "error_description": "AADSTS700027: Client assertion contains an invalid "
                "signature. Trace ID: 1234",
                "error_codes": [700027],
            }

    monkeypatch.setattr(alertchannels, "ConfidentialClientApplication", Refusing)
    with pytest.raises(AlertError) as raised:
        mail_app(cert_file).token("scope")
    assert raised.value.code == "error.alert_token"
    assert raised.value.detail == "invalid_client 700027"
    assert "Trace ID" not in caplog.text


# --------------------------------------------------------------------------- SMTP


def smtp(server: SmtpServer, cert_file=None, **env) -> SmtpChannel:
    environ = {"SMTP_HOST": "smtp.contoso.com", "SMTP_FROM": "iafd@contoso.com", **env}
    app = MailApp(settings(), environ) if cert_file is None else mail_app(cert_file, **environ)
    return SmtpChannel(app, environ, smtp=server)


def test_smtp_needs_a_server_and_a_sender():
    channel = SmtpChannel(MailApp(settings(), {}), {}, smtp=SmtpServer())
    assert channel.missing() == ["SMTP_HOST", "SMTP_FROM"]


def test_smtp_names_the_settings_that_are_not_valid():
    channel = smtp(
        SmtpServer(),
        SMTP_PORT="smtp",
        SMTP_SECURITY="none",
        SMTP_AUTH="ntlm",
        SMTP_FROM="not an address",
    )
    assert channel.missing() == ["SMTP_FROM", "SMTP_PORT", "SMTP_SECURITY", "SMTP_AUTH"]


def test_smtp_through_a_relay_uses_starttls_and_no_sign_in():
    server = SmtpServer()
    channel = smtp(server)

    assert channel.missing() == []
    assert channel.details() == {
        "host": "smtp.contoso.com",
        "port": 587,
        "security": "starttls",
        "auth": "none",
        "sender": "iafd@contoso.com",
    }
    channel.send(message(), ["it@contoso.com", "ops@contoso.com"])

    assert server.calls[0] == ("connect", "SMTP", "smtp.contoso.com", 587)
    assert ("starttls", True) in server.calls
    assert not any(call[0] in ("login", "auth") for call in server.calls)
    assert ("send", "iafd@contoso.com", ["it@contoso.com", "ops@contoso.com"]) in server.calls
    assert server.calls[-1] == ("quit",)


def test_smtp_on_port_465_starts_in_tls():
    server = SmtpServer()
    channel = smtp(server, SMTP_SECURITY="tls")
    channel.send(message(), ["it@contoso.com"])
    assert server.calls[0] == ("connect", "SMTP_SSL", "smtp.contoso.com", 465)
    assert not any(call[0] == "starttls" for call in server.calls)


def test_smtp_with_a_password(tmp_path):
    secret = tmp_path / "pw"
    secret.write_text("p@ss\n", encoding="utf-8")
    server = SmtpServer()
    channel = smtp(server, SMTP_USERNAME="iafd@contoso.com", SMTP_PASSWORD_FILE=str(secret))

    assert channel.details()["auth"] == "password"
    channel.send(message(), ["it@contoso.com"])
    assert ("login", "iafd@contoso.com", "p@ss") in server.calls


def test_smtp_with_a_password_needs_both_the_account_and_the_password():
    channel = smtp(SmtpServer(), SMTP_AUTH="password")
    assert channel.missing() == ["SMTP_USERNAME", "SMTP_PASSWORD"]


def test_office_365_smtp_signs_in_with_the_mail_app(cert_file):
    server = SmtpServer()
    channel = smtp(
        server,
        cert_file,
        SMTP_HOST="smtp.office365.com",
        SMTP_AUTH="oauth",
        SMTP_USERNAME="iafd@contoso.com",
    )

    assert channel.missing() == []
    channel.send(message(), ["it@contoso.com"])
    (auth,) = [call for call in server.calls if call[0] == "auth"]
    assert auth[1] == "XOAUTH2"
    assert auth[2] == (
        "user=iafd@contoso.com\x01auth=Bearer token-for-https://outlook.office365.com/.default\x01\x01"
    )


def test_office_365_smtp_without_the_mail_app_says_what_to_set():
    channel = smtp(SmtpServer(), SMTP_AUTH="oauth", SMTP_USERNAME="iafd@contoso.com")
    assert channel.missing() == ["MAIL_APP_CLIENT_ID", "MAIL_APP_CERT_FILE"]


def test_the_mail_carries_text_html_and_no_header_injection():
    server = SmtpServer()
    channel = smtp(server)
    channel.send(
        message(
            subject="7-Zip <b>\r\nBcc: victim@evil.com",
            text='Version "24.09" <script>alert(1)</script>',
        ),
        ["it@contoso.com"],
    )
    (sent,) = server.sent
    parsed = email.message_from_bytes(sent.as_bytes())
    assert parsed["Bcc"] is None
    assert "\n" not in parsed["Subject"] and "\r" not in parsed["Subject"]
    assert parsed["From"] == "iafd@contoso.com"
    assert parsed["To"] == "it@contoso.com"
    assert parsed["Auto-Submitted"] == "auto-generated"
    assert parsed["Message-ID"].endswith("@contoso.com>")
    parts = {
        part.get_content_type(): part.get_payload(decode=True).decode()
        for part in parsed.walk()
        if not part.is_multipart()
    }
    assert "<script>" in parts["text/plain"]  # plain text shows it as it is
    assert "<script>" not in parts["text/html"]
    assert "&lt;script&gt;" in parts["text/html"]
    assert 'href="https://iafd.contoso.com/#/automations"' in parts["text/html"]


@pytest.mark.parametrize(
    ("step", "error", "code"),
    [
        (
            "login",
            smtplib.SMTPAuthenticationError(535, b"5.7.3 Authentication unsuccessful"),
            "error.alert_smtp_auth",
        ),
        (
            "starttls",
            smtplib.SMTPNotSupportedError("STARTTLS extension not supported"),
            "error.alert_smtp_tls",
        ),
        (
            "starttls",
            ssl.SSLCertVerificationError("certificate verify failed"),
            "error.alert_smtp_tls",
        ),
        (
            "send",
            smtplib.SMTPRecipientsRefused({"it@contoso.com": (550, b"no")}),
            "error.alert_smtp_refused",
        ),
        ("connect", ConnectionRefusedError(111, "refused"), "error.alert_smtp_failed"),
    ],
)
def test_smtp_errors_become_keys_without_the_server_text(step, error, code):
    server = SmtpServer(fail_on=step, error=error)
    channel = smtp(server, SMTP_USERNAME="iafd@contoso.com", SMTP_PASSWORD="pw")
    with pytest.raises(AlertError) as raised:
        channel.send(message(), ["it@contoso.com"])
    assert raised.value.code == code
    assert "Authentication unsuccessful" not in raised.value.detail
    assert "pw" not in str(raised.value)


# --------------------------------------------------------------------------- Graph mail


def graph_mail(cert_file, hooks: Hooks, **env) -> GraphMailChannel:
    environ = {"GRAPH_MAIL_SENDER": "iafd@contoso.com", **env}
    return GraphMailChannel(
        mail_app(cert_file, **environ),
        "https://graph.microsoft.com/beta",
        environ,
        transport=hooks.transport(),
    )


def test_graph_mail_sends_from_its_mailbox_with_the_mail_app(cert_file):
    hooks = Hooks(status=202)
    channel = graph_mail(cert_file, hooks)

    assert channel.missing() == []
    assert channel.details() == {"sender": "iafd@contoso.com"}
    channel.send(message(text="<b>bold</b>"), ["it@contoso.com"])

    (request,) = hooks.requests
    assert str(request.url) == "https://graph.microsoft.com/beta/users/iafd%40contoso.com/sendMail"
    assert (
        request.headers["authorization"] == "Bearer token-for-https://graph.microsoft.com/.default"
    )
    sent = hooks.json()["message"]
    assert sent["toRecipients"] == [{"emailAddress": {"address": "it@contoso.com"}}]
    assert sent["body"]["contentType"] == "HTML"
    assert "&lt;b&gt;bold&lt;/b&gt;" in sent["body"]["content"]


def test_graph_mail_needs_a_sender_and_the_mail_app():
    channel = GraphMailChannel(MailApp(settings(), {}), "https://graph.microsoft.com/beta", {})
    assert channel.missing() == ["GRAPH_MAIL_SENDER", "MAIL_APP_CLIENT_ID", "MAIL_APP_CERT_FILE"]


def test_graph_mail_refused_by_graph_names_the_status(cert_file):
    channel = graph_mail(cert_file, Hooks(status=403))
    with pytest.raises(AlertError) as raised:
        channel.send(message(), ["it@contoso.com"])
    assert raised.value.code == "error.alert_http"
    assert raised.value.detail == "403"


# --------------------------------------------------------------------------- Teams


def test_teams_posts_an_adaptive_card_in_a_message_envelope():
    hooks = Hooks(status=202)
    channel = TeamsChannel({"TEAMS_WORKFLOW_URL": TEAMS_URL}, transport=hooks.transport())

    assert channel.missing() == []
    assert channel.details() == {"host": "prod-01.westeurope.logic.azure.com"}
    channel.send(message(), [])

    body = hooks.json()
    assert body["type"] == "message"
    (attachment,) = body["attachments"]
    assert attachment["contentType"] == "application/vnd.microsoft.card.adaptive"
    card = attachment["content"]
    assert card["type"] == "AdaptiveCard"
    assert card["version"] == "1.4"
    assert card["actions"] == [
        {
            "type": "Action.OpenUrl",
            "title": "Open IntuneAppFastDeploy",
            "url": "https://iafd.contoso.com/#/automations",
        }
    ]


def test_teams_text_is_never_read_as_markdown():
    """A manifest could carry [a link](https://evil); TextRun shows it as plain text."""
    hooks = Hooks()
    channel = TeamsChannel({"TEAMS_WORKFLOW_URL": TEAMS_URL}, transport=hooks.transport())
    channel.send(message(text="[Click](https://evil.example) **now**"), [])

    card = hooks.json()["attachments"][0]["content"]
    blocks = card["body"]
    assert all(block["type"] == "RichTextBlock" for block in blocks)
    runs = [run for block in blocks for run in block["inlines"]]
    assert all(run["type"] == "TextRun" for run in runs)
    assert "[Click](https://evil.example) **now**" in [run["text"] for run in runs]


@pytest.mark.parametrize(
    "url",
    [
        "http://prod-01.westeurope.logic.azure.com/workflows/x",
        "https://user:pass@prod-01.westeurope.logic.azure.com/workflows/x",
        "not a url",
        "https:///nohost",
    ],
)
def test_teams_refuses_a_url_that_is_not_plain_https(url):
    channel = TeamsChannel({"TEAMS_WORKFLOW_URL": url}, transport=Hooks().transport())
    assert channel.missing() == ["TEAMS_WORKFLOW_URL"]


def test_teams_follows_no_redirect():
    hooks = Hooks(status=302, headers={"location": "https://elsewhere.example/"})
    channel = TeamsChannel({"TEAMS_WORKFLOW_URL": TEAMS_URL}, transport=hooks.transport())
    with pytest.raises(AlertError) as raised:
        channel.send(message(), [])
    assert raised.value.code == "error.alert_http"
    assert raised.value.detail == "302"
    assert len(hooks.requests) == 1


# --------------------------------------------------------------------------- webhook


def test_the_webhook_gets_json_signed_with_its_secret():
    hooks = Hooks(status=204)
    channel = WebhookChannel(
        {"NOTIFY_WEBHOOK_URL": HOOK_URL, "NOTIFY_WEBHOOK_SECRET": "shared-secret"},
        transport=hooks.transport(),
        clock=lambda: 1764744060.0,
    )

    assert channel.details() == {"host": "hooks.contoso.com", "signed": True}
    channel.send(message(), [])

    (request,) = hooks.requests
    body = request.content
    assert json.loads(body) == {
        "id": "d0c5e1a2-0000-4000-8000-000000000001",
        "event": "failed",
        "automation": "removal_sweep",
        "key": "2026-12-03",
        "subject": "IntuneAppFastDeploy: End of removal rules failed",
        "text": "The automation stopped on an error.",
        "link": "https://iafd.contoso.com/#/automations",
        "at": "2026-12-03T06:41:00Z",
        "test": False,
        "values": {"automation": "End of removal rules"},
    }
    assert request.headers["content-type"] == "application/json"
    assert request.headers["x-iafd-event"] == "failed"
    assert request.headers["x-iafd-delivery"] == "d0c5e1a2-0000-4000-8000-000000000001"
    assert request.headers["x-iafd-timestamp"] == "1764744060"
    expected = hmac.new(b"shared-secret", b"1764744060." + body, hashlib.sha256).hexdigest()
    assert request.headers["x-iafd-signature"] == f"sha256={expected}"


def test_a_webhook_without_a_secret_is_sent_unsigned():
    hooks = Hooks()
    channel = WebhookChannel({"NOTIFY_WEBHOOK_URL": HOOK_URL}, transport=hooks.transport())
    assert channel.details()["signed"] is False
    channel.send(message(), [])
    assert "x-iafd-signature" not in hooks.requests[0].headers


def test_a_webhook_on_the_local_network_is_blocked_unless_allowed():
    channel = WebhookChannel({"NOTIFY_WEBHOOK_URL": "https://127.0.0.1:9/hook"})
    with pytest.raises(AlertError) as raised:
        channel.send(message(), [])
    assert raised.value.code == "error.alert_blocked"


def test_allowed_networks_must_be_networks():
    channel = WebhookChannel(
        {"NOTIFY_WEBHOOK_URL": HOOK_URL, "NOTIFY_ALLOWED_NETWORKS": "10.0.0.0/8, lan"}
    )
    assert channel.missing() == ["NOTIFY_ALLOWED_NETWORKS"]


def test_an_unreachable_webhook_says_so_without_its_url():
    def handler(request):
        raise __import__("httpx").ConnectError("down", request=request)

    import httpx

    channel = WebhookChannel(
        {"NOTIFY_WEBHOOK_URL": HOOK_URL}, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(AlertError) as raised:
        channel.send(message(), [])
    assert raised.value.code == "error.alert_unreachable"
    assert "SECRET" not in str(raised.value)


# --------------------------------------------------------------------------- build


def test_build_gives_every_channel_in_order(cert_file):
    channels = alertchannels.build(settings(), {})
    assert list(channels) == ["smtp", "graph_mail", "teams", "webhook"]
    assert [channel.needs_recipients for channel in channels.values()] == [True, True, False, False]


def test_a_server_that_hangs_up_on_quit_still_counts_as_sent():
    server = SmtpServer(fail_on="quit", error=smtplib.SMTPServerDisconnected("bye"))
    smtp(server).send(message(), ["it@contoso.com"])
    assert len(server.sent) == 1
    assert server.calls[-1] == ("close",)


def test_a_port_that_is_not_ascii_digits_is_named_not_raised():
    assert smtp(SmtpServer(), SMTP_PORT="²").missing() == ["SMTP_PORT"]


@pytest.mark.parametrize("address", ["a%b@contoso.com", "a!b@contoso.com", "a/b@contoso.com"])
def test_routing_characters_are_refused_in_an_address(address):
    assert not valid_address(address)


def test_a_url_httpx_cannot_read_is_an_alert_error():
    import httpx

    def handler(request):
        raise httpx.InvalidURL("bad")

    channel = WebhookChannel(
        {"NOTIFY_WEBHOOK_URL": HOOK_URL}, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(AlertError) as raised:
        channel.send(message(), [])
    assert raised.value.code == "error.alert_unreachable"
