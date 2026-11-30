"""Pilot / production groups per application, kept in a local JSON file.

The file lives in the configuration folder mounted next to ``docker-compose.yml``
(``config/rollout.json``). Nothing is written to Intune or sent anywhere else.

Shape::

    {"apps": {"<intune app id>": {
        "name": "7-Zip",
        "pilot": {"intent": "required", "targets": [{"type": "group", "id": "...", "name": "..."}]},
        "prod":  {"intent": "required", "targets": [{"type": "allDevices"}]},
        "notifications": "showAll"
    }}}

``notifications`` is what the people on the devices see when Intune installs the
application through an assignment made by this tool: ``showAll`` (the default),
``showReboot`` (restarts only) or ``hideAll``.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

TARGET_TYPES = ("group", "allDevices", "allUsers")
INTENTS = ("required", "available")
NOTIFICATIONS = ("showAll", "showReboot", "hideAll")  # win32LobAppNotification
DEFAULT_NOTIFICATIONS = "showAll"
_GUID = re.compile(r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")


class StoreError(ValueError):
    pass


def clean_stage(stage: dict | None) -> dict:
    """Validate one stage (pilot or production) coming from the UI."""
    stage = stage or {}
    intent = stage.get("intent", "required")
    if intent not in INTENTS:
        raise StoreError("error.bad_intent")
    targets: list[dict] = []
    seen: set[str] = set()
    for target in stage.get("targets") or []:
        kind = target.get("type")
        if kind not in TARGET_TYPES:
            raise StoreError("error.bad_target")
        if kind == "group":
            group_id = str(target.get("id", "")).strip().lower()
            if not _GUID.match(group_id):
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
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"users": {}}
        except (OSError, json.JSONDecodeError) as exc:
            raise StoreError("error.config_unreadable") from exc
        data.setdefault("users", {})
        return data

    def _write(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            raise StoreError("error.config_not_writable") from exc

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
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"rules": {}}
        except (OSError, json.JSONDecodeError) as exc:
            raise StoreError("error.config_unreadable") from exc
        data.setdefault("rules", {})
        return data

    def _write(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            raise StoreError("error.config_not_writable") from exc

    def all(self) -> list[dict]:
        with self._lock:
            rules = list(self._read()["rules"].values())
        return sorted(rules, key=lambda rule: rule.get("label", "").casefold())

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
        """Can the configuration folder be written? (wrong owner on Linux, usually)"""
        probe = self.path.parent / ".write-test"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            probe.write_text("", encoding="utf-8")
            probe.unlink()
        except OSError:
            return False
        return True

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"apps": {}}
        except (OSError, json.JSONDecodeError) as exc:
            raise StoreError("error.config_unreadable") from exc
        data.setdefault("apps", {})
        return data

    def _write(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            raise StoreError("error.config_not_writable") from exc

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
        }

    def set(
        self,
        app_id: str,
        name: str,
        pilot: dict | None,
        prod: dict | None,
        notifications: str | None = None,
    ) -> dict:
        """Save the groups of an app. ``notifications`` left out keeps the current setting."""
        record = {"name": name, "pilot": clean_stage(pilot), "prod": clean_stage(prod)}
        wanted = clean_notifications(notifications)
        with self._lock:
            data = self._read()
            record["notifications"] = wanted or _stored_notifications(
                data["apps"].get(app_id) or {}
            )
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
                record["name"] = name
            data["apps"][new_id] = record
            self._write(data)

    def delete(self, app_id: str) -> None:
        with self._lock:
            data = self._read()
            if data["apps"].pop(app_id, None) is not None:
                self._write(data)
