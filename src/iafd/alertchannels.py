"""Where the tool's notifications go: SMTP, Microsoft Graph mail, Teams Workflows, a webhook.

Every channel takes its settings from the environment (``envsecrets``), at the moment it
sends, and says by name what is missing; nothing secret is kept in ``config/``, logged or
returned. Text in a message may come from Intune, a manifest or a release: each channel
escapes it the way its format needs (an e-mail header refuses line breaks, the HTML part is
escaped, a Teams card uses ``TextRun``, which never reads Markdown).

Mail needs no password with Office 365: a *mail only* Entra registration, with a
certificate and no Intune permission (``MailApp``), gets a token for SMTP (XOAUTH2, the
``SMTP.SendAsApp`` permission) or for Graph (``sendMail`` from one mailbox). Webhooks and
Teams go out over HTTPS only, without following a redirect, through the address guard of
the downloads (``NOTIFY_ALLOWED_NETWORKS`` lets a target on the local network through).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import html
import json
import logging
import re
import smtplib
import ssl
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from types import ModuleType
from typing import Protocol
from urllib.parse import quote, urlsplit

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from msal import ConfidentialClientApplication

from . import envsecrets
from .config import Settings
from .download import DownloadError, guarded_transport, parse_networks

log = logging.getLogger("iafd.alerts")

SMTP_SCOPE = "https://outlook.office365.com/.default"
TIMEOUT = 20.0  # seconds, for one message on one channel
MSAL_TIMEOUT = 30
URL_LIMIT = 2048
SUBJECT_LIMIT = 200
TEXT_LIMIT = 2000
_ADDRESS = re.compile(
    r"[A-Za-z0-9._+'-]{1,64}"
    r"@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}",
    re.ASCII,
)
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")
_KEY = re.compile(
    r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----.+?-----END (?:RSA |EC )?PRIVATE KEY-----",
    re.S,
)


class AlertError(Exception):
    """A notification that could not go out: a translation key, and a short detail that
    never holds a secret (an HTTP status, an error name)."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Message:
    id: str
    event: str
    automation: str
    key: str
    subject: str
    text: str
    link: str
    link_label: str
    at: str
    test: bool = False
    values: Mapping[str, str] = field(default_factory=dict)


class Channel(Protocol):
    id: str
    needs_recipients: bool

    def missing(self) -> list[str]: ...
    def details(self) -> dict: ...
    def send(self, message: Message, recipients: Sequence[str]) -> None: ...


def valid_address(text: object) -> bool:
    """A bare mail address (``it@contoso.com``): no name, no list, nothing to inject, and
    none of the old routing characters (``%``, ``!``, ``/``) the standard still allows."""
    return isinstance(text, str) and len(text) <= 254 and bool(_ADDRESS.fullmatch(text))


def one_line(text: object, limit: int) -> str:
    """Text for a header or a title: no control character, no line break."""
    return re.sub(r"\s+", " ", _CONTROL.sub(" ", str(text))).strip()[:limit]


def _https_url(value: str) -> str | None:
    """The URL if it is plain HTTPS to a host (no account in it), else None."""
    if not value or len(value) > URL_LIMIT or _CONTROL.search(value):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return None
    return value


def _env(environ: Mapping[str, str] | None, name: str) -> str:
    return envsecrets.read(name, environ)


# --------------------------------------------------------------------------- mail app


@dataclass(frozen=True)
class _Credential:
    signature: tuple
    private_key: str
    certificate: str
    not_after: dt.datetime


def _parse_pem(text: str) -> tuple[str, str, dt.datetime]:
    """The private key (PKCS#8 PEM), the certificate that goes with it, and its end."""
    found = _KEY.search(text)
    if not found:
        raise AlertError("error.alert_certificate", "no private key")
    try:
        key = serialization.load_pem_private_key(found.group(0).encode("ascii"), password=None)
        certificates = x509.load_pem_x509_certificates(text.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError) as exc:
        raise AlertError("error.alert_certificate", type(exc).__name__) from exc
    spki = serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    wanted = key.public_key().public_bytes(*spki)
    for certificate in certificates:
        if certificate.public_key().public_bytes(*spki) == wanted:
            private_pem = key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ).decode("ascii")
            public_pem = certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")
            return private_pem, public_pem, certificate.not_valid_after_utc
    raise AlertError("error.alert_certificate", "no certificate for the key")


class MailApp:
    """The *mail only* registration: ``MAIL_APP_CLIENT_ID`` and ``MAIL_APP_CERT_FILE`` (a
    PEM file holding the private key, without a passphrase, and its certificate), in the
    tenant of ``TENANT_ID``. It is never the sign-in registration."""

    def __init__(self, settings: Settings, environ: Mapping[str, str] | None = None) -> None:
        self.settings = settings
        self.environ = environ
        self._lock = threading.Lock()
        self._credential: _Credential | None = None
        self._client: tuple[tuple, ConfidentialClientApplication] | None = None

    def _client_id(self) -> str:
        return _env(self.environ, "MAIL_APP_CLIENT_ID")

    def _path(self) -> str:
        return _env(self.environ, "MAIL_APP_CERT_FILE")

    def missing(self) -> list[str]:
        names = []
        if not self.settings.tenant_id:
            names.append("TENANT_ID")
        if not self._client_id():
            names.append("MAIL_APP_CLIENT_ID")
        if not self._path():
            names.append("MAIL_APP_CERT_FILE")
        return names

    def _load(self) -> _Credential:
        """The key and certificate, read again only when the file changed."""
        path = self._path()
        try:
            stat = Path(path).stat()
        except OSError as exc:
            raise AlertError("error.alert_certificate", type(exc).__name__) from exc
        signature = (path, stat.st_mtime_ns, stat.st_size)
        with self._lock:
            if self._credential is not None and self._credential.signature == signature:
                return self._credential
        text = envsecrets.read_file(path, "MAIL_APP_CERT_FILE")
        if not text:
            raise AlertError("error.alert_certificate", "unreadable")
        private_key, certificate, not_after = _parse_pem(text)
        credential = _Credential(signature, private_key, certificate, not_after)
        with self._lock:
            self._credential = credential
        return credential

    def not_after(self) -> dt.datetime | None:
        """When the certificate ends, or None when it is not set or cannot be read."""
        if self.missing():
            return None
        try:
            return self._load().not_after
        except AlertError:
            return None

    def token(self, scope: str) -> str:
        missing = self.missing()
        if missing:
            raise AlertError("error.alert_not_configured", ", ".join(missing))
        credential = self._load()
        client_id = self._client_id()
        signature = (client_id, credential.signature)
        with self._lock:
            client = self._client[1] if self._client and self._client[0] == signature else None
        if client is None:
            authority = f"{self.settings.authority_host}/{self.settings.tenant_id}"
            try:
                # With the certificate and no thumbprint, MSAL signs with its SHA-256 one.
                client = ConfidentialClientApplication(
                    client_id,
                    authority=authority,
                    client_credential={
                        "private_key": credential.private_key,
                        "public_certificate": credential.certificate,
                    },
                    timeout=MSAL_TIMEOUT,
                )
            except Exception as exc:  # MSAL reaches Entra while it builds
                raise AlertError("error.alert_token", type(exc).__name__) from exc
            with self._lock:
                self._client = (signature, client)
        try:
            result = client.acquire_token_for_client(scopes=[scope])
        except Exception as exc:
            raise AlertError("error.alert_token", type(exc).__name__) from exc
        token = result.get("access_token") if isinstance(result, dict) else None
        if token:
            return str(token)
        result = result if isinstance(result, dict) else {}
        codes = " ".join(str(code) for code in (result.get("error_codes") or [])[:3])
        detail = one_line(f"{result.get('error', 'no_token')} {codes}", 80)
        # The description of Entra carries trace ids and sometimes more: not logged.
        log.warning("mail registration: no token (%s)", detail)
        raise AlertError("error.alert_token", detail)


# --------------------------------------------------------------------------- bodies


def _plain(message: Message) -> str:
    return f"{message.text}\n\n{message.link_label}: {message.link}\n"


def _html(message: Message) -> str:
    escape = html.escape
    return (
        "<html><body>"
        f"<p><strong>{escape(message.subject)}</strong></p>"
        f"<p>{escape(message.text)}</p>"
        f'<p><a href="{escape(message.link)}">{escape(message.link_label)}</a></p>'
        "</body></html>"
    )


# --------------------------------------------------------------------------- SMTP


class SmtpChannel:
    id = "smtp"
    needs_recipients = True

    def __init__(
        self,
        mail_app: MailApp,
        environ: Mapping[str, str] | None = None,
        smtp: ModuleType | object = smtplib,
    ) -> None:
        self.mail_app = mail_app
        self.environ = environ
        self.smtp = smtp

    def _settings(self) -> tuple[dict, list[str]]:
        get = lambda name: _env(self.environ, name)  # noqa: E731
        wrong: list[str] = []
        host = get("SMTP_HOST")
        if not host or _CONTROL.search(host) or len(host) > 253:
            wrong.append("SMTP_HOST")
        sender = get("SMTP_FROM")
        if not valid_address(sender):
            wrong.append("SMTP_FROM")
        security = (get("SMTP_SECURITY") or "starttls").lower()
        port_text = get("SMTP_PORT") or ("465" if security == "tls" else "587")
        digits = re.fullmatch(r"[0-9]{1,5}", port_text)
        port = int(port_text) if digits and 0 < int(port_text) < 65536 else 0
        if not port:
            wrong.append("SMTP_PORT")
        if security not in ("starttls", "tls"):
            wrong.append("SMTP_SECURITY")
        username = get("SMTP_USERNAME")
        auth = (get("SMTP_AUTH") or ("password" if username else "none")).lower()
        if auth not in ("none", "password", "oauth"):
            wrong.append("SMTP_AUTH")
        if auth in ("password", "oauth") and not username:
            wrong.append("SMTP_USERNAME")
        if auth == "password" and not get("SMTP_PASSWORD"):
            wrong.append("SMTP_PASSWORD")
        if auth == "oauth":
            wrong.extend(name for name in self.mail_app.missing() if name not in wrong)
        values = {
            "host": host,
            "port": port,
            "security": security,
            "auth": auth,
            "sender": sender,
            "username": username,
        }
        return values, wrong

    def missing(self) -> list[str]:
        return self._settings()[1]

    def details(self) -> dict:
        values, _ = self._settings()
        return {key: values[key] for key in ("host", "port", "security", "auth", "sender")}

    def send(self, message: Message, recipients: Sequence[str]) -> None:
        values, wrong = self._settings()
        if wrong:
            raise AlertError("error.alert_not_configured", ", ".join(wrong))
        mail = EmailMessage()
        mail["From"] = values["sender"]
        mail["To"] = ", ".join(recipients)
        mail["Subject"] = one_line(message.subject, SUBJECT_LIMIT)
        mail["Date"] = formatdate(usegmt=True)
        mail["Message-ID"] = make_msgid(domain=values["sender"].rsplit("@", 1)[1])
        mail["Auto-Submitted"] = "auto-generated"  # RFC 3834: no automatic reply to it
        mail["X-Auto-Response-Suppress"] = "All"  # the same for Exchange
        mail.set_content(_plain(message))
        mail.add_alternative(_html(message), subtype="html")
        token = None
        if values["auth"] == "oauth":
            token = self.mail_app.token(SMTP_SCOPE)
        try:
            self._deliver(values, token, mail, list(recipients))
        except AlertError:
            raise
        except smtplib.SMTPAuthenticationError as exc:
            raise AlertError("error.alert_smtp_auth", str(exc.smtp_code)) from exc
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused) as exc:
            raise AlertError("error.alert_smtp_refused", type(exc).__name__) from exc
        except (smtplib.SMTPNotSupportedError, ssl.SSLError, ssl.CertificateError) as exc:
            raise AlertError("error.alert_smtp_tls", type(exc).__name__) from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise AlertError("error.alert_smtp_failed", type(exc).__name__) from exc

    def _deliver(self, values: dict, token: str | None, mail: EmailMessage, to: list[str]) -> None:
        context = ssl.create_default_context()
        if values["security"] == "tls":
            client = self.smtp.SMTP_SSL(
                values["host"], values["port"], timeout=TIMEOUT, context=context
            )
        else:
            client = self.smtp.SMTP(values["host"], values["port"], timeout=TIMEOUT)
        try:
            if values["security"] == "starttls":
                client.ehlo()
                client.starttls(context=context)  # no TLS, no message: never in clear text
                client.ehlo()
            if values["auth"] == "password":
                client.login(values["username"], _env(self.environ, "SMTP_PASSWORD"))
            elif values["auth"] == "oauth":
                xoauth2 = f"user={values['username']}\x01auth=Bearer {token}\x01\x01"
                client.auth("XOAUTH2", lambda challenge=None: xoauth2, initial_response_ok=True)
            client.send_message(mail, from_addr=values["sender"], to_addrs=to)
        except BaseException:
            try:
                client.close()
            except Exception:  # noqa: S110 - closing after a failure; the first error counts
                pass
            raise
        # The message is with the server now: a server that hangs up on QUIT has still
        # taken it, and counting it as failed would send it again.
        try:
            client.quit()
        except (smtplib.SMTPException, OSError):
            client.close()


# --------------------------------------------------------------------------- HTTP


def _post(
    url: str,
    body: bytes,
    headers: Mapping[str, str],
    transport: httpx.BaseTransport,
) -> None:
    """POST without following a redirect and without reading the answer; 2xx or AlertError."""
    try:
        with (
            httpx.Client(
                transport=transport,
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(TIMEOUT),
            ) as client,
            client.stream("POST", url, content=body, headers=dict(headers)) as response,
        ):
            status = response.status_code
    except DownloadError as exc:
        raise AlertError("error.alert_blocked", "") from exc
    except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError) as exc:
        # The type only: the text of these errors may hold the URL, a credential itself.
        raise AlertError("error.alert_unreachable", type(exc).__name__) from exc
    if not 200 <= status < 300:
        raise AlertError("error.alert_http", str(status))


class _HttpChannel:
    """Shared by Teams and the webhook: an HTTPS URL from the environment, guarded."""

    url_name = ""

    def __init__(
        self,
        environ: Mapping[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.environ = environ
        self.transport = transport

    def _url(self) -> str | None:
        return _https_url(_env(self.environ, self.url_name))

    def _allowed(self) -> list | None:
        try:
            return parse_networks(_env(self.environ, "NOTIFY_ALLOWED_NETWORKS"))
        except ValueError:
            return None

    def missing(self) -> list[str]:
        wrong = [] if self._url() else [self.url_name]
        if self._allowed() is None:
            wrong.append("NOTIFY_ALLOWED_NETWORKS")
        return wrong

    def _host(self) -> str:
        url = self._url()
        return (urlsplit(url).hostname or "") if url else ""

    def _send(self, body: bytes, headers: Mapping[str, str]) -> None:
        wrong = self.missing()
        if wrong:
            raise AlertError("error.alert_not_configured", ", ".join(wrong))
        transport = self.transport or guarded_transport(self._allowed() or ())
        _post(self._url() or "", body, headers, transport)


class TeamsChannel(_HttpChannel):
    """A Teams *Workflows* webhook (Office 365 connectors are retired): an Adaptive Card
    in a ``message`` envelope."""

    id = "teams"
    needs_recipients = False
    url_name = "TEAMS_WORKFLOW_URL"

    def details(self) -> dict:
        return {"host": self._host()}

    def send(self, message: Message, recipients: Sequence[str]) -> None:
        def text(value: str, **style) -> dict:
            # TextRun shows its text as it is: no Markdown link or emphasis from a manifest.
            return {
                "type": "RichTextBlock",
                "inlines": [{"type": "TextRun", "text": value, **style}],
            }

        card = {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "type": "AdaptiveCard",
            "version": "1.4",
            "body": [
                text(one_line(message.subject, SUBJECT_LIMIT), weight="Bolder", size="Medium"),
                text(message.text[:TEXT_LIMIT]),
            ],
        }
        if message.link.startswith(("https://", "http://")):
            card["actions"] = [
                {"type": "Action.OpenUrl", "title": message.link_label, "url": message.link}
            ]
        envelope = {
            "type": "message",
            "attachments": [
                {
                    "contentType": "application/vnd.microsoft.card.adaptive",
                    "contentUrl": None,
                    "content": card,
                }
            ],
        }
        body = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
        self._send(body, {"Content-Type": "application/json"})


class WebhookChannel(_HttpChannel):
    """JSON to any HTTPS endpoint (n8n, Power Automate, a ticketing tool). With
    ``NOTIFY_WEBHOOK_SECRET``, ``X-IAFD-Signature`` is the HMAC-SHA256 of
    ``<X-IAFD-Timestamp>.<body>``: the receiver can check both origin and freshness."""

    id = "webhook"
    needs_recipients = False
    url_name = "NOTIFY_WEBHOOK_URL"

    def __init__(
        self,
        environ: Mapping[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        super().__init__(environ, transport)
        self.clock = clock

    def details(self) -> dict:
        return {
            "host": self._host(),
            "signed": envsecrets.is_set("NOTIFY_WEBHOOK_SECRET", self.environ),
        }

    def send(self, message: Message, recipients: Sequence[str]) -> None:
        payload = {
            "id": message.id,
            "event": message.event,
            "automation": message.automation,
            "key": message.key,
            "subject": message.subject,
            "text": message.text,
            "link": message.link,
            "at": message.at,
            "test": message.test,
            "values": dict(message.values),
        }
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        timestamp = str(int(self.clock()))
        headers = {
            "Content-Type": "application/json",
            "X-IAFD-Event": message.event,
            "X-IAFD-Delivery": message.id,
            "X-IAFD-Timestamp": timestamp,
        }
        secret = _env(self.environ, "NOTIFY_WEBHOOK_SECRET")
        if secret:
            signed = timestamp.encode("ascii") + b"." + body
            digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
            headers["X-IAFD-Signature"] = f"sha256={digest}"
        self._send(body, headers)


# --------------------------------------------------------------------------- Graph mail


class GraphMailChannel:
    """``sendMail`` from the mailbox ``GRAPH_MAIL_SENDER``, with the mail registration.

    Graph ``Mail.Send`` granted in Entra as an *Application* permission lets a registration
    send as any mailbox of the tenant: the README tells the tenant owner to grant it with
    Exchange *RBAC for Applications*, limited to that one mailbox, instead.
    """

    id = "graph_mail"
    needs_recipients = True

    def __init__(
        self,
        mail_app: MailApp,
        graph_url: str,
        environ: Mapping[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.mail_app = mail_app
        self.graph_url = graph_url.rstrip("/")
        self.environ = environ
        self.transport = transport

    def _sender(self) -> str:
        sender = _env(self.environ, "GRAPH_MAIL_SENDER")
        return sender if valid_address(sender) else ""

    def missing(self) -> list[str]:
        wrong = [] if self._sender() else ["GRAPH_MAIL_SENDER"]
        return wrong + self.mail_app.missing()

    def details(self) -> dict:
        return {"sender": self._sender()}

    def send(self, message: Message, recipients: Sequence[str]) -> None:
        wrong = self.missing()
        if wrong:
            raise AlertError("error.alert_not_configured", ", ".join(wrong))
        resource = "/".join(self.graph_url.split("/")[:3])
        token = self.mail_app.token(f"{resource}/.default")
        payload = {
            "message": {
                "subject": one_line(message.subject, SUBJECT_LIMIT),
                "body": {"contentType": "HTML", "content": _html(message)},
                "toRecipients": [{"emailAddress": {"address": address}} for address in recipients],
            }
        }
        url = f"{self.graph_url}/users/{quote(self._sender(), safe='')}/sendMail"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        _post(url, body, headers, self.transport or httpx.HTTPTransport())


def build(
    settings: Settings,
    environ: Mapping[str, str] | None = None,
    mail_app: MailApp | None = None,
) -> dict[str, Channel]:
    """Every channel, in the order the page shows them; the mail registration is shared by
    SMTP and Graph mail (and by the certificate check of the timer)."""
    mail_app = mail_app or MailApp(settings, environ)
    return {
        "smtp": SmtpChannel(mail_app, environ),
        "graph_mail": GraphMailChannel(mail_app, settings.graph_url, environ),
        "teams": TeamsChannel(environ),
        "webhook": WebhookChannel(environ),
    }
