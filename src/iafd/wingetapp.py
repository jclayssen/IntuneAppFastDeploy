"""A winget application: its settings and its device script.

The script ``scripts/Install-WingetPackage.ps1`` installs, detects and removes one winget
package on the device, as a Win32 app of Intune. It is a fixed template: the settings go
in as base64-encoded JSON and the shared winget functions are pasted in, so nothing a
person types is ever assembled into code.

A winget application reads back from Intune alone: its description starts with
``MARKER``, and its settings are those embedded in its detection script. Raising the
version it must reach (``target``) is a PATCH of that script and of ``displayVersion``,
without a new package: the script installs the latest version the source has anyway.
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
MARKER = "[iafd:winget-app]"
NAME = "winget - {name} ({id})"
NAME_LIMIT = 200
DESCRIPTION_LIMIT = 1000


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
        "timeout_seconds": updaterule.timeout(raw.get("timeout_seconds")),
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


def name_of(config: dict, name: str) -> str:
    cleaned = winget.clean_text(str(name or ""), 120) or config["package_id"]
    return NAME.format(name=cleaned, id=config["package_id"])[:NAME_LIMIT]


def description(config: dict, name: str) -> str:
    config = clean_config(config)
    text = (
        f"{MARKER} Installs {config['package_id']} from the winget catalog "
        f"({config['scope']} scope) and keeps it at "
        f"{config['target'] or 'any version'} or later."
    )
    return text[:DESCRIPTION_LIMIT]


def detection_rule(config: dict) -> dict:
    return {
        "@odata.type": removal.SCRIPT_RULE,
        "ruleType": "detection",
        "enforceSignatureCheck": False,
        "runAs32Bit": False,
        "scriptContent": removal.encode_script(render_script(config, "Detect")),
        "operationType": "notConfigured",
        "operator": "notConfigured",
        "comparisonValue": None,
    }


def content_patch(config: dict, name: str, rules: list[dict] | None = None) -> dict:
    """Sent alone to raise the version a winget application must reach. ``rules``: the
    application's rules now; all but its detection are kept (requirements an
    administrator added)."""
    config = clean_config(config)
    kept = [rule for rule in rules or [] if rule.get("ruleType") != "detection"]
    return {
        "@odata.type": removal.WIN32,
        "description": description(config, name),
        "displayVersion": config["target"],
        "rules": [*kept, detection_rule(config)],
    }


def app_body(config: dict, name: str) -> dict:
    config = clean_config(config)
    file_name = script_file_name(config)
    command = (
        'powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{}" -Mode {}'
    )
    body = {
        "displayName": name_of(config, name),
        "publisher": removal.PUBLISHER,
        "isFeatured": False,
        "applicableArchitectures": "x86,x64",
        "minimumSupportedWindowsRelease": "1607",
        "returnCodes": [
            {"returnCode": 0, "type": "success"},
            {"returnCode": 3010, "type": "softReboot"},
            {"returnCode": 1641, "type": "hardReboot"},
            {"returnCode": 1618, "type": "retry"},
        ],
        "fileName": file_name.rsplit(".", 1)[0] + ".intunewin",
        "setupFilePath": file_name,
        "installCommandLine": command.format(file_name, "Install"),
        "uninstallCommandLine": command.format(file_name, "Uninstall"),
        "installExperience": {
            "runAsAccount": updaterule.RUN_AS[config["scope"]],
            "deviceRestartBehavior": "suppress",
        },
    }
    body.update(content_patch(config, name))
    return body


def is_winget_app(app: dict) -> bool:
    """A Win32 application of Graph that is a winget application of the tool: the marker,
    a Win32 app, and the tool's script as its installer (the marker alone can be typed
    into any application's description)."""
    setup = str(app.get("setupFilePath") or "")
    return (
        str(app.get("description") or "").startswith(MARKER)
        and app.get("@odata.type", removal.WIN32) == removal.WIN32
        and setup.startswith("Winget-")
        and setup.endswith(".ps1")
    )


def config_of(app: dict) -> dict | None:
    """The settings of a winget application, read back from its detection script; None
    when it holds none that are valid."""
    for rule in app.get("rules") or []:
        if rule.get("ruleType") != "detection" or not rule.get("scriptContent"):
            continue
        try:
            script = base64.b64decode(rule["scriptContent"]).decode("utf-8-sig")
            found = winget.embedded_config(script)
            return clean_config(found) if found else None
        except (ValueError, WingetAppError):
            return None
    return None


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
