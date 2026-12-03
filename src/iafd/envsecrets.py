"""Credentials of the notifications, read from the environment only.

A credential named ``X`` is the value of the variable ``X``, or else the content of the
file that ``X_FILE`` names (a Docker secret, mounted read-only). It is read each time it is
used, so a rotated secret needs no restart. Nothing here writes a credential anywhere: not
in ``config/``, not in a log line (a file that cannot be read is logged with the reason
only, never its name, path or content), not in an answer of the API, which says
*configured* or *not configured* and names the variables still missing.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping

log = logging.getLogger("iafd.alerts")

MAX_FILE_BYTES = 64 * 1024  # a password, a URL or a PEM certificate and key fit well within it


def read(name: str, environ: Mapping[str, str] | None = None) -> str:
    """The value of ``name``, or of the file ``name_FILE`` names; empty when neither."""
    env = os.environ if environ is None else environ
    value = env.get(name, "").strip()
    if value:
        return value
    path = env.get(f"{name}_FILE", "").strip()
    if not path:
        return ""
    return read_file(path)


def read_file(path: str) -> str:
    """A small text file, or empty. A failure is logged with its reason only: the page
    names the setting that is still missing."""
    try:
        with open(path, "rb") as file:
            data = file.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        log.warning("notifications: a setting file cannot be read (%s)", type(exc).__name__)
        return ""
    if len(data) > MAX_FILE_BYTES:
        log.warning("notifications: a setting file is larger than %d bytes", MAX_FILE_BYTES)
        return ""
    try:
        return data.decode("utf-8").strip()
    except UnicodeDecodeError:
        log.warning("notifications: a setting file is not UTF-8 text")
        return ""


def is_set(name: str, environ: Mapping[str, str] | None = None) -> bool:
    return bool(read(name, environ))
