"""Pilot / production groups per application, kept in a local JSON file.

The file lives in the configuration folder mounted next to ``docker-compose.yml``
(``config/rollout.json``). Nothing is written to Intune or sent anywhere else.

Shape::

    {"apps": {"<intune app id>": {
        "name": "7-Zip",
        "pilot": {"intent": "required", "targets": [{"type": "group", "id": "...", "name": "..."}]},
        "prod":  {"intent": "required", "targets": [{"type": "allDevices"}]},
        "notifications": "showAll",
        "saved_by": "admin@contoso.com", "saved_at": "2026-12-02T10:00:00Z"
    }}}

``notifications`` is what the people on the devices see when Intune installs the
application through an assignment made by this tool: ``showAll`` (the default),
``showReboot`` (restarts only) or ``hideAll``.

``saved_by`` and ``saved_at`` say who last saved the groups from the application page
and when: another administrator may assign them later.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import stat
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger("iafd.store")

TARGET_TYPES = ("group", "allDevices", "allUsers")
INTENTS = ("required", "available")
NOTIFICATIONS = ("showAll", "showReboot", "hideAll")  # win32LobAppNotification
DEFAULT_NOTIFICATIONS = "showAll"
NAME_LIMIT = 200  # the application name kept with its groups, as the page shows it
_GUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


class StoreError(ValueError):
    pass


# --------------------------------------------------------------------------- files


def _load_json(path: Path) -> object:
    """The content of a store file, or None without a file."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as exc:
        raise StoreError("error.config_unreadable") from exc


def _read_json(path: Path, key: str, list_key: str | None = None) -> dict:
    """A store file whose ``key`` maps identifiers to objects, and whose ``list_key`` (if
    any) lists objects; ``{key: {}}`` without a file.

    A file not in the shape the tool writes is unreadable, and left as it is. An entry that
    is not an object (a file edited by hand) is ignored with a warning, so that it cannot
    break every page that lists the others; the file is copied first (``_back_up``), since
    its next write leaves that entry out.
    """
    data = _load_json(path)
    if data is None:
        return {key: {}}
    if not isinstance(data, dict):
        raise StoreError("error.config_unreadable")
    original = dict(data)  # what a copy keeps, as it was
    if not isinstance(data.setdefault(key, {}), dict):
        raise StoreError("error.config_unreadable")
    entries = data.get(list_key, []) if list_key else []
    if not isinstance(entries, list):
        raise StoreError("error.config_unreadable")
    kept = {name: entry for name, entry in data[key].items() if isinstance(entry, dict)}
    listed = [entry for entry in entries if isinstance(entry, dict)]
    dropped = len(data[key]) - len(kept) + len(entries) - len(listed)
    if dropped:
        log.warning("%s: %d entries are not objects and are ignored", path.name, dropped)
        _back_up(path, original)
    data[key] = kept
    if list_key and list_key in data:
        data[list_key] = listed
    return data


def _back_up(path: Path, original: dict) -> None:
    """Copy a store file to ``<name>.bak`` beside it before a write leaves part of it out.

    Written once for a given content (reads until the next write find it there already);
    a later file that loses something else replaces it.
    A copy that cannot be written stops the read, so that no write loses anything unseen.
    """
    backup = path.with_name(path.name + ".bak")
    try:
        if json.loads(backup.read_text(encoding="utf-8")) == original:
            return
    except (OSError, ValueError):
        pass  # no copy yet, or not this one
    _write_json(backup, original)
    log.warning("%s: the file as it was is kept in %s", path.name, backup.name)


def _write_json(path: Path, data: dict) -> None:
    """Replace a store file in one step; every store writes through here.

    The content goes to a temporary file of its own in the same folder (two writes never
    share one, and nothing left at a fixed name gets in the way), is flushed to the disk,
    then renamed over the store: a crash leaves the old file or the new one, never part of
    one. A replaced file keeps its permissions where the folder keeps any (``_copy_mode``);
    a new one is readable by its owner only.
    """
    try:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp")
        except OSError as exc:
            raise StoreError("error.config_not_writable") from exc
        tmp = Path(name)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
                file.flush()
                os.fsync(file.fileno())
            _copy_mode(path, tmp)
            os.replace(tmp, path)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise
    except OSError as exc:
        raise StoreError("error.config_not_writable") from exc


def _copy_mode(path: Path, tmp: Path) -> None:
    """Give the new file the permissions of the one it replaces, when the folder keeps
    any: a bind mount from CIFS, 9p or vboxsf refuses chmod, and a save must not fail
    for that."""
    try:
        tmp.chmod(stat.S_IMODE(path.stat().st_mode))
    except FileNotFoundError:
        pass  # a new file: it keeps the owner-only mode of mkstemp
    except OSError as exc:
        log.debug("%s: permissions not copied (%s)", path.name, exc)


# --------------------------------------------------------------------------- groups


def clean_stage(stage: dict | None) -> dict:
    """Validate one stage (pilot or production) coming from the UI."""
    stage = stage or {}
    if not isinstance(stage, dict):
        raise StoreError("error.bad_target")
    intent = stage.get("intent", "required")
    if intent not in INTENTS:
        raise StoreError("error.bad_intent")
    given = stage.get("targets") or []
    if not isinstance(given, list):
        raise StoreError("error.bad_target")
    targets: list[dict] = []
    seen: set[str] = set()
    for target in given:
        kind = target.get("type") if isinstance(target, dict) else None
        if kind not in TARGET_TYPES:
            raise StoreError("error.bad_target")
        if kind == "group":
            group_id = str(target.get("id", "")).strip().lower()
            if not _GUID.fullmatch(group_id):
                raise StoreError("error.bad_group_id")
            key = group_id
            cleaned = {"type": "group", "id": group_id, "name": str(target.get("name", ""))[:200]}
        else:
            key = kind
            cleaned = {"type": kind}
        if key not in seen:
            seen.add(key)
            targets.append(cleaned)
    return {"intent": intent, "targets": targets}


def clean_notifications(value: object) -> str | None:
    """Validate a notification setting coming from the UI; None means "not given"."""
    if value in (None, ""):
        return None
    if value not in NOTIFICATIONS:
        raise StoreError("error.bad_notifications")
    return str(value)


THEMES = ("light", "dark")


class PreferencesStore:
    """What each person chose in the interface (the theme), in ``config/preferences.json``.

    Keyed by the Entra object id of the account, so a choice follows the person
    from one browser to another. Shape: ``{"users": {"<oid>": {"theme": "dark"}}}``.
    """

    def __init__(self, config_dir: Path) -> None:
        self.path = config_dir / "preferences.json"
        self._lock = threading.Lock()

    def _read(self) -> dict:
        return _read_json(self.path, "users")

    def _write(self, data: dict) -> None:
        _write_json(self.path, data)

    def get(self, user_id: str) -> dict:
        with self._lock:
            record = self._read()["users"].get(user_id) or {}
        theme = record.get("theme")
        return {"theme": theme} if theme in THEMES else {}

    def set_theme(self, user_id: str, theme: object) -> dict:
        if theme not in THEMES:
            raise StoreError("error.bad_theme")
        if not user_id:
            raise StoreError("error.sign_in_required")
        with self._lock:
            data = self._read()
            data["users"][user_id] = {**(data["users"].get(user_id) or {}), "theme": theme}
            self._write(data)
        return {"theme": theme}


HISTORY_LIMIT = 200  # ended rules kept in removals.json / updates.json


class RuleStore:
    """Rules kept in one JSON file of the config folder, with a history of ended rules.

    Shared by the removal rules and the update rules: same file shape, same locking,
    same atomic write; only the file name differs.
    """

    def __init__(self, config_dir: Path, file_name: str) -> None:
        self.path = config_dir / file_name
        self._lock = threading.Lock()

    def _read(self) -> dict:
        return _read_json(self.path, "rules", "ended")

    def _write(self, data: dict) -> None:
        _write_json(self.path, data)

    def all(self) -> list[dict]:
        """Removal rules by label, update rules by name; the id settles a tie, so the order
        never depends on the order in which the rules were saved."""
        with self._lock:
            rules = list(self._read()["rules"].values())
        return sorted(
            rules,
            key=lambda rule: (
                str(rule.get("label") or rule.get("name") or "").casefold(),
                str(rule.get("id") or ""),
            ),
        )

    def get(self, rule_id: str) -> dict | None:
        with self._lock:
            return self._read()["rules"].get(rule_id)

    def save(self, rule: dict) -> dict:
        with self._lock:
            data = self._read()
            data["rules"][rule["id"]] = rule
            self._write(data)
        return rule

    def delete(self, rule_id: str) -> None:
        with self._lock:
            data = self._read()
            if data["rules"].pop(rule_id, None) is not None:
                self._write(data)

    def known_ids(self) -> set[str]:
        """Rules stored or ended here: their applications are not read back from Intune."""
        with self._lock:
            data = self._read()
        ended = {str(entry.get("id")) for entry in data.get("ended", [])}
        return set(data["rules"]) | ended

    def adopt(self, rule: dict) -> bool:
        """Store a rule read back from Intune, unless this one is already known here."""
        with self._lock:
            data = self._read()
            if rule["id"] in data["rules"] or any(
                entry.get("id") == rule["id"] for entry in data.get("ended", [])
            ):
                return False
            data["rules"][rule["id"]] = rule
            self._write(data)
        return True

    def replace(self, expected: dict, rule: dict) -> bool:
        """Save ``rule`` only if what is stored is still ``expected``."""
        with self._lock:
            data = self._read()
            if data["rules"].get(rule["id"]) != expected:
                return False
            data["rules"][rule["id"]] = rule
            self._write(data)
        return True

    def ended(self) -> list[dict]:
        """Ended rules, newest first; files written before the history existed have none."""
        with self._lock:
            return list(self._read().get("ended", []))

    def end(self, rule_id: str, entry: dict) -> bool:
        """Move a rule to the history in one write; False when it is no longer stored."""
        with self._lock:
            data = self._read()
            if data["rules"].pop(rule_id, None) is None:
                return False
            data["ended"] = [entry, *data.get("ended", [])][:HISTORY_LIMIT]
            self._write(data)
        return True


class RemovalStore(RuleStore):
    """Removal rules created by the tool, in ``config/removals.json``.

    Nothing about them is written in Intune beyond the objects they need. An instance
    started with an empty folder reads the rules back from those objects (``removalsync``):
    the application, its description (duration), its script (settings), its assignments
    and the tool's device group. Who created a rule is only known from this file.
    """

    def __init__(self, config_dir: Path) -> None:
        super().__init__(config_dir, "removals.json")


class UpdateStore(RuleStore):
    """Winget update rules created by the tool, in ``config/updates.json``."""

    def __init__(self, config_dir: Path) -> None:
        super().__init__(config_dir, "updates.json")

    def active_for(self, package_id: str, scope: str) -> dict | None:
        """The stored rule for this package and scope; package ids compare case-insensitively."""
        wanted = package_id.casefold()
        for rule in self.all():
            if str(rule.get("package_id", "")).casefold() == wanted and rule.get("scope") == scope:
                return rule
        return None


def _stored_notifications(record: dict) -> str:
    """The setting of a record; files written before it existed, or edited by hand, show all."""
    value = record.get("notifications")
    return value if value in NOTIFICATIONS else DEFAULT_NOTIFICATIONS


class RolloutStore:
    def __init__(self, config_dir: Path) -> None:
        self.path = config_dir / "rollout.json"
        self._lock = threading.Lock()

    def writable(self) -> bool:
        """Can the configuration folder be written? (wrong owner on Linux, usually)

        Each check writes a file of its own name: /api/config needs no session, and checks
        made at once must not remove each other's file.
        """
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, probe = tempfile.mkstemp(dir=self.path.parent, prefix=".write-test-")
            os.close(handle)
            os.unlink(probe)
        except OSError:
            return False
        return True

    def _read(self) -> dict:
        return _read_json(self.path, "apps")

    def _write(self, data: dict) -> None:
        _write_json(self.path, data)

    def has(self, app_id: str) -> bool:
        """Were groups ever saved for this app (is it managed by the tool)?"""
        with self._lock:
            return app_id in self._read()["apps"]

    def get(self, app_id: str) -> dict:
        with self._lock:
            record = self._read()["apps"].get(app_id) or {}
        return {
            "name": record.get("name", ""),
            "pilot": record.get("pilot") or {"intent": "required", "targets": []},
            "prod": record.get("prod") or {"intent": "required", "targets": []},
            "notifications": _stored_notifications(record),
            "saved_by": str(record.get("saved_by") or ""),
            "saved_at": str(record.get("saved_at") or ""),
        }

    def set(
        self,
        app_id: str,
        name: str,
        pilot: dict | None,
        prod: dict | None,
        notifications: str | None = None,
        saved_by: str | None = None,
    ) -> dict:
        """Save the groups of an app. ``notifications`` left out keeps the current setting;
        ``saved_by`` (who saved them from the page) left out keeps the current author."""
        record = {
            "name": str(name or "")[:NAME_LIMIT],
            "pilot": clean_stage(pilot),
            "prod": clean_stage(prod),
        }
        wanted = clean_notifications(notifications)
        with self._lock:
            data = self._read()
            previous = data["apps"].get(app_id) or {}
            record["notifications"] = wanted or _stored_notifications(previous)
            if saved_by is not None:
                record["saved_by"] = str(saved_by)[:200]
                record["saved_at"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            elif previous.get("saved_by"):
                record["saved_by"] = previous["saved_by"]
                record["saved_at"] = previous.get("saved_at", "")
            data["apps"][app_id] = record
            self._write(data)
        return record

    def move(self, old_id: str, new_id: str, name: str | None = None) -> None:
        """A new version replaced ``old_id``: carry its groups over to ``new_id``."""
        with self._lock:
            data = self._read()
            record = data["apps"].pop(old_id, None)
            if record is None:
                return
            if name:
                record["name"] = str(name)[:NAME_LIMIT]
            data["apps"][new_id] = record
            self._write(data)

    def delete(self, app_id: str) -> None:
        with self._lock:
            data = self._read()
            if data["apps"].pop(app_id, None) is not None:
                self._write(data)


WINDOWS_BUILD_MODES = ("manual", "automatic")
WINDOWS_BUILD_LAG_DAYS = (0, 60)
WINDOWS_BUILD_GRACE_DAYS = (0, 30)
WINDOWS_BUILD_MAX_VERSIONS = 10
WINDOWS_BUILD_HISTORY_LIMIT = 200
# The settings that decide what an automatic raise writes (the grace period does not).
WINDOWS_BUILD_RAISE_SETTINGS = ("mode", "lag_days", "versions")
_BUILD_VERSION = re.compile(r"\d{2}H\d", re.ASCII)
_BAD_SETTING = "error.windows_build_bad_setting"


def _clean_days(value: object, bounds: tuple[int, int]) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise StoreError(_BAD_SETTING)
    if not bounds[0] <= value <= bounds[1]:
        raise StoreError(_BAD_SETTING)
    return value


def _clean_versions(value: object) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise StoreError(_BAD_SETTING)
    versions: list[str] = []
    for item in value:
        if not isinstance(item, str) or not _BUILD_VERSION.fullmatch(item):
            raise StoreError(_BAD_SETTING)
        if item not in versions:
            versions.append(item)
    if len(versions) > WINDOWS_BUILD_MAX_VERSIONS:
        raise StoreError(_BAD_SETTING)
    return versions


def _clean_policy_id(value: object) -> str:
    if value == "":
        return ""
    if not isinstance(value, str) or not _GUID.fullmatch(value):
        raise StoreError(_BAD_SETTING)
    return value.lower()


def _clean_mode(value: object) -> str:
    if value not in WINDOWS_BUILD_MODES:
        raise StoreError(_BAD_SETTING)
    return str(value)


_BUILD_CLEANERS = {
    "mode": _clean_mode,
    "lag_days": lambda value: _clean_days(value, WINDOWS_BUILD_LAG_DAYS),
    "grace_days": lambda value: _clean_days(value, WINDOWS_BUILD_GRACE_DAYS),
    "versions": _clean_versions,
    "policy_id": _clean_policy_id,
}
_BUILD_DEFAULTS = {
    "mode": "manual",
    "lag_days": 14,
    "grace_days": 0,
    "versions": None,
    "policy_id": "",
}


def _stored_setting(key: str, value: object) -> object:
    """A stored value, or the default when a hand-edited file holds something invalid."""
    try:
        return _BUILD_CLEANERS[key](value)
    except StoreError:
        return _BUILD_DEFAULTS[key]


_MISSING = object()


def _build_file_loses(original: dict, data: dict) -> bool:
    """Whether the next write of ``windowsbuild.json`` leaves out what the file holds: a
    setting that is not valid (it falls back to its default) or not known, a history entry."""
    stored = original.get("settings", {})
    if not isinstance(stored, dict) or any(
        data["settings"].get(key, _MISSING) != value for key, value in stored.items()
    ):
        return True
    history = original.get("history", [])
    return not isinstance(history, list) or len(history) != len(data["history"])


class WindowsBuildStore:
    """Settings and history of the Windows build policy, in ``config/windowsbuild.json``.

    Shape: ``{"settings": {...}, "history": [entry, ...]}``, history newest first.
    ``versions`` None means "not chosen yet". Read-modify-write under one lock, because
    the routes and the daily check can write at the same time.
    """

    def __init__(self, config_dir: Path) -> None:
        self.path = config_dir / "windowsbuild.json"
        self._lock = threading.Lock()

    def _read(self) -> dict:
        data = _load_json(self.path)
        data = {} if data is None else data
        if not isinstance(data, dict):
            raise StoreError("error.config_unreadable")
        original = dict(data)
        stored = data.get("settings")
        stored = stored if isinstance(stored, dict) else {}
        data["settings"] = {
            key: _stored_setting(key, stored.get(key, default))
            for key, default in _BUILD_DEFAULTS.items()
        }
        history = data.get("history")
        data["history"] = (
            [entry for entry in history if isinstance(entry, dict)]
            if isinstance(history, list)
            else []
        )
        if _build_file_loses(original, data):
            log.warning(
                "%s: settings or history entries that are not valid are ignored", self.path.name
            )
            _back_up(self.path, original)
        return data

    def _write(self, data: dict) -> None:
        _write_json(self.path, data)

    def settings(self) -> dict:
        with self._lock:
            return self._read()["settings"]

    def update_settings(self, changes: dict, by: str | None = None, at: str = "") -> dict:
        """Validate every given key, merge them into the settings and return all of them.

        ``by`` and ``at`` (who changes them, and when) are kept when the mode, the lag or the
        versions change: an automatic raise then names who decided what it writes.
        """
        if not isinstance(changes, dict) or any(key not in _BUILD_CLEANERS for key in changes):
            raise StoreError(_BAD_SETTING)
        cleaned = {key: _BUILD_CLEANERS[key](value) for key, value in changes.items()}
        with self._lock:
            data = self._read()
            before = data["settings"]
            data["settings"] = {**before, **cleaned}
            if by is not None and any(
                data["settings"][key] != before[key] for key in WINDOWS_BUILD_RAISE_SETTINGS
            ):
                data["settings_by"] = {"by": str(by)[:200], "at": str(at)[:40]}
            self._write(data)
            return data["settings"]

    def settings_by(self) -> dict:
        """Who last changed the mode, the lag or the versions, and when; {} when unknown."""
        with self._lock:
            found = self._read().get("settings_by")
        if not isinstance(found, dict) or not isinstance(found.get("by"), str) or not found["by"]:
            return {}
        return {"by": found["by"][:200], "at": str(found.get("at") or "")[:40]}

    def history(self) -> list[dict]:
        with self._lock:
            return list(self._read()["history"])

    def add_history(self, entry: dict) -> None:
        with self._lock:
            data = self._read()
            data["history"] = [entry, *data["history"]][:WINDOWS_BUILD_HISTORY_LIMIT]
            self._write(data)
