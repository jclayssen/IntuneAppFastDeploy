"""Credentials of the notifications, read from the environment only.

A credential named ``X`` is the value of the variable ``X``, or else the content of the
file that ``X_FILE`` names (a Docker secret, mounted read-only). It is read each time it is
used, so a rotated secret needs no restart. Nothing here writes a credential anywhere: not
in ``config/``, not in a log line (only the variable's name is logged), not in an answer
of the API, which says *configured* or *not configured*.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping

log = logging.getLogger("iafd.alerts")

MAX_SECRET = 64 * 1024  # a password, a URL or a PEM certificate and key fit well within it


def read(name: str, environ: Mapping[str, str] | None = None) -> str:
    """The value of ``name``, or of the file ``name_FILE`` names; empty when neither."""
    env = os.environ if environ is None else environ
    value = env.get(name, "").strip()
    if value:
        return value
    path = env.get(f"{name}_FILE", "").strip()
    if not path:
        return ""
    return read_file(path, f"{name}_FILE")


def read_file(path: str, label: str) -> str:
    """A small text file, or empty (logged under ``label``, never its path or content)."""
    try:
        with open(path, "rb") as file:
            data = file.read(MAX_SECRET + 1)
    except OSError as exc:
        log.warning("%s: the file cannot be read (%s)", label, type(exc).__name__)
        return ""
    if len(data) > MAX_SECRET:
        log.warning("%s: the file is larger than %d bytes", label, MAX_SECRET)
        return ""
    try:
        return data.decode("utf-8").strip()
    except UnicodeDecodeError:
        log.warning("%s: the file is not UTF-8 text", label)
        return ""


def is_set(name: str, environ: Mapping[str, str] | None = None) -> bool:
    return bool(read(name, environ))
