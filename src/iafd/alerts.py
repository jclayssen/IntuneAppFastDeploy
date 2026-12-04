"""The tool's own notifications: which event goes to which channel, once, in which language.

The settings live in ``config/alerts.json``::

    {"settings": {"language": "fr", "channels": {
         "smtp": {"enabled": true, "events": ["failed", "cert_expiring"],
                  "to": ["it@contoso.com"]},
         "graph_mail": {…}, "teams": {"enabled": true, "events": […], "to": []},
         "webhook": {…}}},
     "settings_by": {"by": "admin@contoso.com", "at": "…"},
     "sent": {"<fingerprint>": 1764748800.0},
     "results": {"teams": {"at": "…", "ok": true, "code": "", "detail": ""}}}

No credential is in it: each channel reads its own from the environment
(``alertchannels``). ``sent`` holds a hash of (channel, event, automation, key) for each
alert a channel took, so that a check failing every day says so once a day, and a
certificate ending soon is announced once at 30 days, once at 7, once when it has ended.
A channel that fails is tried again the next time the same alert comes.

Events so far: ``failed`` (an automation stopped on an error) and ``cert_expiring`` (the
certificate of the mail registration). Later automations add theirs.
"""

from __future__ import annotations

import datetime as dt
import functools
import hashlib
import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import envsecrets
from .alertchannels import AlertError, Channel, Message, one_line, valid_address
from .store import StoreError, _back_up, _load_json, _read_json, _write_json

log = logging.getLogger("iafd.alerts")

# The events of the automated applications come after those of every automation.
EVENTS = (
    "failed",
    "cert_expiring",
    "new_version",
    "needs_info",
    "blocked",
    "published",
    "promoted",
)
CHANNELS = ("smtp", "graph_mail", "teams", "webhook")
MAIL_CHANNELS = ("smtp", "graph_mail")
MAX_RECIPIENTS = 20
SENT_LIMIT = 1000
VALUE_LIMIT = 200
CERTIFICATE_WARNINGS = (30, 7, 0)  # days before the end; 0 once it has ended
BAD_SETTING = "error.alert_bad_setting"
DEFAULT_ROUTE = "#/automations"
LOCALES = Path(__file__).parent / "locales"
_ROUTE = re.compile(r"#/[a-z0-9_/-]{0,100}", re.ASCII)
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


@functools.cache
def languages() -> frozenset[str]:
    return frozenset(path.stem for path in LOCALES.glob("*.json"))


@functools.cache
def _texts(language: str) -> dict[str, str]:
    if language not in languages():
        return {}
    return json.loads((LOCALES / f"{language}.json").read_text(encoding="utf-8"))


def translate(language: str, key: str, values: Mapping[str, str] | None = None) -> str:
    template = _texts(language).get(key) or _texts("en").get(key) or key
    values = values or {}
    return _PLACEHOLDER.sub(lambda found: values.get(found.group(1), found.group(0)), template)


@dataclass(frozen=True)
class Alert:
    """``key`` tells two alerts of one event and automation apart: a day, a version, a
    certificate's end."""

    event: str
    key: str
    automation: str = ""
    label_key: str = ""  # the automation's name, translated in the message
    values: Mapping[str, str] = field(default_factory=dict)
    route: str = DEFAULT_ROUTE  # where the link of the message opens the tool


def _iso(at: float) -> str:
    return (
        dt.datetime.fromtimestamp(at, dt.UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    )


def compose(
    alert: Alert, language: str, public_url: str, now: float, test: bool = False
) -> Message:
    values = {name: one_line(value, VALUE_LIMIT) for name, value in alert.values.items()}
    if alert.label_key:
        values["automation"] = one_line(translate(language, alert.label_key), VALUE_LIMIT)
    if values.get("reason"):
        # A reason code of an automated application, said in words.
        values["reason"] = translate(language, f"alerts.reason_{values['reason']}", values)
    route = alert.route if _ROUTE.fullmatch(alert.route) else DEFAULT_ROUTE
    return Message(
        id=str(uuid.uuid4()),
        event=alert.event,
        automation=alert.automation,
        key=alert.key,
        subject=translate(language, f"alerts.subject_{alert.event}", values),
        text=translate(language, f"alerts.text_{alert.event}", values),
        link=f"{public_url.rstrip('/')}/{route}",
        link_label=translate(language, "alerts.open"),
        at=_iso(now),
        test=test,
        values=values,
    )


# --------------------------------------------------------------------------- store


def _default_channel() -> dict:
    return {"enabled": False, "events": list(EVENTS), "to": []}


def _clean_events(value: object) -> list[str]:
    if not isinstance(value, list) or any(event not in EVENTS for event in value):
        raise StoreError(BAD_SETTING)
    return [event for event in EVENTS if event in value]


def _clean_recipients(value: object) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_RECIPIENTS:
        raise StoreError(BAD_SETTING)
    kept: dict[str, str] = {}
    for item in value:
        address = item.strip() if isinstance(item, str) else ""
        if not valid_address(address):
            raise StoreError(BAD_SETTING)
        kept.setdefault(address.casefold(), address)
    return list(kept.values())


def _clean_channel(channel: str, changes: object, current: dict) -> dict:
    allowed = {"enabled", "events", "to"} if channel in MAIL_CHANNELS else {"enabled", "events"}
    if not isinstance(changes, dict) or not set(changes) <= allowed:
        raise StoreError(BAD_SETTING)
    cleaned = dict(current)
    if "enabled" in changes:
        if not isinstance(changes["enabled"], bool):
            raise StoreError(BAD_SETTING)
        cleaned["enabled"] = changes["enabled"]
    if "events" in changes:
        cleaned["events"] = _clean_events(changes["events"])
    if "to" in changes:
        cleaned["to"] = _clean_recipients(changes["to"])
    return cleaned


def _stored_channel(channel: str, stored: object) -> tuple[dict, bool]:
    """A channel as read from the file: what is not valid is left out, not the channel.

    An address a later version refuses, or an event it no longer has, must not switch a
    channel off without a word; True when something was left out (the file is backed up).
    """
    if not isinstance(stored, dict):
        return _default_channel(), True
    lost = not set(stored) <= {"enabled", "events", "to"}
    enabled = stored.get("enabled", False)
    if not isinstance(enabled, bool):
        enabled, lost = False, True
    events = stored.get("events", list(EVENTS))
    if not isinstance(events, list):
        events, lost = list(EVENTS), True
    lost = lost or not set(events) <= set(EVENTS)
    found = stored.get("to", [])
    if not isinstance(found, list) or (found and channel not in MAIL_CHANNELS):
        found, lost = [], True
    kept: dict[str, str] = {}
    for item in found:
        if valid_address(item) and len(kept) < MAX_RECIPIENTS:
            kept.setdefault(item.casefold(), item)
        else:
            lost = True
    channel_settings = {
        "enabled": enabled,
        "events": [event for event in EVENTS if event in events],
        "to": list(kept.values()),
    }
    return channel_settings, lost


class AlertStore:
    """Read-modify-write under one lock: the page, the checks and the timer write."""

    def __init__(self, config_dir: Path, default_language: str = "en") -> None:
        self.path = config_dir / "alerts.json"
        self.default_language = default_language if default_language in languages() else "en"
        self._lock = threading.Lock()

    def _read(self) -> dict:
        original = _load_json(self.path)
        data = _read_json(self.path, "results")
        settings, lost = self._stored_settings(data.get("settings"))
        data["settings"] = settings
        for key in ("sent", "settings_by"):
            if not isinstance(data.get(key), dict):
                lost = lost or key in data
                data[key] = {}
        sent = {
            name: at
            for name, at in data["sent"].items()
            if isinstance(at, int | float) and not isinstance(at, bool)
        }
        lost = lost or len(sent) != len(data["sent"])
        data["sent"] = sent
        if lost and isinstance(original, dict):
            log.warning("%s: settings that are not valid are ignored", self.path.name)
            _back_up(self.path, original)
        return data

    def _stored_settings(self, stored: object) -> tuple[dict, bool]:
        stored = stored if isinstance(stored, dict) else {}
        lost = False
        language = stored.get("language", self.default_language)
        if language not in languages():
            language, lost = self.default_language, True
        found = stored.get("channels") if isinstance(stored.get("channels"), dict) else {}
        channels = {}
        for channel in CHANNELS:
            if channel not in found:
                channels[channel] = _default_channel()
                continue
            channels[channel], dropped = _stored_channel(channel, found[channel])
            lost = lost or dropped
        return {"language": language, "channels": channels}, lost

    def settings(self) -> dict:
        with self._lock:
            return self._read()["settings"]

    def settings_by(self) -> dict:
        with self._lock:
            return dict(self._read()["settings_by"])

    def update_settings(self, changes: object, by: str, at: str) -> dict:
        if not isinstance(changes, dict) or not set(changes) <= {"language", "channels"}:
            raise StoreError(BAD_SETTING)
        language = changes.get("language")
        if "language" in changes and language not in languages():
            raise StoreError(BAD_SETTING)
        channel_changes = changes.get("channels", {})
        if not isinstance(channel_changes, dict) or not set(channel_changes) <= set(CHANNELS):
            raise StoreError(BAD_SETTING)
        with self._lock:
            data = self._read()
            settings = data["settings"]
            channels = {
                name: _clean_channel(name, channel_changes[name], settings["channels"][name])
                if name in channel_changes
                else settings["channels"][name]
                for name in CHANNELS
            }
            data["settings"] = {
                "language": language if "language" in changes else settings["language"],
                "channels": channels,
            }
            data["settings_by"] = {"by": str(by)[:VALUE_LIMIT], "at": str(at)[:40]}
            _write_json(self.path, data)
            return data["settings"]

    def was_sent(self, fingerprint: str) -> bool:
        with self._lock:
            return fingerprint in self._read()["sent"]

    def mark_sent(self, fingerprint: str, at: float) -> None:
        with self._lock:
            data = self._read()
            data["sent"][fingerprint] = float(at)
            newest = sorted(data["sent"].items(), key=lambda item: item[1], reverse=True)
            data["sent"] = dict(newest[:SENT_LIMIT])
            _write_json(self.path, data)

    def record_result(self, channel: str, result: dict) -> None:
        with self._lock:
            data = self._read()
            data["results"][channel] = dict(result)
            _write_json(self.path, data)

    def results(self) -> dict:
        with self._lock:
            return {
                name: dict(result)
                for name, result in self._read()["results"].items()
                if name in CHANNELS and isinstance(result, dict)
            }


# --------------------------------------------------------------------------- notifier


def fingerprint(channel: str, alert: Alert) -> str:
    text = "\x00".join((channel, alert.event, alert.automation, alert.key))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


Certificates = Callable[[], Iterable[tuple[str, "dt.datetime | None"]]]


class Notifier:
    def __init__(
        self,
        store: AlertStore,
        channels: Mapping[str, Channel],
        public_url: str,
        certificates: Certificates | None = None,
        clock: Callable[[], float] = time.time,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self.store = store
        self.channels = dict(channels)
        self.public_url = public_url
        self.certificates = certificates or (lambda: [])
        self.clock = clock
        self.environ = environ
        # Alerts being sent, by fingerprint: the same alert raised twice at once goes out
        # once, and a slow channel holds back no other alert.
        self._inflight: set[str] = set()
        self._inflight_lock = threading.Lock()

    # ------------------------------------------------------------------ recipients

    def allowed_domains(self) -> frozenset[str]:
        """``NOTIFY_ALLOWED_DOMAINS``: the only mail domains alerts may go to; empty: any."""
        text = envsecrets.read("NOTIFY_ALLOWED_DOMAINS", self.environ)
        return frozenset(part.strip().casefold() for part in text.split(",") if part.strip())

    def _recipients(self, addresses: list[str]) -> list[str]:
        domains = self.allowed_domains()
        if not domains:
            return list(addresses)
        kept = [address for address in addresses if address.rsplit("@", 1)[1].casefold() in domains]
        if len(kept) != len(addresses):
            log.warning("alerts: recipients outside NOTIFY_ALLOWED_DOMAINS are left out")
        return kept

    def update_settings(self, changes: object, by: str, at: str) -> dict:
        """Save the settings of the page, and tell the channels that were on: switching the
        alerts off, or sending them elsewhere, is never silent."""
        domains = self.allowed_domains()
        if domains and isinstance(changes, dict) and isinstance(changes.get("channels"), dict):
            for channel in changes["channels"].values():
                found = channel.get("to") if isinstance(channel, dict) else None
                for address in found if isinstance(found, list) else []:
                    if not isinstance(address, str) or "@" not in address:
                        continue  # the store refuses it with its own key
                    if address.strip().rsplit("@", 1)[1].casefold() not in domains:
                        raise StoreError("error.alert_domain_not_allowed")
        before = self.store.settings()
        saved = self.store.update_settings(changes, by, at)
        if saved["channels"] != before["channels"]:
            self._announce_change(before, by)
        return saved

    def _announce_change(self, before: dict, by: str) -> None:
        now = self.clock()
        alert = Alert(
            "settings_changed",
            str(uuid.uuid4()),
            values={"who": by, "time": _iso(now)[:16].replace("T", " ") + " UTC"},
            route="#/automations/alerts",
        )
        message = compose(alert, before["language"], self.public_url, now)
        for name, channel in self.channels.items():
            wanted = before["channels"].get(name, _default_channel())
            if not wanted["enabled"] or channel.missing():
                continue
            recipients = self._recipients(wanted["to"]) if channel.needs_recipients else []
            if channel.needs_recipients and not recipients:
                continue
            self._deliver(name, channel, message, recipients, now)

    # ------------------------------------------------------------------ alerts

    def emit(self, alert: Alert) -> dict[str, str]:
        """Send an alert to every channel that wants it; never raises. Returns what
        happened per channel considered: sent, already, failed, not_configured,
        no_recipients."""
        try:
            return self._emit(alert)
        except Exception:
            log.exception("alerts: the %s alert could not be handled", alert.event)
            return {}

    def _claim(self, mark: str) -> bool:
        with self._inflight_lock:
            if mark in self._inflight:
                return False
            self._inflight.add(mark)
            return True

    def _release(self, mark: str) -> None:
        with self._inflight_lock:
            self._inflight.discard(mark)

    def _was_sent(self, mark: str) -> bool:
        try:
            return self.store.was_sent(mark)
        except StoreError as exc:
            # Sent twice rather than lost: the alert may be the only word of a failure.
            log.warning("alerts: what was sent cannot be read (%s)", exc)
            return False

    def _mark_sent(self, mark: str, now: float) -> None:
        try:
            self.store.mark_sent(mark, now)
        except StoreError as exc:
            log.warning("alerts: an alert sent is not recorded (%s)", exc)

    def _emit(self, alert: Alert) -> dict[str, str]:
        try:
            settings = self.store.settings()
        except StoreError as exc:
            log.warning("alerts: settings unreadable (%s), the %s alert is lost", exc, alert.event)
            return {}
        now = self.clock()
        message = compose(alert, settings["language"], self.public_url, now)
        outcome: dict[str, str] = {}
        for name, channel in self.channels.items():
            wanted = settings["channels"].get(name, _default_channel())
            if not wanted["enabled"] or alert.event not in wanted["events"]:
                continue
            if channel.missing():
                outcome[name] = "not_configured"
                continue
            recipients = self._recipients(wanted["to"]) if channel.needs_recipients else []
            if channel.needs_recipients and not recipients:
                outcome[name] = "no_recipients"
                continue
            outcome[name] = self._once(name, channel, alert, message, recipients, now)
        return outcome

    def _once(
        self,
        name: str,
        channel: Channel,
        alert: Alert,
        message: Message,
        recipients: list[str],
        now: float,
    ) -> str:
        mark = fingerprint(name, alert)
        if not self._claim(mark):
            return "already"  # being sent right now
        try:
            if self._was_sent(mark):
                return "already"
            if not self._deliver(name, channel, message, recipients, now):
                return "failed"
            self._mark_sent(mark, now)
            return "sent"
        finally:
            self._release(mark)

    def _deliver(
        self, name: str, channel: Channel, message: Message, to: list[str], now: float
    ) -> bool:
        try:
            channel.send(message, to)
        except AlertError as exc:
            log.warning("alerts: %s did not take the %s alert (%s)", name, message.event, exc)
            self._record(name, now, False, exc.code, exc.detail)
            return False
        except Exception:
            log.exception("alerts: %s failed on the %s alert", name, message.event)
            self._record(name, now, False, "error.alert_failed", "")
            return False
        self._record(name, now, True, "", "")
        return True

    def _record(self, name: str, now: float, ok: bool, code: str, detail: str) -> None:
        result = {"at": _iso(now), "ok": ok, "code": code, "detail": one_line(detail, 80)}
        try:
            self.store.record_result(name, result)
        except StoreError as exc:
            log.warning("alerts: the result of %s is not recorded (%s)", name, exc)

    def test(self, channel_id: str, by: str) -> None:
        """Send a test message to one channel, on or off; AlertError when it fails."""
        channel = self.channels.get(channel_id)
        if channel is None:
            raise AlertError("error.alert_channel_unknown")
        missing = channel.missing()
        if missing:
            raise AlertError("error.alert_not_configured", ", ".join(missing))
        settings = self.store.settings()
        wanted = settings["channels"].get(channel_id, _default_channel())
        recipients = self._recipients(wanted["to"]) if channel.needs_recipients else []
        if channel.needs_recipients and not recipients:
            raise AlertError("error.alert_no_recipients")
        now = self.clock()
        alert = Alert("test", str(uuid.uuid4()), values={"who": by}, route="#/automations/alerts")
        message = compose(alert, settings["language"], self.public_url, now, test=True)
        try:
            channel.send(message, recipients)
        except AlertError as exc:
            self._record(channel_id, now, False, exc.code, exc.detail)
            raise
        except Exception as exc:
            log.exception("alerts: %s failed on a test", channel_id)
            self._record(channel_id, now, False, "error.alert_failed", "")
            raise AlertError("error.alert_failed") from exc
        self._record(channel_id, now, True, "", "")

    def describe(self) -> dict:
        settings = self.store.settings()
        results = self.store.results()
        rows = []
        for name, channel in self.channels.items():
            missing = channel.missing()
            wanted = settings["channels"].get(name, _default_channel())
            rows.append(
                {
                    "id": name,
                    "configured": not missing,
                    "missing": missing,
                    "details": channel.details() if not missing else {},
                    "needs_recipients": channel.needs_recipients,
                    "enabled": wanted["enabled"],
                    "events": wanted["events"],
                    "to": wanted["to"],
                    "last": results.get(name),
                }
            )
        return {
            "language": settings["language"],
            "languages": sorted(languages()),
            "events": list(EVENTS),
            "channels": rows,
            "settings_by": self.store.settings_by(),
        }

    def check_expiry(self, now: float) -> None:
        """Announce a certificate that ends within 30 days, again at 7, and once ended."""
        try:
            found = list(self.certificates())
        except Exception:
            log.exception("alerts: the certificates could not be read")
            return
        for name, ends in found:
            if ends is None:
                continue
            days = (ends.timestamp() - now) / 86400
            reached = [limit for limit in CERTIFICATE_WARNINGS if days <= limit]
            if not reached:
                continue
            date = ends.strftime("%Y-%m-%d")
            self.emit(
                Alert(
                    "cert_expiring",
                    f"{name}:{date}:{min(reached)}",
                    values={"name": name, "date": date, "days": str(max(0, int(days)))},
                    route="#/automations/alerts",
                )
            )
