"""What the tool keeps about its automations, in ``config/automations.json``.

Shape::

    {"settings": {"daily_at": "06:40", "tz": "Europe/Paris"},
     "automations": {"<automation id>": {
         "enabled": true, "updated_by": "admin@contoso.com", "updated_at": "…",
         "last_done": 1764748800.0}},
     "runs": [{"automation": "…", "actor": "delegated:admin@contoso.com", "trigger": "sign_in",
               "started": "…", "ended": "…", "result": "done", "count": 0}, …],
     "scheduler": {"last_pass_day": "2026-12-03"},
     "app_only": {"paused": false, "by": "…", "at": "…"}}

An automation may carry ``"execution": "app"``: the timer then runs it with the tool's own
identity too (``apponly``), unless ``app_only`` is paused.

``last_done`` is when the automation last completed (seconds since the epoch): a container
restart no longer runs again a check done less than a day before. ``runs`` is newest first.
Nothing here is secret, and nothing is written to Intune.
"""

from __future__ import annotations

import functools
import logging
import re
import threading
import zoneinfo
from pathlib import Path

from . import win32record, winget
from .sources import SourceError, clean_languages
from .store import StoreError, _back_up, _load_json, _read_json, _write_json

log = logging.getLogger("iafd.automations")

RUNS_LIMIT = 200
# languages: the installer languages automated applications prefer, best first.
# winget_excluded: the winget applications the daily check leaves at their version.
DEFAULT_SETTINGS = {
    "daily_at": "06:40",
    "tz": "Europe/Paris",
    "languages": [],
    "winget_excluded": [],
}
BAD_SETTING = "error.automation_bad_setting"
_TIME = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d", re.ASCII)
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
TEXT_LIMIT = 200
# Who an automation acts as: a signed-in person, or also the tool itself (``apponly``).
EXECUTIONS = ("delegated", "app")


@functools.cache
def time_zones() -> frozenset[str]:
    """The time zones the tool knows (the page offers these and only these)."""
    return frozenset(zoneinfo.available_timezones())


def _clean_time(value: object) -> str:
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        raise StoreError(BAD_SETTING)
    return value


def _clean_tz(value: object) -> str:
    if not isinstance(value, str) or value not in time_zones():
        raise StoreError(BAD_SETTING)
    return value


def _clean_languages(value: object) -> list[str]:
    try:
        return list(clean_languages(value))
    except SourceError as exc:
        raise StoreError(BAD_SETTING) from exc


def _clean_ids(value: object) -> list[str]:
    """winget Ids, each once, at most 200 (the winget applications not kept up to date)."""
    if not isinstance(value, list) or len(value) > 200:
        raise StoreError(BAD_SETTING)
    found: list[str] = []
    for item in value:
        try:
            package = winget.package_id(item)
        except ValueError as exc:
            raise StoreError(BAD_SETTING) from exc
        if package.casefold() not in (known.casefold() for known in found):
            found.append(package)
    return found


_CLEANERS = {
    "daily_at": _clean_time,
    "tz": _clean_tz,
    "languages": _clean_languages,
    "winget_excluded": _clean_ids,
}


def _stored_settings(stored: object) -> tuple[dict, bool]:
    """The settings read from the file, defaults for what is missing or not valid; True
    when something stored was not valid (the file is then backed up)."""
    stored = stored if isinstance(stored, dict) else {}
    settings, lost = {}, False
    for key, default in DEFAULT_SETTINGS.items():
        if key not in stored:
            settings[key] = default
            continue
        try:
            settings[key] = _CLEANERS[key](stored[key])
        except StoreError:
            settings[key], lost = default, True
    return settings, lost


class AutomationStore:
    """Read-modify-write under one lock: the routes, the sign-in checks and the timer write."""

    def __init__(self, config_dir: Path) -> None:
        self.path = config_dir / "automations.json"
        self._lock = threading.Lock()

    def _read(self) -> dict:
        original = _load_json(self.path)  # as it is on disk, for the copy
        data = _read_json(self.path, "automations", "runs")
        data["settings"], lost = _stored_settings(data.get("settings"))
        scheduler = data.get("scheduler")
        if scheduler is not None and not isinstance(scheduler, dict):
            lost = True
        data["scheduler"] = scheduler if isinstance(scheduler, dict) else {}
        data.setdefault("runs", [])
        if lost and isinstance(original, dict):
            log.warning("%s: settings that are not valid are ignored", self.path.name)
            _back_up(self.path, original)
        return data

    def _write(self, data: dict) -> None:
        _write_json(self.path, data)

    # ------------------------------------------------------------------ settings

    def settings(self) -> dict:
        with self._lock:
            return dict(self._read()["settings"])

    def update_settings(self, changes: object, by: str, at: str) -> dict:
        """Validate every given key, merge them and return all the settings."""
        if not isinstance(changes, dict) or any(key not in _CLEANERS for key in changes):
            raise StoreError(BAD_SETTING)
        cleaned = {key: _CLEANERS[key](value) for key, value in changes.items()}
        with self._lock:
            data = self._read()
            data["settings"] = {**data["settings"], **cleaned}
            data["settings_by"] = {"by": str(by)[:TEXT_LIMIT], "at": str(at)[:40]}
            self._write(data)
            return dict(data["settings"])

    def set_winget_excluded(self, package_id: str, excluded: bool, by: str, at: str) -> list[str]:
        """Leave one winget application out of the daily update, or put it back; the
        others as they are now (two people changing two applications lose nothing)."""
        try:
            package = winget.package_id(package_id)
        except ValueError as exc:
            raise StoreError(BAD_SETTING) from exc
        with self._lock:
            data = self._read()
            current = data["settings"].get("winget_excluded", [])
            kept = [item for item in current if item.casefold() != package.casefold()]
            if excluded:
                kept.append(package)
            data["settings"] = {**data["settings"], "winget_excluded": _clean_ids(kept)}
            data["settings_by"] = {"by": str(by)[:TEXT_LIMIT], "at": str(at)[:40]}
            self._write(data)
            return list(data["settings"]["winget_excluded"])

    # ------------------------------------------------------------------ automations

    def record(self, automation_id: str) -> dict:
        with self._lock:
            return dict(self._read()["automations"].get(automation_id, {}))

    def is_enabled(self, automation_id: str) -> bool:
        """An automation never switched off is on."""
        return self.record(automation_id).get("enabled", True) is not False

    def set_enabled(self, automation_id: str, enabled: bool, by: str, at: str) -> None:
        with self._lock:
            data = self._read()
            record = data["automations"].setdefault(automation_id, {})
            record.update(
                {"enabled": bool(enabled), "updated_by": str(by)[:TEXT_LIMIT], "updated_at": at}
            )
            self._write(data)

    def execution(self, automation_id: str) -> str:
        """``app`` when the automation was switched to the tool's own identity; anything
        else, damaged included, is ``delegated``."""
        value = self.record(automation_id).get("execution")
        return "app" if value == "app" else "delegated"

    def set_execution(self, automation_id: str, execution: str, by: str, at: str) -> None:
        if execution not in EXECUTIONS:
            raise StoreError(BAD_SETTING)
        with self._lock:
            data = self._read()
            record = data["automations"].setdefault(automation_id, {})
            record.update(
                {
                    "execution": execution,
                    "execution_by": str(by)[:TEXT_LIMIT],
                    "execution_at": str(at)[:40],
                }
            )
            self._write(data)

    def app_only(self) -> dict:
        """Whether the tool's own identity is paused from the page. A pause that cannot be
        read counts as paused: a damaged file never lets the tool act alone."""
        with self._lock:
            stored = self._read().get("app_only")
        if stored is None:
            return {"paused": False, "by": "", "at": ""}
        stored = stored if isinstance(stored, dict) else {}
        paused = stored.get("paused")
        return {
            "paused": paused if isinstance(paused, bool) else True,
            "by": str(stored.get("by") or "")[:TEXT_LIMIT],
            "at": str(stored.get("at") or "")[:40],
        }

    def set_app_only_paused(self, paused: bool, by: str, at: str) -> None:
        with self._lock:
            data = self._read()
            data["app_only"] = {
                "paused": bool(paused),
                "by": str(by)[:TEXT_LIMIT],
                "at": str(at)[:40],
            }
            self._write(data)

    def last_done(self, automation_id: str) -> float | None:
        value = self.record(automation_id).get("last_done")
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        return float(value)

    def mark_done(self, automation_id: str, at: float) -> None:
        with self._lock:
            data = self._read()
            data["automations"].setdefault(automation_id, {})["last_done"] = float(at)
            self._write(data)

    # ------------------------------------------------------------------ Win32 applications

    def win32_records(self) -> dict[str, dict]:
        """The automated Win32 applications, by automation id; one that is not valid is
        left out (and the file backed up), never acted upon."""
        with self._lock:
            original = _load_json(self.path)
            data = self._read()
        found, lost = {}, False
        for automation_id, record in data["automations"].items():
            if not isinstance(record, dict) or "win32" not in record:
                continue
            try:
                if not win32record.is_id(automation_id):
                    raise SourceError(win32record.BAD)
                found[automation_id] = win32record.clean(record["win32"])
            except SourceError:
                lost = True
                log.warning("%s: the automation %s is not valid", self.path.name, automation_id)
        if lost and isinstance(original, dict):
            _back_up(self.path, original)
        return found

    def win32_record(self, automation_id: str) -> dict | None:
        return self.win32_records().get(automation_id)

    def save_win32(self, automation_id: str, record: dict, by: str, at: str) -> dict:
        """Check every field, then keep the record; returns it as kept."""
        if not win32record.is_id(automation_id):
            raise StoreError(win32record.BAD)
        try:
            cleaned = win32record.clean(record)
        except SourceError as exc:
            raise StoreError(win32record.BAD) from exc
        with self._lock:
            data = self._read()
            entry = data["automations"].setdefault(automation_id, {})
            entry["win32"] = cleaned
            entry.update({"updated_by": str(by)[:TEXT_LIMIT], "updated_at": str(at)[:40]})
            self._write(data)
        return cleaned

    def forget(self, automation_id: str) -> bool:
        """Drop an automation and its record; the history keeps its runs."""
        with self._lock:
            data = self._read()
            if data["automations"].pop(automation_id, None) is None:
                return False
            self._write(data)
            return True

    def update_win32(self, automation_id: str, change) -> dict | None:
        """Apply ``change(record) -> record`` under the lock: the timer and a sign-in may
        both work on one record. None when there is no such (valid) record."""
        with self._lock:
            data = self._read()
            entry = data["automations"].get(automation_id)
            if not isinstance(entry, dict) or "win32" not in entry:
                return None
            try:
                current = win32record.clean(entry["win32"])
                entry["win32"] = win32record.clean(change(current))
            except SourceError as exc:
                raise StoreError(win32record.BAD) from exc
            self._write(data)
            return entry["win32"]

    # ------------------------------------------------------------------ history

    def record_run(self, entry: dict) -> None:
        with self._lock:
            data = self._read()
            data["runs"] = [dict(entry), *data["runs"]][:RUNS_LIMIT]
            self._write(data)

    def runs(self, limit: int = 50) -> list[dict]:
        with self._lock:
            return [dict(entry) for entry in self._read()["runs"][: max(0, limit)]]

    # ------------------------------------------------------------------ timer

    def last_pass_day(self) -> str:
        with self._lock:
            day = self._read()["scheduler"].get("last_pass_day", "")
        return day if isinstance(day, str) and _DAY.fullmatch(day) else ""

    def last_pass_at(self) -> float | None:
        with self._lock:
            value = self._read()["scheduler"].get("last_pass_at")
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        return float(value)

    def mark_pass(self, day: str, at: float | None = None) -> None:
        """The local day of the pass, and when it ran (a change of time zone must not run
        a second pass a few hours after the first)."""
        if not _DAY.fullmatch(day):
            raise ValueError(day)
        with self._lock:
            data = self._read()
            data["scheduler"]["last_pass_day"] = day
            if at is not None:
                data["scheduler"]["last_pass_at"] = float(at)
            self._write(data)
