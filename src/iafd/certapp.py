"""An Entra registration of the tool's own that signs in with a certificate, never a secret.

Two registrations use it, each separate from the sign-in one: the *mail only* registration
of the notifications (``alertchannels.MailApp``) and the optional app-only identity of the
automations (``apponly.AppIdentity``). The client id and the PEM file (the private key,
without a passphrase, and its certificate) come from the environment (``envsecrets``): the
file is read again only when it changes, and nothing of it is logged or returned.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from msal import ConfidentialClientApplication

from . import envsecrets
from .config import Settings

log = logging.getLogger("iafd.certapp")

MSAL_TIMEOUT = 30
DETAIL_LIMIT = 80
_KEY = re.compile(
    r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----.+?-----END (?:RSA |EC )?PRIVATE KEY-----",
    re.S,
)
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")

# The error a registration raises: ``error(code, detail)``.
ErrorFactory = Callable[[str, str], Exception]


@dataclass(frozen=True)
class _Credential:
    signature: tuple
    private_key: str
    certificate: str
    not_after: dt.datetime


def parse_pem(text: str) -> tuple[str, str, dt.datetime]:
    """The private key (PKCS#8 PEM), the certificate that goes with it, and its end.
    Raises ``ValueError`` with a short reason (never the content)."""
    found = _KEY.search(text)
    if not found:
        raise ValueError("no private key")
    try:
        key = serialization.load_pem_private_key(found.group(0).encode("ascii"), password=None)
        certificates = x509.load_pem_x509_certificates(text.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError) as exc:
        raise ValueError(type(exc).__name__) from exc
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
    raise ValueError("no certificate for the key")


class CertificateApp:
    """A registration named by two variables: its client id and its PEM file.

    ``codes`` gives the translation keys of its three errors: ``certificate`` (the file),
    ``not_configured`` (a variable is missing) and ``token`` (Entra refused)."""

    def __init__(
        self,
        settings: Settings,
        client_variable: str,
        file_variable: str,
        error: ErrorFactory,
        codes: Mapping[str, str],
        environ: Mapping[str, str] | None = None,
        label: str = "registration",
    ) -> None:
        self.settings = settings
        self.label = label  # how the log names it
        self.client_variable = client_variable
        self.file_variable = file_variable
        self.environ = environ
        self._error = error
        self._codes = dict(codes)
        self._lock = threading.Lock()
        self._credential: _Credential | None = None
        self._client: tuple[tuple, ConfidentialClientApplication] | None = None

    def _env(self, name: str) -> str:
        return envsecrets.read(name, self.environ)

    def client_id(self) -> str:
        return self._env(self.client_variable)

    def _path(self) -> str:
        return self._env(self.file_variable)

    def missing(self) -> list[str]:
        names = []
        if not self.settings.tenant_id:
            names.append("TENANT_ID")
        if not self.client_id():
            names.append(self.client_variable)
        if not self._path():
            names.append(self.file_variable)
        return names

    def _fail(self, kind: str, detail: str) -> Exception:
        return self._error(self._codes[kind], detail)

    def _load(self) -> _Credential:
        """The key and certificate, read again only when the file changed."""
        path = self._path()
        try:
            stat = Path(path).stat()
        except OSError as exc:
            raise self._fail("certificate", type(exc).__name__) from exc
        signature = (path, stat.st_mtime_ns, stat.st_size)
        with self._lock:
            if self._credential is not None and self._credential.signature == signature:
                return self._credential
        text = envsecrets.read_file(path)
        if not text:
            raise self._fail("certificate", "unreadable")
        try:
            private_key, certificate, not_after = parse_pem(text)
        except ValueError as exc:
            raise self._fail("certificate", str(exc)) from exc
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
        except Exception as exc:  # noqa: BLE001 - the error factory decides the class
            log.debug("%s: certificate not read (%s)", self.label, type(exc).__name__)
            return None

    def _msal(self, credential: _Credential) -> ConfidentialClientApplication:
        client_id = self.client_id()
        signature = (client_id, credential.signature)
        with self._lock:
            if self._client and self._client[0] == signature:
                return self._client[1]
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
            raise self._fail("token", type(exc).__name__) from exc
        with self._lock:
            self._client = (signature, client)
        return client

    def token(self, scope: str) -> str:
        """An app-only token for ``scope``; MSAL keeps it until it is about to end."""
        missing = self.missing()
        if missing:
            raise self._fail("not_configured", ", ".join(missing))
        client = self._msal(self._load())
        try:
            result = client.acquire_token_for_client(scopes=[scope])
        except Exception as exc:
            raise self._fail("token", type(exc).__name__) from exc
        token = result.get("access_token") if isinstance(result, dict) else None
        if token:
            return str(token)
        result = result if isinstance(result, dict) else {}
        codes = " ".join(str(code) for code in (result.get("error_codes") or [])[:3])
        text = _CONTROL.sub(" ", f"{result.get('error', 'no_token')} {codes}")
        detail = " ".join(text.split())[:DETAIL_LIMIT]
        # The description of Entra carries trace ids and sometimes more: not logged.
        log.warning("%s refused by Entra (%s)", self.label, detail)
        raise self._fail("token", detail)
