"""Proof, made with the person's own token, that they hold an Intune role.

A token carries the permissions consented for the app registration: every user of the
tenant who can sign in gets the same ones, whatever their Intune role. Intune checks its
roles only when Graph is called. A route that works before any such call (it writes a
local setting, or downloads and keeps an installer) first makes a small read of Intune
with the person's token, and refuses when Intune refuses that read.

Reading is not writing. A route that changes what the automations later do with nobody
signed in (their settings, what an automated application publishes, the groups saved for
an application, the Windows build thresholds) needs a **write proof** as well
(``require_write_role``): either the person is listed in ``AUTOMATION_ADMINS``, or, when
that list is empty, Intune's own answer about their roles (``getEffectivePermissions``,
which needs the optional delegated permission ``DeviceManagementRBAC.Read.All``) allows
every action of the domain. With neither, the write is refused: the tool cannot tell a
read-only role from a role that may publish and assign.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterable

from fastapi import HTTPException

from . import sessioncache
from .auth import AuthError, Session
from .config import missing_permissions
from .graph import Graph, GraphError

log = logging.getLogger("iafd.auth")

ROLE_TTL = 600  # seconds a read proof is kept in the session
# Seconds a write proof is kept: shorter, so that a role taken away stops writes sooner.
WRITE_TTL = 120
GUID_LENGTH = 36
# The read that proves a role, per domain: the smallest one the section's permissions allow.
PROOFS: dict[str, Callable[[Graph], object]] = {
    "apps": Graph.peek_apps,
    "windows_build": Graph.peek_compliance_policies,
}
# The section of ``config.FEATURE_PERMISSIONS`` whose permission lets the tool read the
# person's Intune roles; the permission itself, for the messages and the docs.
WRITE_FEATURE = "write_proof"
WRITE_PERMISSION = "DeviceManagementRBAC.Read.All"
# The Intune resource actions a person's roles must allow, per domain, before a local
# write the automations replay later. Spelled as Intune's role definitions are believed
# to spell them ("Polices" included); still to be checked on a real tenant against what
# getEffectivePermissions returns.
WRITE_ACTIONS: dict[str, tuple[str, ...]] = {
    "apps": (
        "Microsoft.Intune_MobileApps_Read",
        "Microsoft.Intune_MobileApps_Create",
        "Microsoft.Intune_MobileApps_Update",
        "Microsoft.Intune_MobileApps_Assign",
    ),
    "windows_build": (
        "Microsoft.Intune_DeviceCompliancePolices_Read",
        "Microsoft.Intune_DeviceCompliancePolices_Create",
        "Microsoft.Intune_DeviceCompliancePolices_Update",
        "Microsoft.Intune_DeviceCompliancePolices_Assign",
    ),
}


def _refused(code: str) -> HTTPException:
    return HTTPException(403, {"code": code, "detail": ""})


def require_intune_role(
    session: Session, make_graph: Callable[[Session], Graph], domain: str
) -> Session:
    """The session, once Intune let this person read ``domain`` in the last minutes.

    Intune answering 401 or 403 is refused as ``error.intune_role_required``. Any other
    failure is raised as it is: an unproven session never gets the work done.
    """
    read = PROOFS[domain]

    def prove() -> bool:
        graph = make_graph(session)
        try:
            read(graph)
        except GraphError as exc:
            if exc.status in (401, 403):
                raise _refused("error.intune_role_required") from exc
            raise
        finally:
            graph.close()
        return True

    # Only a read that went through is kept: a refusal is asked again next time.
    sessioncache.cached(session, f"intune_role:{domain}", False, prove, ROLE_TTL)
    return session


def holds_intune_role(
    session: Session, make_graph: Callable[[Session], Graph], domain: str
) -> bool:
    """``require_intune_role`` for work started without a request (a sign-in): True or
    False, never an HTTP error. A failure other than a refusal proves nothing either."""
    try:
        require_intune_role(session, make_graph, domain)
    except HTTPException:
        return False
    except (GraphError, AuthError) as exc:
        log.warning(
            "The Intune role of %s could not be read (%s)",
            session.login,
            getattr(exc, "code", type(exc).__name__),
        )
        return False
    return True


def is_listed(session: Session, admins: Iterable[str]) -> bool:
    """Whether ``AUTOMATION_ADMINS`` names this person. An entry that is a GUID is an Entra
    object id, matched against the ``oid`` of the sign-in (it never changes); any other
    entry is a sign-in name (it can be renamed), matched without case."""
    oid = _guid(session.user_id)
    login = session.login.casefold()
    for admin in admins:
        entry = admin.strip()
        as_id = _guid(entry)
        if as_id is not None:
            if oid is not None and as_id == oid:
                return True
        elif entry and entry.casefold() == login:
            return True
    return False


def _guid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if len(value) == GUID_LENGTH else None
    except ValueError:
        return None


def require_write_role(
    session: Session,
    make_graph: Callable[[Session], Graph],
    domain: str,
    admins: Iterable[str] = (),
) -> Session:
    """The session, once it proved both a read role and the right to write ``domain``.

    In order: the read proof (``error.intune_role_required``); then, when ``admins`` (the
    setting ``AUTOMATION_ADMINS``) is not empty, the person must be in it (``is_listed``);
    then, when the token carries ``DeviceManagementRBAC.Read.All``, Intune's effective
    permissions must allow every action of ``WRITE_ACTIONS[domain]``, for a listed person
    too (``error.write_role_required`` for both). With neither the list nor the permission,
    ``error.write_role_unproven``. A proof that went through is kept ``WRITE_TTL``.
    """
    actions = WRITE_ACTIONS[domain]
    require_intune_role(session, make_graph, domain)
    listed = [admin for admin in admins if admin.strip()]
    if listed and not is_listed(session, listed):
        raise _refused("error.write_role_required")
    if missing_permissions(WRITE_FEATURE, session.permissions):
        if listed:
            return session  # the list and the read proof decide
        raise _refused("error.write_role_unproven")

    def prove() -> bool:
        graph = make_graph(session)
        try:
            answer = graph.effective_permissions()
        except GraphError as exc:
            if exc.status in (401, 403):
                raise _refused("error.write_role_required") from exc
            raise
        finally:
            graph.close()
        if not allows_all(answer, actions):
            raise _refused("error.write_role_required")
        return True

    sessioncache.cached(session, f"write_role:{domain}", False, prove, WRITE_TTL)
    return session


def _matches(pattern: str, action: str) -> bool:
    """An action named as it is, or by a prefix ending in ``*`` (``*`` alone: all)."""
    pattern, action = pattern.casefold(), action.casefold()
    if pattern.endswith("*"):
        return action.startswith(pattern[:-1])
    return pattern == action


def _resource_actions(answer: object) -> tuple[list[str], list[str]]:
    """Every allowed and not-allowed action of an answer of getEffectivePermissions; an
    answer of another shape gives nothing, so it proves nothing."""
    allowed: list[str] = []
    denied: list[str] = []
    permissions = answer.get("value") if isinstance(answer, dict) else None
    for permission in permissions if isinstance(permissions, list) else []:
        groups = permission.get("resourceActions") if isinstance(permission, dict) else None
        for group in groups if isinstance(groups, list) else []:
            if not isinstance(group, dict):
                continue
            for key, into in (
                ("allowedResourceActions", allowed),
                ("notAllowedResourceActions", denied),
            ):
                names = group.get(key)
                if isinstance(names, list):
                    into.extend(name for name in names if isinstance(name, str) and name)
    return allowed, denied


def allows_all(answer: object, actions: Iterable[str]) -> bool:
    """Whether the roles allow every action and take none of them away."""
    allowed, denied = _resource_actions(answer)
    return all(
        any(_matches(name, action) for name in allowed)
        and not any(_matches(name, action) for name in denied)
        for action in actions
    )
