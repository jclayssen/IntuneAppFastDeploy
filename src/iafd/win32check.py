"""The daily check of an automated Win32 application: no token, no Graph call.

The timer runs it. It reads the source, and for a newer version that is old enough it
downloads the installer, checks it against what the source announced and what was
pinned, reads it, and fills the form. It ends in one state, kept in the record, and
says so once per version (``new_version``, ``needs_info`` or ``blocked``). The download
is deleted: the publication, at the next sign-in, downloads it again and must find the
same SHA-256.

The guards, in order:

- **no downgrade**: a version older than the one published is blocked;
- **age**: a release younger than ``min_release_age_hours`` waits (a fixed link counts
  from the first time the tool saw that version);
- **hash**: a file whose SHA-256 differs from the source's is blocked; a source that
  gives none needs a person's confirmation;
- **signer**: another subject than the pinned one is blocked; the same subject with
  another key (a renewed certificate) needs a confirmation. ``signature.signer`` reads
  the signer but verifies nothing: this guard only goes as far as the hash and the host;
- **host**: a download from another host than the pinned one needs a confirmation.
"""

from __future__ import annotations

import logging
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from . import win32form, win32record, winget
from .alerts import Alert
from .automationstore import AutomationStore
from .download import DownloadResult
from .signature import Signer
from .sources import Release, SourceError, check_hash

log = logging.getLogger("iafd.automations")

HOUR = 3600
BLOCKING = ("signer_changed", "hash_mismatch", "downgrade", "unsupported_type")


@dataclass
class CheckTools:
    """What the check reaches outside, given by the caller (tests give fakes)."""

    resolve: Callable[[dict, tuple[str, ...]], Release]
    fetch: Callable[[str, Path], DownloadResult]
    analyze: Callable[[DownloadResult], dict]
    signer: Callable[[Path, str], Signer | None]
    work_dir: Path
    clock: Callable[[], float] = time.time
    notify: Callable[[Alert], object] | None = None
    default_languages: Callable[[], tuple[str, ...]] = field(default=lambda: ())


def _epoch(iso: str) -> float | None:
    if not iso:
        return None
    try:
        moment = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


def _state(record: dict, status: str, pending: dict | None, error: str = "") -> dict:
    return {**record["state"], "status": status, "pending": pending, "last_error": error}


def _same(kept: dict, state: dict) -> bool:
    """Whether the state kept is the one this check computed (the store cleans it)."""
    pending, wanted = kept["pending"] or {}, state["pending"] or {}
    return kept["status"] == state["status"] and pending.get("version") == wanted.get("version")


def _pending(version: str, **fields) -> dict:
    base = {
        "version": version,
        "sha256": "",
        "url": "",
        "host": "",
        "released_at": "",
        "first_seen": "",
        "signer": None,
        "missing": [],
        "reason": "",
    }
    return {**base, **fields}


class Win32Check:
    def __init__(self, store: AutomationStore, tools: CheckTools) -> None:
        self.store = store
        self.tools = tools

    def run_all(self) -> None:
        """Check every automated application that is on; one failing stops no other."""
        for automation_id in self.store.win32_records():
            if not self.store.is_enabled(automation_id):
                continue
            try:
                self.check(automation_id)
            except Exception:
                log.exception("The check of the automation %s stopped", automation_id)

    def check(self, automation_id: str) -> str | None:
        """Check one application; the status it ends in, or None when it is left alone
        (in its pilot phase, or gone)."""
        record = self.store.win32_record(automation_id)
        if record is None or record["state"]["status"] == "pilot":
            return None
        state, alert = self._evaluate(automation_id, record)

        def change(current: dict) -> dict:
            # A publication at a sign-in may have moved the record on meanwhile.
            if current["known"] != record["known"] or current["app_id"] != record["app_id"]:
                return current
            return {**current, "state": state}

        kept = self.store.update_win32(automation_id, change)
        if kept is None or not _same(kept["state"], state):
            return None
        if alert is not None and self.tools.notify is not None:
            self.tools.notify(alert)
        return state["status"]

    # ------------------------------------------------------------------ evaluation

    def _evaluate(self, automation_id: str, record: dict) -> tuple[dict, Alert | None]:
        languages = record["languages"]
        if languages is None:
            languages = list(self.tools.default_languages())
        try:
            release = self.tools.resolve(record["source"], tuple(languages))
        except SourceError as exc:
            if exc.code == "error.source_unsupported_type":
                return self._blocked(automation_id, record, "", "unsupported_type")
            return _state(record, "error", record["state"]["pending"], exc.code), None
        version = release.version
        known = record["known"]["version"]
        compared = self._compare(automation_id, record, version, known)
        if compared is not None:
            return compared
        pending = record["state"]["pending"]
        same = pending is not None and version and pending["version"] == version
        if same and record["state"]["status"] in ("ready", "needs_info", "blocked"):
            return record["state"], None  # prepared already
        if not version:
            # A fixed link: its version is only known once the file is read.
            return self._prepare(automation_id, record, release)
        waiting = self._waiting(record, version, release)
        if waiting is not None:
            return waiting, None
        return self._prepare(automation_id, record, release)

    def _first_seen(self, record: dict, version: str) -> str:
        pending = record["state"]["pending"]
        if pending is not None and pending["version"] == version and pending["first_seen"]:
            return pending["first_seen"]
        return win32record.now_iso(self.tools.clock())

    def _waiting(self, record: dict, version: str, release: Release) -> dict | None:
        """The state of a release younger than the guard allows, or None."""
        now = self.tools.clock()
        first_seen = self._first_seen(record, version)
        seen = _epoch(first_seen) or now
        released = _epoch(release.released_at)
        if released is None or release.source != "github":
            # A manifest's ReleaseDate is written by whoever submits it: never trusted alone.
            released = seen if released is None else max(released, seen)
        if now - released >= record["guards"]["min_release_age_hours"] * HOUR:
            return None
        waiting = _pending(
            version, url=release.url, released_at=release.released_at, first_seen=first_seen
        )
        return _state(record, "waiting_age", waiting)

    def _compare(
        self, automation_id: str, record: dict, version: str, known: str
    ) -> tuple[dict, Alert | None] | None:
        if not version or not known:
            return None
        order = winget.compare_versions(version, known)
        if order == 0:
            return _state(record, "ok", None), None
        if order < 0:
            return self._blocked(automation_id, record, version, "downgrade")
        return None

    def _blocked(
        self, automation_id: str, record: dict, version: str, reason: str
    ) -> tuple[dict, Alert]:
        state = _state(record, "blocked", _pending(version, reason=reason))
        return state, self._alert("blocked", automation_id, record, version, reason)

    def _alert(
        self, event: str, automation_id: str, record: dict, version: str, reason: str = ""
    ) -> Alert:
        return Alert(
            event,
            f"{version}:{reason}" if reason else version,
            automation=automation_id,
            values={
                "name": record["name"],
                "version": version,
                "known": record["known"]["version"],
                "reason": reason,
            },
            route=f"#/automations/{automation_id}",
        )

    def _prepare(
        self, automation_id: str, record: dict, release: Release
    ) -> tuple[dict, Alert | None]:
        folder = self.tools.work_dir / f"automation-{automation_id}"
        shutil.rmtree(folder, ignore_errors=True)
        try:
            return self._read(automation_id, record, release, folder)
        except Exception as exc:  # noqa: BLE001 - analysers raise their own; kept in the state
            code = getattr(exc, "code", "")
            if not isinstance(code, str) or not code.startswith("error."):
                code = "error.source_unreadable"
                log.warning(
                    "automation %s: installer not read (%s)", automation_id, type(exc).__name__
                )
            if code == "error.source_hash_mismatch":
                return self._blocked(automation_id, record, release.version, "hash_mismatch")
            return _state(record, "error", record["state"]["pending"], code), None
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _read(
        self, automation_id: str, record: dict, release: Release, folder: Path
    ) -> tuple[dict, Alert | None]:
        result = self.tools.fetch(release.url, folder)
        check_hash(release, result.sha256)
        analysis = self.tools.analyze(result)
        version = release.version or str(analysis.get("version") or "")
        compared = self._compare(automation_id, record, version, record["known"]["version"])
        if compared is not None:
            return compared
        if not release.version:
            pending = record["state"]["pending"]
            if pending is not None and pending["version"] == version and pending["sha256"]:
                if record["state"]["status"] in ("ready", "needs_info", "blocked"):
                    return record["state"], None  # prepared already
            waiting = self._waiting(record, version, release)
            if waiting is not None:
                return waiting, None
        first_seen = self._first_seen(record, version)
        host = (urlsplit(result.source or release.url).hostname or "").casefold()
        signer = self.tools.signer(result.path, analysis.get("kind", ""))
        reason = self._reason(record, release, host, signer)
        if reason in BLOCKING:
            return self._blocked(automation_id, record, version, reason)
        existing = record["snapshot"]
        form = win32form.build(
            analysis, existing, release.hints, record["overrides"], version=version
        )
        missing = win32form.missing(form, analysis, existing)
        pending = _pending(
            version,
            sha256=result.sha256.casefold(),
            url=release.url,
            host=host,
            released_at=release.released_at,
            first_seen=first_seen,
            signer=None if signer is None else _signer(signer),
            missing=missing,
            reason=reason or ("missing_fields" if missing else ""),
        )
        if pending["reason"]:
            state = _state(record, "needs_info", pending)
            alert = self._alert("needs_info", automation_id, record, version, pending["reason"])
            return state, alert
        return _state(record, "ready", pending), self._alert(
            "new_version", automation_id, record, version
        )

    @staticmethod
    def _reason(record: dict, release: Release, host: str, signer: Signer | None) -> str:
        pinned = record["pinned"]
        if pinned["signer"] is not None:
            if signer is None or signer.subject != pinned["signer"]["subject"]:
                return "signer_changed"
            if signer.spki_sha256 != pinned["signer"]["spki_sha256"]:
                return "signer_renewed"
        if not record["app_id"]:
            return "first_publication"
        if pinned["host"] and host != pinned["host"]:
            return "host_changed"
        if not release.hash_known:
            return "hash_unknown"
        return ""


def _signer(signer: Signer) -> dict:
    return {"subject": signer.subject[:1000], "spki_sha256": signer.spki_sha256}
