"""Sign-in with Microsoft Entra ID (authorization code flow with PKCE).

Each administrator signs in with their own account. Tokens stay in the memory
of the container: nothing is written to disk and a restart signs everyone out.
"""

from __future__ import annotations

import ipaddress
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field

import msal

from .config import BASE_PERMISSION, Settings, is_granted

COOKIE = "iafd_session"
FLOW_COOKIE = "iafd_login_flow"
LOGIN_TTL = 600
# Sign-ins started and not finished yet. /auth/login is public: beyond this, the oldest
# ones are forgotten, so that a flood of requests cannot fill the memory.
MAX_PENDING_LOGINS = 500
# Sign-ins one public address (an IPv6 /64) may have started and not finished: past
# it, its own oldest are forgotten first, so that it cannot push out the sign-in someone
# else is finishing. Not for a private address: behind a reverse proxy every request
# comes from it, and only the total applies, as before.
MAX_PENDING_PER_SOURCE = 20
# Seconds MSAL waits for each answer of Entra.
MSAL_TIMEOUT = 30
TOKEN_MARGIN = 300  # a token this close to its end is renewed before being used
_NOT_PERMISSIONS = {"openid", "profile", "offline_access", "email", ".default"}


log = logging.getLogger("iafd.auth")


def granted_permissions(scope: object, resource: str) -> frozenset[str]:
    """The Graph permissions a token carries, from the ``scope`` of the answer.

    Entra writes them with or without the resource in front, among the sign-in scopes.
    A name given for another resource is not a permission of Microsoft Graph.
    """
    parts = scope if isinstance(scope, (list, tuple, set, frozenset)) else str(scope or "").split()
    prefix = f"{resource}/".casefold()
    names = set()
    for part in map(str, parts):
        if part.casefold().startswith(prefix):
            part = part[len(prefix) :]
        if part and "/" not in part and part.casefold() not in _NOT_PERMISSIONS:
            names.add(part)
    return frozenset(names)


class AuthError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass
class Session:
    id: str
    user_id: str
    user_name: str
    login: str
    home_account_id: str
    expires: float
    data: dict = field(default_factory=dict)
    # What the Entra app registration grants this person, read from the token answers.
    permissions: frozenset[str] = frozenset()
    access_token: str = ""
    token_expires: float = 0.0
    # "delegated" (a person signed in) or "app" (the tool's own identity, timer only).
    kind: str = "delegated"


class Auth:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        # Guards the sessions and the sign-ins in progress. Never held while Entra
        # answers: one slow answer would hold every request of every person.
        self._lock = threading.RLock()
        self._client_lock = threading.Lock()
        self._client: msal.ClientApplication | None = None
        # state -> (expires, flow, browser binding, source address, what the cap counts)
        self._flows: dict[str, tuple[float, dict, str | None, str, str]] = {}
        self._sessions: dict[str, Session] = {}
        # One per account: two requests of one person renew its token once.
        self._renewing: dict[str, threading.Lock] = {}

    @property
    def redirect_uri(self) -> str:
        return f"{self.settings.public_url}/auth/callback"

    def _app(self) -> msal.ClientApplication:
        client = self._client
        if client is not None:
            return client
        # Building it may reach Entra: under a lock of its own, not the sessions' one.
        with self._client_lock:
            if self._client is None:
                authority = f"{self.settings.authority_host}/{self.settings.tenant_id}"
                if self.settings.client_secret:
                    self._client = msal.ConfidentialClientApplication(
                        self.settings.client_id,
                        client_credential=self.settings.client_secret,
                        authority=authority,
                        timeout=MSAL_TIMEOUT,
                    )
                else:
                    self._client = msal.PublicClientApplication(
                        self.settings.client_id, authority=authority, timeout=MSAL_TIMEOUT
                    )
            return self._client

    def begin_login(self, browser_binding: str | None = None, source: str = "") -> str:
        """Return the Microsoft sign-in URL to send the browser to.

        ``source``: the address the request came from (see MAX_PENDING_PER_SOURCE).
        """
        if not self.settings.configured:
            raise AuthError("error.not_configured")
        try:
            flow = self._app().initiate_auth_code_flow(
                self.settings.scopes, redirect_uri=self.redirect_uri, prompt="select_account"
            )
        except Exception as exc:  # noqa: BLE001 - wrong tenant id, no network, ...
            raise AuthError("error.login_unreachable", type(exc).__name__) from exc
        if "auth_uri" not in flow:
            raise AuthError("error.login_failed", str(flow.get("error_description", "")))
        with self._lock:
            now = time.time()
            self._flows = {k: v for k, v in self._flows.items() if v[0] > now}
            key = _source_key(source)
            if key:
                # Dicts keep insertion order: the first ones are the oldest.
                mine = [state for state, entry in self._flows.items() if entry[4] == key]
                for state in mine[: max(0, len(mine) - MAX_PENDING_PER_SOURCE + 1)]:
                    del self._flows[state]
            while len(self._flows) >= MAX_PENDING_LOGINS:
                del self._flows[next(iter(self._flows))]
            self._flows[flow["state"]] = (now + LOGIN_TTL, flow, browser_binding, source, key)
        return flow["auth_uri"]

    def finish_login(self, query: dict[str, str], browser_binding: str | None = None) -> Session:
        with self._lock:
            state = query.get("state", "")
            entry = self._flows.get(state)
            if entry is None or entry[0] < time.time():
                self._flows.pop(state, None)
                raise AuthError("error.login_expired")
            if entry[2] is not None and not secrets.compare_digest(entry[2], browser_binding or ""):
                raise AuthError("error.login_expired")
            self._flows.pop(state)
        # Entra answers outside the lock.
        try:
            result = self._app().acquire_token_by_auth_code_flow(entry[1], query)
        except Exception as exc:  # noqa: BLE001 - state mismatch, no network, ...
            raise AuthError("error.login_failed", type(exc).__name__) from exc
        if "access_token" not in result:
            raise AuthError("error.login_failed", str(result.get("error_description", "")))
        claims = result.get("id_token_claims") or {}
        try:
            session = self._new_session(result, claims)
        except AuthError:
            # Refused: the refresh token MSAL just cached for this person goes too.
            self._drop_account(str(claims.get("oid") or ""))
            raise
        with self._lock:
            self._sweep()
            self._sessions[session.id] = session
        return session

    def _new_session(self, result: dict, claims: dict) -> Session:
        """The session of a sign-in Entra accepted, or AuthError when the tool refuses it."""
        if not claims.get("oid"):
            # Jobs and sessions belong to this identifier: never share an empty one.
            raise AuthError("error.login_failed", "no object id")
        login = str(claims.get("preferred_username", "")).lower()
        allowed = self.settings.allowed_users
        if allowed and login not in allowed:
            raise AuthError("error.user_not_allowed", login)
        permissions = granted_permissions(result.get("scope"), self.settings.resource)
        # Without it every screen would fail: say so now. An answer that lists no
        # permission at all is not judged.
        if permissions and not is_granted(BASE_PERMISSION, permissions):
            raise AuthError("error.base_permission_missing", BASE_PERMISSION)
        if not permissions:
            log.warning("The sign-in answer lists no permission: every optional section is locked")
        home_account_id = ""
        for account in self._app().get_accounts():
            if account.get("local_account_id") == claims.get("oid"):
                home_account_id = account.get("home_account_id", "")
        return Session(
            id=secrets.token_urlsafe(32),
            user_id=str(claims.get("oid", "")),
            user_name=str(claims.get("name") or login),
            login=login,
            home_account_id=home_account_id,
            expires=time.time() + self.settings.session_hours * 3600,
            permissions=permissions,
            access_token=result["access_token"],
            token_expires=time.time() + _lifetime(result),
        )

    def _drop_account(self, oid: str) -> None:
        """Remove from MSAL's cache the account of ``oid`` unless a session still uses it.

        Takes the lock itself; MSAL lists its accounts outside it.
        """
        if not oid or self._client is None:
            return
        accounts = [
            item for item in self._client.get_accounts() if item.get("local_account_id") == oid
        ]
        with self._lock:
            for account in accounts:
                home = account.get("home_account_id")
                if not any(item.home_account_id == home for item in self._sessions.values()):
                    self._client.remove_account(account)

    def session(self, session_id: str | None) -> Session | None:
        with self._lock:
            self._sweep()
            return self._sessions.get(session_id) if session_id else None

    def logout(self, session_id: str | None) -> None:
        with self._lock:
            session = self._sessions.get(session_id or "")
            if session:
                self._forget(session)

    def _sweep(self) -> None:
        """Forget every session that ran out, used again or not."""
        now = time.time()
        for session in [item for item in self._sessions.values() if item.expires < now]:
            self._forget(session)

    def _forget(self, session: Session) -> None:
        """End a session and drop its tokens, the refresh token in MSAL's cache included.

        The account stays in the cache while another session of the same person lives.
        """
        self._sessions.pop(session.id, None)
        # Whoever still holds this session cannot use its token any more.
        session.access_token, session.token_expires = "", 0.0
        shared = bool(session.home_account_id) and any(
            item.home_account_id == session.home_account_id for item in self._sessions.values()
        )
        if not shared:
            self._renewing.pop(session.home_account_id or session.id, None)
        if self._client is None or not session.home_account_id or shared:
            return
        for account in self._client.get_accounts():
            if account.get("home_account_id") == session.home_account_id:
                self._client.remove_account(account)

    def token(self, session: Session) -> str:
        """A valid Graph token for this session, refreshed when needed.

        Only for a session still signed in: one that ended gets nothing, even when the
        same person's account is still in MSAL's cache for another session.
        """
        with self._lock:
            valid = self._valid_token(session)
            if valid:
                return valid
            renewing = self._renewing.setdefault(
                session.home_account_id or session.id, threading.Lock()
            )
        with renewing:
            with self._lock:
                valid = self._valid_token(session)  # renewed meanwhile by another request
                if valid:
                    return valid
            # MSAL lists its accounts and Entra answers outside the lock of the sessions.
            account = next(
                (
                    item
                    for item in self._app().get_accounts()
                    if item.get("home_account_id") == session.home_account_id
                ),
                None,
            )
            result = (
                self._app().acquire_token_silent(self.settings.scopes, account=account)
                if account
                else None
            )
            return self._renewed(session, result)

    def _valid_token(self, session: Session) -> str:
        """The token of a session still signed in while it is good, '' when it must be
        renewed; AuthError when the session ended. Called with the lock held."""
        if self._sessions.get(session.id) is not session:
            session.access_token, session.token_expires = "", 0.0
            raise AuthError("error.session_expired")
        if session.access_token and session.token_expires - TOKEN_MARGIN > time.time():
            return session.access_token
        return ""

    def _renewed(self, session: Session, result: dict | None) -> str:
        with self._lock:
            signed_out = self._sessions.get(session.id) is not session
        if signed_out:
            # Signed out while Entra answered: MSAL has just cached the renewed tokens of
            # an account the sign-out removed. They go again.
            self._drop_account(session.user_id)
            raise AuthError("error.session_expired")
        with self._lock:
            if self._sessions.get(session.id) is not session:
                raise AuthError("error.session_expired")
            if not result or "access_token" not in result:
                self._forget(session)
                raise AuthError("error.session_expired")
            session.access_token = result["access_token"]
            session.token_expires = time.time() + _lifetime(result)
            # A renewed token carries what was granted since; a cached one says nothing.
            session.permissions = (
                granted_permissions(result.get("scope"), self.settings.resource)
                or session.permissions
            )
            return session.access_token


def _source_key(source: str) -> str:
    """What the cap per address counts: a public IPv4, or the /64 network of a public IPv6
    (one subscriber has a whole /64). '' for anything else, which only the total limits."""
    try:
        address = ipaddress.ip_address(source)
    except ValueError:
        return ""
    if not address.is_global:
        return ""
    if address.version == 6:
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


def _lifetime(result: dict) -> float:
    try:
        return max(float(result.get("expires_in") or 0), 0.0)
    except (TypeError, ValueError):
        return 0.0
