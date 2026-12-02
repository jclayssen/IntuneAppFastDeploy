"""Proof, made with the person's own token, that they hold an Intune role.

A token carries the permissions consented for the app registration: every user of the
tenant who can sign in gets the same ones, whatever their Intune role. Intune checks its
roles only when Graph is called. A route that works before any such call (it writes a
local setting, or downloads and keeps an installer) first makes a small read of Intune
with the person's token, and refuses when Intune refuses that read.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import HTTPException

from . import sessioncache
from .auth import Session
from .graph import Graph, GraphError

ROLE_TTL = 600  # seconds a proof is kept in the session
# The read that proves a role, per domain: the smallest one the section's permissions allow.
PROOFS: dict[str, Callable[[Graph], object]] = {
    "apps": Graph.peek_apps,
    "windows_build": Graph.peek_compliance_policies,
}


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
                raise HTTPException(
                    403, {"code": "error.intune_role_required", "detail": ""}
                ) from exc
            raise
        finally:
            graph.close()
        return True

    # Only a read that went through is kept: a refusal is asked again next time.
    sessioncache.cached(session, f"intune_role:{domain}", False, prove, ROLE_TTL)
    return session
