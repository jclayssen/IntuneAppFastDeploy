"""The optional identity of the tool's own, for automations that act with no one signed in.

Off unless set up, and opt-in automation by automation. It is a registration of its own in
Entra (``APP_ONLY_CLIENT_ID``), never the sign-in one nor the mail one, that signs in with
a certificate (``APP_ONLY_CERT_FILE``, a PEM file mounted read-only), never a secret. Its
Application permissions, granted in Entra, are read from the ``roles`` of its token and
open the same sections as a person's delegated ones (``config.FEATURE_PERMISSIONS``).

What keeps it small:

- only the kinds in ``APP_KINDS`` may ever run as the tool: publishing the next version
  of an automated application to its pilot, promoting it, and raising the target of a
  winget application. The sweeps that end rules delete apps and groups: they wait for a
  person.
- a Graph built for it refuses every DELETE (``Graph.deletes_allowed``), whatever the code
  above it asks; older versions of an application are left for a publication made by a
  person.
- ``APP_ONLY_DISABLED`` in the environment cuts it at once, before Entra is even asked,
  whatever the Automations page says; the page has its own **Pause** too.
- its sessions exist only in the timer: they are in no table of the sign-in, so no
  cookie can ever name one.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import math
from collections.abc import Mapping

from . import envsecrets
from .auth import AuthError, Session
from .certapp import CertificateApp
from .config import Settings

log = logging.getLogger("iafd.apponly")

APP_KINDS = frozenset({"win32_apps", "winget_apps"})
CLIENT_VARIABLE = "APP_ONLY_CLIENT_ID"
FILE_VARIABLE = "APP_ONLY_CERT_FILE"
SWITCH_VARIABLE = "APP_ONLY_DISABLED"
_ON = frozenset({"1", "true", "yes", "on"})
ROLE_LIMIT = 200  # characters of one permission name
ROLES_LIMIT = 100  # permission names read from one token


class AppOnlyError(AuthError):
    """The tool's identity cannot act (cut, paused, refused): like a session that ended, a
    run stops there, not finished, and no alert is sent for it."""


def _roles(token: str) -> frozenset[str]:
    """The Application permissions a token carries. The token comes straight from Entra
    over TLS and is only read here to open sections, never trusted for anything else; one
    that cannot be read grants nothing."""
    parts = token.split(".")
    if len(parts) != 3:
        return frozenset()
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return frozenset()
    roles = claims.get("roles") if isinstance(claims, dict) else None
    if not isinstance(roles, list):
        return frozenset()
    return frozenset(
        role for role in roles[:ROLES_LIMIT] if isinstance(role, str) and len(role) <= ROLE_LIMIT
    )


class AppIdentity:
    def __init__(self, settings: Settings, environ: Mapping[str, str] | None = None) -> None:
        self.settings = settings
        self.environ = environ
        self.cert = CertificateApp(
            settings,
            CLIENT_VARIABLE,
            FILE_VARIABLE,
            AppOnlyError,
            {
                "certificate": "error.app_only_certificate",
                "not_configured": "error.app_only_not_configured",
                "token": "error.app_only_token",
            },
            environ,
            label="the tool's own identity",
        )

    def missing(self) -> list[str]:
        return self.cert.missing()

    def disabled(self) -> bool:
        return envsecrets.read(SWITCH_VARIABLE, self.environ).strip().casefold() in _ON

    def _same_registration(self) -> bool:
        """The sign-in and mail registrations are never this one: their consent is for
        other things, and a person's sign-in must never carry Application permissions."""
        own = self.cert.client_id().casefold()
        others = {
            self.settings.client_id.casefold(),
            envsecrets.read("MAIL_APP_CLIENT_ID", self.environ).casefold(),
        }
        return bool(own) and own in others

    def state(self) -> str:
        """``not_configured``, ``same_registration``, ``disabled`` or ``ready``."""
        if self.missing():
            return "not_configured"
        if self._same_registration():
            return "same_registration"
        if self.disabled():
            return "disabled"
        return "ready"

    def not_after(self):
        return self.cert.not_after()

    def _usable(self) -> None:
        state = self.state()
        if state != "ready":
            raise AppOnlyError(f"error.app_only_{state}", ", ".join(self.missing()))

    def token(self) -> str:
        """A Graph token of the identity; asked again (MSAL keeps it) at each request, so
        the switch in the environment stops a run between two requests."""
        self._usable()
        return self.cert.token(f"{self.settings.resource}/.default")

    def session(self, automation_id: str) -> Session:
        """A session for one run of one automation, held by the timer only."""
        self._usable()
        token = self.token()
        return Session(
            id=f"app:{automation_id}",
            user_id="",
            user_name=f"app:{automation_id}",
            login=f"app:{automation_id}",
            home_account_id="",
            expires=math.inf,
            permissions=_roles(token),
            access_token=token,
            kind="app",
        )

    def describe(self) -> dict:
        """What the Automations page shows: never the file, its path or the token."""
        ends = self.not_after()
        return {
            "state": self.state(),
            "missing": self.missing(),
            "client_id": self.cert.client_id()[:64],
            "not_after": ends.isoformat(timespec="seconds") if ends else None,
        }
