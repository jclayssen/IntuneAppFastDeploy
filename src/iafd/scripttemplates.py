"""Ready-made detection scripts: uptime, installed programs, space used by folders, Windows Update.

Each template is a PowerShell 5.1 script in ``scripts/detections``. What a person
types (names, folders) is embedded as base64-encoded JSON, never as code, and each
script writes one line of compact JSON that the Scripts screen splits into columns.

The winget collector (``winget_updates``) is one too, hidden from the Scripts tab: the
Updates section sets it up. Its template holds the line ``# @@WINGET-COMMON@@``, which
``render`` replaces with the shared winget functions (``scripts/winget``).
"""

from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path

from . import winget
from .appmodel import FormError

FOLDER = Path(__file__).parent / "scripts" / "detections"
COMMON = Path(__file__).parent / "scripts" / "winget" / "Winget-Common.ps1"
# Functions of the scripts that act on one package (Update-, Install-WingetPackage.ps1).
PACKAGE = Path(__file__).parent / "scripts" / "winget" / "Winget-Package.ps1"
MAX_ITEMS = 20
MAX_ITEM = 260
OUTPUT_LIMIT = 2000
WINDOWS_UPDATE_COLLECTOR = "windows_update"

TEMPLATES: dict[str, dict] = {
    "uptime": {"file": "Get-Uptime.ps1", "params": []},
    "installed_apps": {"file": "Get-InstalledApps.ps1", "params": ["names"]},
    "folder_size": {"file": "Get-FolderSize.ps1", "params": ["paths"]},
    "windows_update": {"file": "Get-WindowsUpdateStatus.ps1", "params": []},
    "winget_updates": {"file": "Get-WingetUpdates.ps1", "params": ["scope"], "hidden": True},
}

_INCLUDE = "@@WINGET-COMMON@@"


def _list(value, key: str, required: bool) -> list[str]:
    if value is None:
        value = []
    if isinstance(value, str):
        value = value.splitlines()
    if not isinstance(value, list):
        raise FormError(key)
    items = [str(item).strip() for item in value if str(item).strip()]
    if required and not items:
        raise FormError(key)
    if len(items) > MAX_ITEMS or any(len(item) > MAX_ITEM for item in items):
        raise FormError(key, str(MAX_ITEMS))
    return items


def settings(template_id: str, raw: dict | None) -> dict:
    """The settings of one template, checked."""
    raw = raw or {}
    if template_id == "installed_apps":
        return {
            "names": _list(raw.get("names"), "error.template_names", False),
            "max_length": OUTPUT_LIMIT,
        }
    if template_id == "folder_size":
        return {"paths": _list(raw.get("paths"), "error.template_paths", True)}
    if template_id == "uptime":
        return {}
    if template_id == "windows_update":
        return {"collector": WINDOWS_UPDATE_COLLECTOR, "v": 1}
    if template_id == winget.COLLECTOR:
        scope = raw.get("scope")
        if not isinstance(scope, str) or scope not in winget.SCOPES:
            raise FormError("error.template_scope")
        return {"collector": winget.COLLECTOR, "v": winget.REPORT_VERSION, "scope": scope}
    raise FormError("error.template_unknown")


def _include(script: str, marker: str, path: Path) -> str:
    """Replace the line ``# <marker>`` with the content of ``path``.

    The marker must be there exactly once, alone on its line (indentation allowed).
    """
    line = re.compile(rf"^[ \t]*# {re.escape(marker)}[ \t]*$", re.MULTILINE)
    if script.count(marker) != 1 or len(line.findall(script)) != 1:
        raise RuntimeError(f"the line # {marker} must appear exactly once")
    content = path.read_text(encoding="utf-8").rstrip("\r\n")
    # A function, not a string: the text of the functions is pasted as it is.
    return line.sub(lambda _match: content, script)


def include_winget_common(script: str) -> str:
    """Replace the line ``# @@WINGET-COMMON@@`` with the shared winget functions."""
    return _include(script, _INCLUDE, COMMON)


def include_winget_package(script: str) -> str:
    """Replace ``# @@WINGET-PACKAGE@@`` with the functions of the scripts that act on one
    package (``Winget-Package.ps1``), then ``# @@WINGET-COMMON@@``."""
    return include_winget_common(_include(script, "@@WINGET-PACKAGE@@", PACKAGE))


def render(template_id: str, raw: dict | None = None) -> str:
    """The script of a template with its settings embedded as data."""
    config = settings(template_id, raw)
    payload = json.dumps(config, ensure_ascii=False, separators=(",", ":"))
    encoded = base64.b64encode(payload.encode("utf-8")).decode("ascii")
    template = (FOLDER / TEMPLATES[template_id]["file"]).read_text(encoding="utf-8")
    if template.count("'@@CONFIG@@'") != 1:
        raise RuntimeError(f"the template {template_id} is damaged")
    script = template.replace("'@@CONFIG@@'", f"'{encoded}'")
    # The settings go in first, so nothing in the shared functions is ever replaced.
    return include_winget_common(script) if _INCLUDE in script else script


def catalogue() -> list[dict]:
    """The templates the Scripts tab offers (not the hidden ones)."""
    return [
        {"id": key, "params": value["params"]}
        for key, value in TEMPLATES.items()
        if not value.get("hidden")
    ]


def main(argv: list[str]) -> int:
    """``python -m iafd.scripttemplates <template> <settings.json> <out.ps1>`` (Pester tests)."""
    if len(argv) != 3:
        print(
            "usage: python -m iafd.scripttemplates <template> <settings.json> <out.ps1>",
            file=sys.stderr,
        )
        return 2
    template_id, settings_path, out_path = argv
    raw = json.loads(Path(settings_path).read_text(encoding="utf-8-sig") or "{}")
    # Windows PowerShell 5.1 needs the byte order mark to read accents correctly.
    Path(out_path).write_text(render(template_id, raw), encoding="utf-8-sig")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
