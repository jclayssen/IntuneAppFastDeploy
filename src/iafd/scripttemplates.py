"""Ready-made detection scripts: uptime, installed programs, space used by folders.

Each template is a PowerShell 5.1 script in ``scripts/detections``. What a person
types (names, folders) is embedded as base64-encoded JSON, never as code, and each
script writes one line of compact JSON that the Scripts screen splits into columns.
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

from .appmodel import FormError

FOLDER = Path(__file__).parent / "scripts" / "detections"
MAX_ITEMS = 20
MAX_ITEM = 260
OUTPUT_LIMIT = 2000

TEMPLATES: dict[str, dict] = {
    "uptime": {"file": "Get-Uptime.ps1", "params": []},
    "installed_apps": {"file": "Get-InstalledApps.ps1", "params": ["names"]},
    "folder_size": {"file": "Get-FolderSize.ps1", "params": ["paths"]},
}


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
    raise FormError("error.template_unknown")


def render(template_id: str, raw: dict | None = None) -> str:
    """The script of a template with its settings embedded as data."""
    config = settings(template_id, raw)
    payload = json.dumps(config, ensure_ascii=False, separators=(",", ":"))
    encoded = base64.b64encode(payload.encode("utf-8")).decode("ascii")
    template = (FOLDER / TEMPLATES[template_id]["file"]).read_text(encoding="utf-8")
    if template.count("'@@CONFIG@@'") != 1:
        raise RuntimeError(f"the template {template_id} is damaged")
    return template.replace("'@@CONFIG@@'", f"'{encoded}'")


def catalogue() -> list[dict]:
    return [{"id": key, "params": value["params"]} for key, value in TEMPLATES.items()]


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
