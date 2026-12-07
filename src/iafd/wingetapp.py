"""A winget application: its settings and its device script.

The script ``scripts/Install-WingetPackage.ps1`` installs, detects and removes one winget
package on the device, as a Win32 app of Intune. It is a fixed template: the settings go
in as base64-encoded JSON and the shared winget functions are pasted in, so nothing a
person types is ever assembled into code. The Intune payloads of a winget application
(its body, its marker, its groups) come with the page that creates one.
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

from . import removal, scripttemplates, updaterule, winget
from .sources import SourceError, clean_languages

TEMPLATE = Path(__file__).parent / "scripts" / "Install-WingetPackage.ps1"
MODES = ("Install", "Detect", "Uninstall")


class WingetAppError(ValueError):
    """Carries a translation key for the UI."""


def clean_config(raw: dict) -> dict:
    """Validate the settings of a winget application and return what the script needs."""
    try:
        package = winget.package_id(raw.get("package_id"))
    except ValueError as exc:
        raise WingetAppError("error.updates_bad_id") from exc
    scope = raw.get("scope")
    if not isinstance(scope, str) or scope not in winget.SCOPES:
        raise WingetAppError("error.updates_bad_scope")
    target = raw.get("target") or ""
    if target and not winget.is_version(target):
        raise WingetAppError("error.updates_bad_target")
    locale = raw.get("locale") or ""
    if locale:
        try:
            tags = clean_languages([locale])
        except SourceError as exc:
            raise WingetAppError("error.source_bad_language") from exc
        if len(tags) != 1:
            raise WingetAppError("error.source_bad_language")
        locale = tags[0]
    return {
        "package_id": package,
        "scope": scope,
        "target": target,
        "slug": removal.slug(package),
        "timeout_seconds": updaterule._timeout(raw.get("timeout_seconds")),
        "locale": locale,
    }


def render_script(config: dict, mode: str) -> str:
    """The script for one mode, with the settings embedded as data."""
    if mode not in MODES:
        raise WingetAppError("error.updates_bad_mode")
    payload = json.dumps(clean_config(config), ensure_ascii=False, separators=(",", ":"))
    encoded = base64.b64encode(payload.encode("utf-8")).decode("ascii")
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count("'@@CONFIG@@'") != 1 or template.count("'@@MODE@@'") != 1:
        raise RuntimeError("the install script template is damaged")
    # The settings go in first, so nothing in the shared functions is ever replaced.
    script = template.replace("'@@CONFIG@@'", f"'{encoded}'").replace("'@@MODE@@'", f"'{mode}'")
    return scripttemplates.include_winget_package(script)


def script_file_name(config: dict) -> str:
    return f"Winget-{clean_config(config)['slug']}.ps1"


def main(argv: list[str]) -> int:
    """``python -m iafd.wingetapp <settings.json> <mode> <out.ps1>``: for the Windows tests."""
    if len(argv) != 3:
        print("usage: python -m iafd.wingetapp <settings.json> <mode> <out.ps1>", file=sys.stderr)
        return 2
    settings_path, mode, out_path = argv
    config = json.loads(Path(settings_path).read_text(encoding="utf-8-sig"))
    # Windows PowerShell 5.1 reads a script without a byte order mark as ANSI.
    Path(out_path).write_text(render_script(config, mode), encoding="utf-8-sig")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
