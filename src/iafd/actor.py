"""Who an automation acts as, and how its runs name it.

Today an automation acts only as the administrator who signed in (``delegated``): the
check started at their sign-in, or the **Run now** they clicked, uses their token. A
later phase adds an identity of the tool's own (``app``); the run history already says
which one acted.
"""

from __future__ import annotations

from dataclasses import dataclass

from .auth import Session

LOGIN_LIMIT = 200


@dataclass(frozen=True)
class Actor:
    kind: str  # "delegated" (a signed-in administrator) or "app"
    login: str
    permissions: frozenset[str]

    @classmethod
    def of_session(cls, session: Session) -> Actor:
        return cls("delegated", session.login[:LOGIN_LIMIT], session.permissions)

    def label(self) -> str:
        """How the run history names who acted: ``delegated:<login>`` or ``app:<name>``."""
        return f"{self.kind}:{self.login}"
