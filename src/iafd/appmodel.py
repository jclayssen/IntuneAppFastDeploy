"""Pure functions that build the Microsoft Graph payloads for Win32 apps.

Nothing here talks to the network, so every rule is unit tested.
"""

from __future__ import annotations

import copy
import re

from . import removal

WIN32 = "#microsoft.graph.win32LobApp"
ASSIGNMENT = "#microsoft.graph.mobileAppAssignment"
SUPERSEDENCE = "#microsoft.graph.mobileAppSupersedence"
DEPENDENCY = "#microsoft.graph.mobileAppDependency"
RULE_PRODUCT = "#microsoft.graph.win32LobAppProductCodeRule"
RULE_FILE = "#microsoft.graph.win32LobAppFileSystemRule"
RULE_REGISTRY = "#microsoft.graph.win32LobAppRegistryRule"

# Properties Graph returns but refuses (or ignores) when creating an app.
READ_ONLY = {
    "@odata.context",
    "id",
    "createdDateTime",
    "lastModifiedDateTime",
    "uploadState",
    "publishingState",
    "isAssigned",
    "dependentAppCount",
    "supersedingAppCount",
    "supersededAppCount",
    "committedContentVersion",
    "size",
    "detectionRules",
    "requirementRules",
    # References to scripts stored on the original app: a copy cannot reuse them.
    "activeInstallScript",
    "activeUninstallScript",
}

DEFAULT_RETURN_CODES = [
    {"returnCode": 0, "type": "success"},
    {"returnCode": 1707, "type": "success"},
    {"returnCode": 3010, "type": "softReboot"},
    {"returnCode": 1641, "type": "hardReboot"},
    {"returnCode": 1618, "type": "retry"},
]

ARCHITECTURES = {"x64": "x64", "x86": "x86", "arm64": "arm64", "any": "x86,x64"}
RUN_AS = ("system", "user")  # runAsAccountType
DEFAULT_INSTALL_EXPERIENCE = {
    "runAsAccount": "system",
    "deviceRestartBehavior": "basedOnReturnCode",
}

# Advanced settings: what the form calls them -> the win32LobApp property.
REQUIREMENT_NUMBERS = {
    "disk_space_mb": "minimumFreeDiskSpaceInMB",
    "memory_mb": "minimumMemoryInMB",
    "processors": "minimumNumberOfProcessors",
    "cpu_speed_mhz": "minimumCpuSpeedInMHz",
}
RESTART_BEHAVIORS = (
    "basedOnReturnCode",
    "allow",
    "suppress",
    "force",
)  # win32LobAppRestartBehavior
# Values of minimumSupportedWindowsRelease, oldest first. Graph documents it as a
# plain string: these are the ones a source confirms ("2H20" is Windows 10 20H2).
WINDOWS_RELEASES = (
    "1607",
    "1703",
    "1709",
    "1803",
    "1809",
    "1903",
    "1909",
    "2004",
    "2H20",
    "21H1",
    "Windows10_21H2",
    "Windows10_22H2",
    "Windows11_21H2",
    "Windows11_22H2",
    "Windows11_23H2",
)
DEFAULT_WINDOWS_RELEASE = "1607"
DEFAULT_MAX_RUN_TIME = 60  # minutes; what Intune uses when nothing is said
MAX_RUN_TIME = 1440
INT32_MAX = 2**31 - 1

_GUID = re.compile(r"\{[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}")
_LEGACY_TYPES = {
    "#microsoft.graph.win32LobAppProductCodeDetection": RULE_PRODUCT,
    "#microsoft.graph.win32LobAppFileSystemDetection": RULE_FILE,
    "#microsoft.graph.win32LobAppRegistryDetection": RULE_REGISTRY,
    "#microsoft.graph.win32LobAppFileSystemRequirement": RULE_FILE,
    "#microsoft.graph.win32LobAppRegistryRequirement": RULE_REGISTRY,
    "#microsoft.graph.win32LobAppPowerShellScriptDetection": (
        "#microsoft.graph.win32LobAppPowerShellScriptRule"
    ),
    "#microsoft.graph.win32LobAppPowerShellScriptRequirement": (
        "#microsoft.graph.win32LobAppPowerShellScriptRule"
    ),
}


class FormError(ValueError):
    """Carries a translation key for the UI, and when useful what it is about."""

    def __init__(self, key: str, detail: str = "") -> None:
        super().__init__(key)
        self.detail = detail


# --------------------------------------------------------------------------- reading


def app_version(app: dict) -> str:
    return app.get("displayVersion") or (app.get("msiInformation") or {}).get("productVersion", "")


def run_as_of(app: dict) -> str:
    """The account an app installs under; Intune's own default is the system."""
    return (app.get("installExperience") or {}).get("runAsAccount") or "system"


def advanced_model(existing: dict | None) -> dict:
    """The advanced settings in the shape the form edits.

    For a new app these are the defaults of the tool; for an existing one, what
    Intune holds. An empty value means "nothing set".
    """
    app = existing or {}
    experience = app.get("installExperience") or {}
    model: dict = {key: app.get(prop) or None for key, prop in REQUIREMENT_NUMBERS.items()}
    model.update(
        windows_release=app.get("minimumSupportedWindowsRelease")
        or ("" if existing else DEFAULT_WINDOWS_RELEASE),
        restart_behavior=experience.get("deviceRestartBehavior") or "basedOnReturnCode",
        max_run_time=experience.get("maxRunTimeInMinutes") or None,
        allow_uninstall=bool(app.get("allowAvailableUninstall")),
    )
    return model


def summarize(app: dict) -> dict:
    return {
        "id": app.get("id"),
        "name": app.get("displayName", ""),
        "version": app_version(app),
        "publisher": app.get("publisher", ""),
        "assigned": bool(app.get("isAssigned")),
        "file": app.get("setupFilePath") or app.get("fileName") or "",
        "modified": app.get("lastModifiedDateTime", ""),
        "superseded_count": app.get("supersededAppCount", 0),
        "superseding_count": app.get("supersedingAppCount", 0),
        # Seen on a real tenant: Intune counts on the newer app the apps it supersedes
        # (supersededAppCount) and on the older one the apps that supersede it
        # (supersedingAppCount). An app is replaced when another one supersedes it.
        "superseded": bool(app.get("supersedingAppCount")),
    }


def _legacy_to_rule(rule: dict, rule_type: str) -> dict:
    converted = dict(rule)
    converted["@odata.type"] = _LEGACY_TYPES.get(
        rule.get("@odata.type", ""), rule.get("@odata.type")
    )
    converted["ruleType"] = rule_type
    if "detectionType" in converted:
        converted["operationType"] = converted.pop("detectionType")
    if "detectionValue" in converted:
        converted["comparisonValue"] = converted.pop("detectionValue")
    return converted


def app_rules(app: dict) -> list[dict]:
    """All rules of an app in the current ``rules`` format."""
    rules = app.get("rules") or []
    if rules:
        return copy.deepcopy(rules)
    converted = [_legacy_to_rule(rule, "detection") for rule in app.get("detectionRules") or []]
    converted += [
        _legacy_to_rule(rule, "requirement") for rule in app.get("requirementRules") or []
    ]
    return converted


def detection_model(rules: list[dict]) -> dict:
    """Describe the detection rules in the simple shape the form edits."""
    detection = [rule for rule in rules if rule.get("ruleType") == "detection"]
    if len(detection) != 1:
        return {"type": "keep", "count": len(detection)}
    rule = detection[0]
    kind = rule.get("@odata.type")
    operation, operator = rule.get("operationType"), rule.get("operator")
    if kind == RULE_PRODUCT:
        return {"type": "msi", "product_code": rule.get("productCode", "")}
    simple = None
    if operation == "exists":
        simple = "exists"
    elif operation == "version" and operator == "greaterThanOrEqual":
        simple = "version_ge"
    elif operation == "string" and operator == "equal" and kind == RULE_REGISTRY:
        simple = "string_eq"
    if simple is None:
        return {"type": "keep", "count": 1}
    common = {
        "operator": simple,
        "value": rule.get("comparisonValue") or "",
        "check32": bool(rule.get("check32BitOn64System")),
    }
    if kind == RULE_FILE:
        return {
            "type": "file",
            "path": rule.get("path", ""),
            "name": rule.get("fileOrFolderName", ""),
            **common,
        }
    if kind == RULE_REGISTRY:
        return {
            "type": "registry",
            "key": rule.get("keyPath", ""),
            "value_name": rule.get("valueName") or "",
            **common,
        }
    return {"type": "keep", "count": 1}


# --------------------------------------------------------------------------- writing


def detection_rules(detection: dict) -> list[dict]:
    """Build Graph rules from the form's detection model (not for ``keep``)."""
    kind = detection.get("type")
    if kind == "msi":
        code = (detection.get("product_code") or "").strip()
        if not _GUID.fullmatch(code):
            raise FormError("error.bad_product_code")
        return [
            {
                "@odata.type": RULE_PRODUCT,
                "ruleType": "detection",
                "productCode": code,
                "productVersionOperator": "notConfigured",
                "productVersion": None,
            }
        ]
    operator = detection.get("operator", "exists")
    value = (detection.get("value") or "").strip()
    mapping = {
        "exists": ("exists", "notConfigured", None),
        "version_ge": ("version", "greaterThanOrEqual", value),
        "string_eq": ("string", "equal", value),
    }
    if operator not in mapping or (operator == "string_eq" and kind != "registry"):
        raise FormError("error.bad_detection")
    operation, graph_operator, comparison = mapping[operator]
    if operator != "exists" and not value:
        raise FormError("error.detection_value")
    base = {
        "ruleType": "detection",
        "check32BitOn64System": bool(detection.get("check32")),
        "operationType": operation,
        "operator": graph_operator,
        "comparisonValue": comparison,
    }
    if kind == "file":
        path, name = (detection.get("path") or "").strip(), (detection.get("name") or "").strip()
        if not path or not name:
            raise FormError("error.detection_file")
        return [{"@odata.type": RULE_FILE, "path": path, "fileOrFolderName": name, **base}]
    if kind == "registry":
        key = (detection.get("key") or "").strip()
        if not key:
            raise FormError("error.detection_registry")
        value_name = (detection.get("value_name") or "").strip() or None
        return [{"@odata.type": RULE_REGISTRY, "keyPath": key, "valueName": value_name, **base}]
    raise FormError("error.bad_detection")


def bump_rules(
    rules: list[dict], old_version: str, new_version: str, new_product_code: str = ""
) -> tuple[list[dict], int]:
    """Keep existing detection rules but move them to the new version.

    Version comparisons equal to the old version and MSI product codes are
    updated. Returns the rules and how many were changed.
    """
    changed = 0
    result = copy.deepcopy(rules)
    for rule in result:
        if rule.get("ruleType") != "detection":
            continue
        if rule.get("@odata.type") == RULE_PRODUCT and new_product_code:
            if rule.get("productCode") != new_product_code:
                rule["productCode"] = new_product_code
                changed += 1
            if rule.get("productVersion") and rule["productVersion"] == old_version:
                rule["productVersion"] = new_version
        elif (
            old_version
            and new_version
            and rule.get("operationType") in ("version", "string")
            and rule.get("comparisonValue") == old_version
        ):
            rule["comparisonValue"] = new_version
            changed += 1
    return result, changed


def _require(form: dict, key: str, error: str) -> str:
    value = str(form.get(key) or "").strip()
    if not value:
        raise FormError(error)
    return value


def _msi_information(form: dict, analysis: dict) -> dict | None:
    if analysis.get("kind") != "msi":
        return None
    msi = analysis.get("msi") or {}
    return {
        "productCode": msi.get("product_code", ""),
        "productVersion": analysis.get("version", ""),
        "upgradeCode": msi.get("upgrade_code") or None,
        "requiresReboot": False,
        "packageType": msi.get("package_type", "perMachine"),
        "productName": analysis.get("product_name") or form.get("display_name", ""),
        "publisher": analysis.get("publisher") or form.get("publisher", ""),
    }


def intunewin_name(setup_file: str) -> str:
    return setup_file.rsplit(".", 1)[0] + ".intunewin"


def _replace(form: dict) -> dict | None:
    return removal.clean_replace(form.get("replace"), str(form.get("version") or ""))


def _content_fields(form: dict, analysis: dict) -> dict:
    """Fields that change with every new installer."""
    replace = _replace(form)
    setup_file = analysis["file_name"]
    install = _require(form, "install_command", "error.install_required")
    if replace and replace["mode"] == "reinstall":
        # The real install command runs inside the wrapper, after the old version is removed.
        removal.render_replace_script(replace["config"], install)
        setup_file = removal.replace_script_name(replace["config"])
        install = removal.replace_install_command(replace["config"])
    fields = {
        "displayName": _require(form, "display_name", "error.name_required"),
        "displayVersion": str(form.get("version") or "").strip(),
        "fileName": intunewin_name(analysis["file_name"]),
        "setupFilePath": setup_file,
        "installCommandLine": install,
        "uninstallCommandLine": _require(form, "uninstall_command", "error.uninstall_required"),
        "msiInformation": _msi_information(form, analysis),
    }
    return fields


def _rules_for(form: dict, analysis: dict, existing: dict | None) -> list[dict]:
    detection = form.get("detection") or {}
    previous = app_rules(existing) if existing else []
    requirements = [rule for rule in previous if rule.get("ruleType") != "detection"]
    if detection.get("type") == "keep":
        if not existing:
            raise FormError("error.bad_detection")
        bumped, _ = bump_rules(
            previous,
            app_version(existing),
            str(form.get("version") or ""),
            (analysis.get("msi") or {}).get("product_code", ""),
        )
        return _with_replace(bumped, form)
    return _with_replace(requirements + detection_rules(detection), form)


def _with_replace(rules: list[dict], form: dict) -> list[dict]:
    """Add (or renew) the rule that limits the app to devices with an older version."""
    rules = [rule for rule in rules if not removal.is_tool_requirement(rule)]
    replace = _replace(form)
    if replace:
        rules.append(removal.requirement_rule(replace["config"]))
    return rules


def _advanced(form: dict) -> dict:
    advanced = form.get("advanced")
    if advanced is None:
        return {}
    if not isinstance(advanced, dict):
        raise FormError("error.bad_advanced")
    return advanced


def _positive(value: object, prop: str, maximum: int = INT32_MAX) -> int | None:
    """A whole number from 1 to ``maximum``; None for an empty field."""
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        # The length is checked first: converting an endless run of digits is an error of its own.
        if len(value) > 10 or not value.isascii() or not value.isdigit():
            raise FormError("error.advanced_number", prop)
        value = int(value)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise FormError("error.advanced_number", prop)
    return value


def _advanced_fields(form: dict, existing: dict | None) -> dict:
    """App properties the advanced section changes; nothing for what is left as it was.

    A requirement that was emptied is sent as null, which removes it.
    """
    advanced = _advanced(form)
    app = existing or {}
    fields: dict = {}
    for key, prop in REQUIREMENT_NUMBERS.items():
        if key not in advanced:
            continue
        wanted = _positive(advanced[key], prop)
        if wanted != (app.get(prop) or None):
            fields[prop] = wanted
    release = advanced.get("windows_release")
    current = app.get("minimumSupportedWindowsRelease") if existing else DEFAULT_WINDOWS_RELEASE
    # A release the tool does not know is kept on an app that already has it.
    if release not in (None, "") and release != current:
        if release not in WINDOWS_RELEASES:
            raise FormError("error.bad_windows_release")
        fields["minimumSupportedWindowsRelease"] = release
    allow = advanced.get("allow_uninstall")
    if allow is not None:
        if not isinstance(allow, bool):
            raise FormError("error.bad_advanced")
        if allow != bool(app.get("allowAvailableUninstall")):
            fields["allowAvailableUninstall"] = allow
    return fields


def _install_experience(form: dict, existing: dict | None) -> dict | None:
    """The install experience to send, or None when the form changes nothing.

    Graph replaces the whole object, so what the form does not cover is copied
    from the existing app.
    """
    current = (existing or {}).get("installExperience") or DEFAULT_INSTALL_EXPERIENCE
    wanted = dict(current)
    run_as = form.get("run_as")
    if run_as not in (None, ""):
        if run_as not in RUN_AS:
            raise FormError("error.bad_run_as")
        if run_as != (current.get("runAsAccount") or "system"):
            wanted["runAsAccount"] = run_as
    advanced = _advanced(form)
    restart = advanced.get("restart_behavior")
    if restart not in (None, ""):
        if restart not in RESTART_BEHAVIORS:
            raise FormError("error.bad_restart_behavior")
        if restart != (current.get("deviceRestartBehavior") or "basedOnReturnCode"):
            wanted["deviceRestartBehavior"] = restart
    if "max_run_time" in advanced:
        minutes = _positive(advanced["max_run_time"], "maxRunTimeInMinutes", MAX_RUN_TIME)
        if minutes is not None:
            wanted["maxRunTimeInMinutes"] = minutes
        elif (wanted.get("maxRunTimeInMinutes") or DEFAULT_MAX_RUN_TIME) != DEFAULT_MAX_RUN_TIME:
            # Emptied on an app that had its own value: back to what Intune does by default.
            wanted["maxRunTimeInMinutes"] = DEFAULT_MAX_RUN_TIME
    if existing is not None and wanted == current:
        return None
    # The object is sent whole: the account is said even when the app did not carry it.
    wanted.setdefault("runAsAccount", "system")
    return wanted


def new_app_body(form: dict, analysis: dict) -> dict:
    name = _require(form, "display_name", "error.name_required")
    body = {
        "@odata.type": WIN32,
        "description": str(form.get("description") or "").strip() or name,
        "publisher": _require(form, "publisher", "error.publisher_required"),
        "isFeatured": False,
        "installExperience": _install_experience(form, None),
        "applicableArchitectures": ARCHITECTURES.get(form.get("architecture", "any"), "x86,x64"),
        "minimumSupportedWindowsRelease": DEFAULT_WINDOWS_RELEASE,
        "returnCodes": copy.deepcopy(DEFAULT_RETURN_CODES),
        "rules": _rules_for(form, analysis, None),
    }
    body.update(_content_fields(form, analysis))
    body.update(_advanced_fields(form, None))
    return body


def _check_detection(form: dict, existing: dict | None) -> None:
    """The detection of the form alone: a replacement error belongs to its own field."""
    detection = form.get("detection") or {}
    if not isinstance(detection, dict):
        raise FormError("error.bad_detection")
    if detection.get("type") == "keep":
        if not existing:
            raise FormError("error.bad_detection")
        return
    detection_rules(detection)


def _check_replace(form: dict) -> None:
    """The "remove the older version first" settings, and the wrapper they need."""
    raw = form.get("replace")
    if raw is not None and not isinstance(raw, dict):
        raise removal.RemovalError("error.replace_bad_mode")
    replace = _replace(form)
    install = str(form.get("install_command") or "").strip()
    if replace and replace["mode"] == "reinstall" and install:
        removal.render_replace_script(replace["config"], install)


def missing_fields(form: dict, analysis: dict, existing: dict | None = None) -> list[dict]:
    """Every field the form still lacks or gets wrong, all at once.

    ``new_app_body``, ``clone_app_body`` and ``inplace_patch`` stop at the first error, which
    suits a person correcting a form field by field; an automation needs the whole list, to
    ask only for what is missing. Each item is ``{"field", "code", "detail"}``, in the order
    of the form. An empty list means the body can be built (``existing`` given: the update of
    that application, whose publisher is kept). It is not the whole check of a publication:
    the groups (``publish.check_rollout``), the protected list of a replacement
    (``publish.check_replace``) and the applications of the rules (``refuse_rule_app``) are
    ``PublishFlow.check``'s, which a caller still runs. A value of the wrong type is listed
    as ``error.bad_form`` rather than raised.
    """

    def architecture() -> None:
        if not isinstance(form.get("architecture", "any"), str):
            raise FormError("error.bad_form")

    checks: list[tuple[str, object]] = [
        ("display_name", lambda: _require(form, "display_name", "error.name_required")),
    ]
    if existing is None:
        checks.append(
            ("publisher", lambda: _require(form, "publisher", "error.publisher_required"))
        )
    checks += [
        ("install_command", lambda: _require(form, "install_command", "error.install_required")),
        (
            "uninstall_command",
            lambda: _require(form, "uninstall_command", "error.uninstall_required"),
        ),
        ("architecture", architecture),
        ("detection", lambda: _check_detection(form, existing)),
        ("run_as", lambda: _install_experience({"run_as": form.get("run_as")}, existing)),
        (
            "advanced",
            lambda: (
                _install_experience({**form, "run_as": None}, existing),
                _advanced_fields(form, existing),
            ),
        ),
        ("replace", lambda: _check_replace(form)),
    ]
    missing = []
    for field, check in checks:
        try:
            check()
        except (FormError, removal.RemovalError) as exc:
            missing.append(
                {"field": field, "code": str(exc), "detail": str(getattr(exc, "detail", ""))}
            )
        except (AttributeError, TypeError, KeyError):
            missing.append({"field": field, "code": "error.bad_form", "detail": ""})
    return missing


def clone_app_body(existing: dict, form: dict, analysis: dict) -> dict:
    """A new app that is a copy of ``existing`` with the new installer."""
    body = {key: copy.deepcopy(value) for key, value in existing.items() if key not in READ_ONLY}
    body["@odata.type"] = WIN32
    body["rules"] = _rules_for(form, analysis, existing)
    body.update(_content_fields(form, analysis))
    for key in ("description", "publisher"):
        value = str(form.get(key) or "").strip()
        if value:
            body[key] = value
    experience = _install_experience(form, existing)
    if experience is not None:
        body["installExperience"] = experience
    body.update(_advanced_fields(form, existing))
    if not body.get("largeIcon"):
        body.pop("largeIcon", None)
    return body


def inplace_patch(existing: dict, form: dict, analysis: dict, content_version: str) -> dict:
    """Changes applied to the existing app once the new content is committed."""
    patch = {"@odata.type": WIN32, "committedContentVersion": content_version}
    patch.update(_content_fields(form, analysis))
    patch["rules"] = _rules_for(form, analysis, existing)
    for key in ("description", "publisher"):
        value = str(form.get(key) or "").strip()
        if value:
            patch[key] = value
    experience = _install_experience(form, existing)
    if experience is not None:
        patch["installExperience"] = experience
    patch.update(_advanced_fields(form, existing))
    return patch


def advanced_patch(existing: dict, form: dict) -> dict | None:
    """The advanced settings alone, changed on an app whose installer stays as it is.

    Only what differs from ``existing`` is sent; None when nothing does.
    """
    if not isinstance(form.get("advanced"), dict):
        raise FormError("error.bad_advanced")
    # The account the app installs under is not an advanced setting: it is left alone.
    settings = {"advanced": form["advanced"]}
    patch = _advanced_fields(settings, existing)
    experience = _install_experience(settings, existing)
    if experience is not None:
        patch["installExperience"] = experience
    return {"@odata.type": WIN32, **patch} if patch else None


# --------------------------------------------------------------------------- form


def rename_for_version(name: str, old_version: str, new_version: str) -> str:
    """Replace the old version inside a display name by the new one.

    "7-Zip 23.01" with versions 23.01.00.0 -> 24.08.00.0 becomes "7-Zip 24.08":
    the name may carry only the first parts of the version.
    """
    old_parts, new_parts = old_version.split("."), new_version.split(".")
    if not old_version or not new_version:
        return name
    for count in range(len(old_parts), 1, -1):
        short = ".".join(old_parts[:count])
        if count <= len(new_parts) and re.search(rf"(?<![\d.]){re.escape(short)}(?![\d.])", name):
            return re.sub(
                rf"(?<![\d.]){re.escape(short)}(?![\d.])", ".".join(new_parts[:count]), name
            )
    return name


def default_name(analysis: dict) -> str:
    """Name proposed for a new app: product name, else the file name without extension."""
    return analysis.get("product_name") or analysis["file_name"].rsplit(".", 1)[0]


def propose_form(analysis: dict, existing: dict | None) -> dict:
    """Pre-fill the review form from the installer and, on update, the current app."""
    version = analysis.get("version", "")
    file_name = analysis["file_name"]
    warnings: list[str] = []
    if analysis.get("unread"):
        warnings.append("warning.exe_unread")
    if existing is None:
        if analysis["kind"] == "msi":
            detection = {"type": "msi", "product_code": analysis["msi"].get("product_code", "")}
        else:
            detection = {
                "type": "file",
                "path": "",
                "name": "",
                "operator": "version_ge",
                "value": version,
                "check32": False,
            }
        return {
            "display_name": default_name(analysis),
            "description": "",
            "publisher": analysis.get("publisher", ""),
            "version": version,
            "install_command": analysis.get("install_command", ""),
            "uninstall_command": analysis.get("uninstall_command", ""),
            "architecture": analysis.get("architecture", "any"),
            "run_as": "user"
            if (analysis.get("msi") or {}).get("package_type") == "perUser"
            else "system",
            "advanced": advanced_model(None),
            "detection": detection,
            "warnings": warnings,
        }

    old_version = app_version(existing)
    old_file = existing.get("setupFilePath") or ""
    name = existing.get("displayName", "")
    name = rename_for_version(name, old_version, version)

    install = existing.get("installCommandLine") or ""
    if old_file and old_file in install:
        install = install.replace(old_file, file_name)
    elif analysis["kind"] == "msi" and not install:
        install = analysis.get("install_command", "")
    elif old_file != file_name:
        warnings.append("warning.install_command_unchanged")

    uninstall = existing.get("uninstallCommandLine") or ""
    new_code = (analysis.get("msi") or {}).get("product_code", "")
    if new_code and _GUID.search(uninstall):
        uninstall = _GUID.sub(new_code, uninstall)
    elif new_code and not uninstall:
        uninstall = analysis.get("uninstall_command", "")

    detection = detection_model(app_rules(existing))
    if detection["type"] == "msi":
        if new_code:
            detection["product_code"] = new_code
        else:
            detection = {
                "type": "file",
                "path": "",
                "name": "",
                "operator": "version_ge",
                "value": version,
                "check32": False,
            }
            warnings.append("warning.detection_needs_review")
    elif detection["type"] in ("file", "registry"):
        if detection["operator"] == "version_ge" or (
            detection["operator"] == "string_eq" and detection["value"] == old_version
        ):
            detection["value"] = version
        elif detection["operator"] == "exists":
            warnings.append("warning.detection_exists_only")
    else:
        warnings.append("warning.detection_kept")

    return {
        "display_name": name,
        "description": existing.get("description", ""),
        "publisher": existing.get("publisher", ""),
        "version": version,
        "install_command": install,
        "uninstall_command": uninstall,
        "run_as": run_as_of(existing),
        "advanced": advanced_model(existing),
        "detection": detection,
        "warnings": warnings,
        "current_version": old_version,
    }


# --------------------------------------------------------------------------- assignments

_TARGETS = {
    "group": "#microsoft.graph.groupAssignmentTarget",
    "allDevices": "#microsoft.graph.allDevicesAssignmentTarget",
    "allUsers": "#microsoft.graph.allLicensedUsersAssignmentTarget",
}


def target_key(target: dict) -> str:
    """Identify what an assignment points at (Intune allows one per target)."""
    return (target.get("groupId") or target.get("@odata.type", "")).lower()


def assignment_for(target: dict, intent: str, notifications: str = "showAll") -> dict:
    graph_target: dict = {"@odata.type": _TARGETS[target["type"]]}
    if target["type"] == "group":
        graph_target["groupId"] = target["id"]
    settings: dict = {
        "@odata.type": "#microsoft.graph.win32LobAppAssignmentSettings",
        "notifications": notifications,
        "restartSettings": None,
        "installTimeSettings": None,
        "deliveryOptimizationPriority": "notConfigured",
    }
    if intent == "available":
        # Without this, people who installed an "available" app from the
        # Company Portal would stay on the superseded version.
        settings["autoUpdateSettings"] = {
            "@odata.type": "#microsoft.graph.win32LobAppAutoUpdateSettings",
            "autoUpdateSupersededAppsState": "enabled",
        }
    return {
        "@odata.type": ASSIGNMENT,
        "intent": intent,
        "target": graph_target,
        "settings": settings,
    }


def clean_assignment(assignment: dict) -> dict:
    """Strip what Graph adds when reading so an assignment can be sent again."""
    return {
        "@odata.type": ASSIGNMENT,
        "intent": assignment.get("intent", "required"),
        "target": copy.deepcopy(assignment.get("target") or {}),
        "settings": copy.deepcopy(assignment.get("settings")),
    }


def merge_assignments(current: list[dict], extra: list[dict]) -> list[dict]:
    """``current`` plus the ``extra`` ones whose target is not already assigned."""
    merged = [clean_assignment(item) for item in current]
    seen = {target_key(item["target"]) for item in merged}
    for item in extra:
        key = target_key(item["target"])
        if key not in seen:
            seen.add(key)
            merged.append(clean_assignment(item))
    return merged


EXCLUSION_TARGET = "#microsoft.graph.exclusionGroupAssignmentTarget"


def exclusions(current: list[dict]) -> list[dict]:
    """The exclusions among ``current`` (groups left out of the app), ready to send again."""
    return [
        clean_assignment(item)
        for item in current
        if (item.get("target") or {}).get("@odata.type") == EXCLUSION_TARGET
    ]


def keeping_exclusions(wanted: list[dict], kept: list[dict]) -> list[dict]:
    """``wanted``, plus the exclusions of ``kept`` on groups ``wanted`` does not target.

    Sending the assignments of an app replaces all of them, exclusions included (seen on a
    real tenant, December 2026): an exclusion added in the portal is lost unless it is sent
    again. A group ``wanted`` now targets is no longer left out.
    """
    taken = {target_key(item["target"]) for item in wanted}
    return [*wanted, *(item for item in kept if target_key(item["target"]) not in taken)]


def _left_alone_by_sync(assignment: dict) -> bool:
    """Removals and exclusions are managed elsewhere: a sync never touches them."""
    target = assignment.get("target") or {}
    return assignment.get("intent") == "uninstall" or target.get("@odata.type") == EXCLUSION_TARGET


def wanted_for_sync(pilot: list[dict], production: list[dict], current: list[dict]) -> list[dict]:
    """What a sync asks Intune to install, and for whom.

    While production is not live yet (pilot phase), only the pilot is wanted:
    production waits for Go to production. Afterwards, both.
    """
    current_keys = {target_key(item.get("target") or {}) for item in current}
    production_keys = {target_key(item["target"]) for item in production}
    production_live = bool(production_keys) and production_keys <= current_keys
    if pilot and not production_live:
        return merge_assignments([], pilot)
    return merge_assignments(pilot, production)


def sync_assignments(current: list[dict], wanted: list[dict]) -> dict:
    """Make the install assignments of an app match ``wanted``.

    Returns the full list to send (``result``) and what it ``added``, ``removed``
    and ``changed`` (same target, other intent). An assignment that already has the
    wanted intent is kept as it is, with its settings. Removals (uninstall) and
    exclusions are kept and never replaced.
    """
    kept = [clean_assignment(item) for item in current if _left_alone_by_sync(item)]
    installs = {
        target_key(item.get("target") or {}): item
        for item in current
        if not _left_alone_by_sync(item)
    }
    seen = {target_key(item["target"]) for item in kept}
    result, added, changed = list(kept), [], []
    for item in wanted:
        key = target_key(item["target"])
        if key in seen:
            continue
        seen.add(key)
        existing = installs.get(key)
        if existing is not None and existing.get("intent") == item.get("intent"):
            result.append(clean_assignment(existing))
            continue
        (added if existing is None else changed).append(clean_assignment(item))
        result.append(clean_assignment(item))
    removed = [clean_assignment(item) for key, item in installs.items() if key not in seen]
    return {"result": result, "added": added, "removed": removed, "changed": changed}


def uninstall_assignments(targets: list[dict]) -> list[dict]:
    """Assignments that remove the app from these targets, without a toast on the device."""
    return [assignment_for(target, "uninstall", notifications="hideAll") for target in targets]


def with_uninstall(current: list[dict], targets: list[dict]) -> list[dict]:
    """Current assignments of an app, with ``targets`` switched to uninstall.

    A target can only carry one intent: what it had before is replaced. Passing
    no target removes every uninstall assignment and keeps the rest.
    """
    wanted = uninstall_assignments(targets)
    replaced = {target_key(item["target"]) for item in wanted}
    kept = [
        clean_assignment(item)
        for item in current
        if target_key(item.get("target") or {}) not in replaced
        and (targets or item.get("intent") != "uninstall")
    ]
    return kept + wanted


def stage_assignments(stage: dict, notifications: str = "showAll") -> list[dict]:
    """Assignments of a stage; ``notifications`` is what the people on the devices see."""
    return [
        assignment_for(target, stage["intent"], notifications)
        for target in stage.get("targets", [])
    ]


def stage_is_live(stage: dict, assignments: list[dict]) -> bool:
    """True when every target of the stage is assigned on the app."""
    wanted = {target_key(item["target"]) for item in stage_assignments(stage)}
    current = {target_key(item.get("target") or {}) for item in assignments}
    return bool(wanted) and wanted <= current


def describe_assignment(assignment: dict) -> dict:
    target = assignment.get("target") or {}
    kind = target.get("@odata.type", "")
    simple = next((key for key, value in _TARGETS.items() if value == kind), "other")
    if kind == EXCLUSION_TARGET:
        simple = "exclusion"
    return {
        "intent": assignment.get("intent", ""),
        "type": simple,
        "id": target.get("groupId"),
        "notifications": (assignment.get("settings") or {}).get("notifications"),
    }


def older_versions(relationships: list[dict]) -> list[dict]:
    """Apps this app supersedes (its previous versions)."""
    return [
        item
        for item in relationships
        if item.get("@odata.type") == SUPERSEDENCE and item.get("targetType") == "child"
    ]


def outgoing_relationships(
    relationships: list[dict], without: set[str] | None = None
) -> list[dict]:
    """Relationships to send back through ``updateRelationships``.

    Only the ones this app owns (``child`` targets), minus the ids in ``without``.
    """
    without = without or set()
    result = []
    for item in relationships:
        if item.get("targetType") != "child" or item.get("targetId") in without:
            continue
        entry = {"@odata.type": item.get("@odata.type"), "targetId": item.get("targetId")}
        for key in ("supersedenceType", "dependencyType"):
            if item.get(key):
                entry[key] = item[key]
        result.append(entry)
    return result
