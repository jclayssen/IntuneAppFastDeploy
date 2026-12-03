"""Fakes for the notification channels: an SMTP server, web hooks, a mail registration's
certificate. Nothing here leaves the test process."""

from __future__ import annotations

import datetime as dt
import json
import smtplib

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from iafd.alertchannels import Message


def message(**changes) -> Message:
    values = {
        "id": "d0c5e1a2-0000-4000-8000-000000000001",
        "event": "failed",
        "automation": "removal_sweep",
        "key": "2026-12-03",
        "subject": "IntuneAppFastDeploy: End of removal rules failed",
        "text": "The automation stopped on an error.",
        "link": "https://iafd.contoso.com/#/automations",
        "link_label": "Open IntuneAppFastDeploy",
        "at": "2026-12-03T06:41:00Z",
        "test": False,
        "values": {"automation": "End of removal rules"},
    }
    values.update(changes)
    return Message(**values)


def certificate_pem(days: float = 365, name: str = "iafd-mail") -> tuple[str, str]:
    """A private key and its self-signed certificate, both PEM, valid ``days`` from now."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=days))
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    ).decode("ascii")
    return key_pem, cert.public_bytes(serialization.Encoding.PEM).decode("ascii")


class FakeMsal:
    """Stands for ``msal.ConfidentialClientApplication``; records how it was built."""

    built: list[dict] = []

    def __init__(self, client_id, authority=None, client_credential=None, **kwargs):
        FakeMsal.built.append(
            {"client_id": client_id, "authority": authority, "credential": client_credential}
        )
        self.scopes: list[list[str]] = []

    def acquire_token_for_client(self, scopes):
        self.scopes.append(list(scopes))
        return {"access_token": f"token-for-{scopes[0]}"}


class SmtpServer:
    """A fake ``smtplib`` module: SMTP and SMTP_SSL record what a client does."""

    def __init__(self, fail_on: str = "", error: Exception | None = None) -> None:
        self.calls: list[tuple] = []
        self.sent: list = []
        self.fail_on = fail_on
        self.error = error
        server = self

        class Client:
            def __init__(self, host, port, timeout=None, context=None):
                server.calls.append(("connect", type(self).__name__, host, port))
                server._check("connect")

            def ehlo(self):
                server.calls.append(("ehlo",))

            def starttls(self, context=None):
                server.calls.append(("starttls", context is not None))
                server._check("starttls")

            def login(self, user, password):
                server.calls.append(("login", user, password))
                server._check("login")

            def auth(self, mechanism, authobject, initial_response_ok=True):
                server.calls.append(("auth", mechanism, authobject()))
                server._check("auth")

            def send_message(self, msg, from_addr=None, to_addrs=None):
                server.calls.append(("send", from_addr, list(to_addrs or [])))
                server._check("send")
                server.sent.append(msg)

            def quit(self):
                server.calls.append(("quit",))
                server._check("quit")

            def close(self):
                server.calls.append(("close",))

        class SMTP(Client):
            pass

        class SMTP_SSL(Client):  # noqa: N801 - the name smtplib gives it
            pass

        self.SMTP = SMTP
        self.SMTP_SSL = SMTP_SSL
        self.SMTPException = smtplib.SMTPException
        self.SMTPAuthenticationError = smtplib.SMTPAuthenticationError

    def _check(self, step: str) -> None:
        if self.fail_on == step:
            raise self.error or smtplib.SMTPException("boom")


class Hooks:
    """A transport answering every POST with ``status``, keeping the requests."""

    def __init__(self, status: int = 200, headers: dict | None = None) -> None:
        self.status = status
        self.headers = headers or {}
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, headers=self.headers, content=b"{}")

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def json(self, index: int = -1) -> dict:
        return json.loads(self.requests[index].content)
