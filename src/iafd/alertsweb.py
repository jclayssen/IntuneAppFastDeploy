"""HTTP routes of the **Notifications** page (``#/automations/alerts``).

Every route proves an Intune role first (``intunerole``), reading included: the page shows
the recipients. Each channel is shown as configured or not, by the names of the
environment variables, never their values. A test goes to one channel at most once every
half minute and ten times an hour, so that nobody can flood a mailbox or a Teams channel
from the page with mail that comes from the organisation's own sender.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Request

from .alertchannels import AlertError
from .alerts import CHANNELS, Notifier
from .auth import Session
from .graph import Graph
from .intunerole import require_intune_role

log = logging.getLogger("iafd.alerts")

TEST_COOLDOWN = 30.0  # seconds between two tests of one channel
TESTS_PER_HOUR = 10  # tests of one channel in an hour, everyone together
HOUR = 3600.0
STATUS = {
    "error.alert_channel_unknown": 404,
    "error.alert_not_configured": 409,
    "error.alert_no_recipients": 409,
}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def register(
    app: FastAPI,
    current: Callable[[Request], Session],
    make_graph: Callable[[Session], Graph],
    notifier: Notifier,
    write_role: Callable[[Session, str], Session],
) -> None:
    tests: dict[str, deque[float]] = {}
    tests_lock = threading.Lock()

    def claim_test(channel: str) -> None:
        now = time.monotonic()
        with tests_lock:
            sent = tests.setdefault(channel, deque())
            while sent and now - sent[0] >= HOUR:
                sent.popleft()
            if sent and now - sent[-1] < TEST_COOLDOWN:
                raise HTTPException(429, {"code": "error.alert_too_soon", "detail": ""})
            if len(sent) >= TESTS_PER_HOUR:
                raise HTTPException(429, {"code": "error.alert_too_many_tests", "detail": ""})
            sent.append(now)

    def release_test(channel: str) -> None:
        with tests_lock:
            sent = tests.get(channel)
            if sent:
                sent.pop()

    @app.get("/api/alerts")
    def alerts(request: Request) -> dict:
        require_intune_role(current(request), make_graph, "apps")
        return notifier.describe()

    @app.put("/api/alerts")
    def alert_settings(request: Request, body: Any = Body(...)) -> dict:  # noqa: B008
        # The channels and events decide who hears of what the automations do with nobody
        # signed in: a write role, not only a read one.
        session = write_role(current(request), "apps")
        notifier.update_settings(body, session.login, _now_iso())
        # Who switched a channel off, or sent the alerts elsewhere, is worth a line.
        log.warning("Notification settings changed by %s", session.login)
        return notifier.describe()

    @app.post("/api/alerts/{channel}/test")
    def alert_test(request: Request, channel: str) -> dict:
        session = current(request)
        if channel not in CHANNELS:
            raise HTTPException(404, {"code": "error.alert_channel_unknown", "detail": ""})
        require_intune_role(session, make_graph, "apps")
        claim_test(channel)
        try:
            notifier.test(channel, session.login)
        except AlertError as exc:
            status = STATUS.get(exc.code, 502)
            if status != 502:
                release_test(channel)  # nothing was sent: fixing it and trying again is fine
            raise HTTPException(status, {"code": exc.code, "detail": exc.detail}) from exc
        log.info("Test notification sent on %s by %s", channel, session.login)
        return notifier.describe()
