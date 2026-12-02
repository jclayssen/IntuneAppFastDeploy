"""Read what an Intune detection or remediation script wrote, so it can be shown whole.

Intune keeps one line of output per device and the portal shows it cut short. Pure
functions here turn that output into fields (JSON object, key=value pairs), into a
list of items (JSON array of objects) or leave it as plain text, and build the
columns of a table from many devices.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import UTC, datetime

MAX_DEPTH = 4
# A device could write thousands of keys: the table keeps the most frequent ones.
MAX_COLUMNS = 60
# Fields of one output, and objects of one list output, kept per device: more than the
# about 2048 characters Intune keeps can hold, so a real output is never cut; a longer
# one, which did not come from Intune, cannot fill the session.
MAX_FIELDS = 500
MAX_ITEMS = 1000
# "Key=value" or "Key: value"; a key is a short label, never a sentence.
_PAIR = re.compile(r"^\s*([A-Za-z0-9_][\w .\-\\/:()]{0,63}?)\s*(?:=|:\s)\s*(.*?)\s*$")
_SEPARATORS = re.compile(r"\s*(?:;|\||\r?\n)\s*")
_NUMBER = re.compile(r"^[+-]?\d+(?:[.,]\d+)?$")
_SIZE = re.compile(r"^([+-]?\d+(?:[.,]\d+)?)\s*([KMGTP]?i?B|[KMGTP]o|o|bytes?)$", re.IGNORECASE)
_UNITS = {"": 0, "K": 1, "M": 2, "G": 3, "T": 4, "P": 5}


def _flatten(value, prefix: str = "", depth: int = 0) -> dict[str, str]:
    """A JSON object as ``{"Disk.C.FreeGB": "12"}``: one field per leaf."""
    if isinstance(value, dict) and depth < MAX_DEPTH:
        fields: dict[str, str] = {}
        for key, item in value.items():
            fields.update(_flatten(item, f"{prefix}.{key}" if prefix else str(key), depth + 1))
        return fields
    return {prefix or "value": _text(value)}


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _pairs(text: str) -> dict[str, str] | None:
    """Fields of "A=1; B=2" or one "Key: value" per line, only when every part is a pair."""
    parts = [part for part in _SEPARATORS.split(text) if part]
    fields: dict[str, str] = {}
    for part in parts:
        match = _PAIR.match(part)
        if not match:
            return None
        fields[match.group(1).strip()] = match.group(2)
    # One "Label: some sentence" is prose more often than a field: keep it as text.
    if len(fields) == 1 and "=" not in text:
        return None
    return fields or None


# Intune keeps about 2048 characters of an output: anything far longer did not come
# from it, and is shown as text rather than read as JSON.
MAX_JSON_CHARS = 100_000


def parse(output: str | None) -> dict:
    """What a script wrote, as ``kind`` (json, list, kv, text or empty) with its fields."""
    raw = (output or "").strip()
    result = {"kind": "empty", "fields": {}, "items": [], "raw": raw}
    if not raw:
        return result
    if raw[0] in "{[" and len(raw) <= MAX_JSON_CHARS:
        try:
            value = json.loads(raw)
        except (ValueError, RecursionError):  # nested deeper than Python reads
            value = None
        if isinstance(value, dict):
            return {**result, "kind": "json", "fields": _bounded(_flatten(value))}
        if isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            items = [_bounded(_flatten(item)) for item in value[:MAX_ITEMS]]
            count = {"count": str(len(value))}  # every object, also those not kept
            return {**result, "kind": "list", "fields": count, "items": items}
    fields = _pairs(raw)
    if fields:
        return {**result, "kind": "kv", "fields": _bounded(fields)}
    return {**result, "kind": "text"}


def _bounded(fields: dict[str, str]) -> dict[str, str]:
    """The first MAX_FIELDS fields, in the order the device wrote them."""
    if len(fields) <= MAX_FIELDS:
        return fields
    return dict(list(fields.items())[:MAX_FIELDS])


def columns(rows: list[dict[str, str]]) -> list[str]:
    """Every field name found, the most frequent first, then by first appearance."""
    counts: Counter = Counter()
    order: dict[str, int] = {}
    for row in rows:
        for key in row:
            counts[key] += 1
            order.setdefault(key, len(order))
    return sorted(counts, key=lambda key: (-counts[key], order[key]))[:MAX_COLUMNS]


def sort_key(value: str) -> tuple:
    """Numbers, sizes and dates compare by value; the rest as text. Empty sorts last."""
    text = (value or "").strip()
    if not text:
        return (3, 0.0, "")
    if _NUMBER.match(text):
        return (0, float(text.replace(",", ".")), "")
    size = _SIZE.match(text)
    if size:
        unit = size.group(2).upper()
        power = _UNITS.get(unit[0] if unit[0] in "KMGTP" else "", 0)
        return (0, float(size.group(1).replace(",", ".")) * 1024**power, "")
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return (2, 0.0, text.casefold())
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return (1, moment.timestamp(), "")
