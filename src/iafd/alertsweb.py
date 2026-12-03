"""HTTP routes of the **Notifications** page (``#/automations/alerts``).

Reading the page needs only a session: it shows each channel as configured or not, by the
names of the environment variables, never their values. Changing the settings and sending
a test first prove an Intune role (``intunerole``), like the other settings of the
automations; a test goes to one channel at most once every half minute, so that nobody
can flood a mailbox or a Teams channel from the page.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import Body, FastAPI, HTTPException, Request

from .alertchannels import AlertError
from .alerts import CHANNELS, Notifier
from .auth import Session
from .graph import Graph
from .intunerole import require_intune_role

log = logging.getLogger("iafd.alerts")

TEST_COOLDOWN = 30.0  # seconds between two tests of one channel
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
) -> None:
    last_tests: dict[str, float] = {}
    tests_lock = threading.Lock()

    def claim_test(channel: str) -> None:
        now = time.monotonic()
        with tests_lock:
            last = last_tests.get(channel)
            if last is not None and now - last < TEST_COOLDOWN:
                raise HTTPException(429, {"code": "error.alert_too_soon", "detail": ""})
            last_tests[channel] = now

    def release_test(channel: str) -> None:
        with tests_lock:
            last_tests.pop(channel, None)

    @app.get("/api/alerts")
    def alerts(request: Request) -> dict:
        current(request)
        return notifier.describe()

    @app.put("/api/alerts")
    def alert_settings(request: Request, body: dict = Body(...)) -> dict:  # noqa: B008
        session = require_intune_role(current(request), make_graph, "apps")
        notifier.store.update_settings(body, session.login, _now_iso())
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
