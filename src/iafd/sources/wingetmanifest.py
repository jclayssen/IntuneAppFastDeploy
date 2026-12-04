"""A winget package's installer, read from its manifests in the winget-pkgs repository.

Manifests live at ``manifests/<first character of the id, lowercase>/<id with each dot a
folder>/<version>/`` on GitHub: ``<Id>.yaml`` (the version manifest, naming the default
locale, or a single "singleton" manifest holding everything), ``<Id>.installer.yaml`` and
``<Id>.locale.<locale>.yaml``. Fields set at the root of the installer manifest apply to
every installer that does not set them itself.

YAML is read with a safe loader that also refuses aliases and keeps dates and decimal
numbers as the text they are (``DisplayVersion: 1.10`` stays "1.10"), each file is
capped at 1 MiB, and every value used is checked: the link must be https, the hash a
SHA-256, the identifier the one asked for, the texts are cleaned and cut.
"""

from __future__ import annotations

import re
from urllib.parse import quote

import yaml

from .. import winget
from . import Release, SourceError, language_rank, packaged_type
from .fetch import Fetcher, check_url

RAW = "https://raw.githubusercontent.com/microsoft/winget-pkgs/master/manifests"
HOSTS = ("raw.githubusercontent.com",)
MAX_MANIFEST = 1024 * 1024
_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}", re.ASCII)
_LOCALE = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8}){0,3}", re.ASCII)
_SHA256 = re.compile(r"[0-9A-Fa-f]{64}", re.ASCII)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_UNREADABLE = "error.source_unreadable"
# Installer fields that may be set once at the root of the manifest.
_INHERITED = (
    "InstallerType",
    "InstallerLocale",
    "Scope",
    "InstallerSwitches",
    "ProductCode",
    "AppsAndFeaturesEntries",
    "ExpectedReturnCodes",
    "ReleaseDate",
    "UpgradeBehavior",
    "ElevationRequirement",
    "MinimumOSVersion",
    "NestedInstallerType",
)
_ARCH_ORDER = {
    "x64": ("x64", "neutral", "x86"),
    "x86": ("x86", "neutral"),
    "arm64": ("arm64", "neutral", "x64", "x86"),
}
TEXT = 200


class _NoAliasLoader(yaml.SafeLoader):
    """Safe, and without anchors: a manifest needs none, and they can multiply a document.
    Floats and timestamps are not resolved: versions and dates stay text."""

    def compose_node(self, parent, index):  # type: ignore[override]
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("aliases are not accepted")
        return super().compose_node(parent, index)


_NoAliasLoader.yaml_implicit_resolvers = {
    first: [
        (tag, regexp)
        for tag, regexp in resolvers
        if tag not in ("tag:yaml.org,2002:float", "tag:yaml.org,2002:timestamp")
    ]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _load(raw: bytes) -> dict:
    try:
        data = yaml.load(raw.decode("utf-8-sig"), Loader=_NoAliasLoader)  # noqa: S506
    except (yaml.YAMLError, UnicodeDecodeError, RecursionError) as exc:
        raise SourceError(_UNREADABLE) from exc
    if not isinstance(data, dict):
        raise SourceError(_UNREADABLE)
    return data


def _text(value: object, limit: int = TEXT) -> str:
    """A scalar as clean text; a mapping or a list (an unquoted ``{GUID}``) gives ""."""
    if value is None or isinstance(value, dict | list):
        return ""
    return winget.clean_text(str(value), limit).strip()


def folder(package_id: str, version: str) -> str:
    try:
        winget.package_id(package_id)
    except ValueError as exc:
        raise SourceError("error.source_bad_id") from exc
    if not isinstance(version, str) or not _VERSION.fullmatch(version) or ".." in version:
        raise SourceError("error.source_bad_version")
    parts = [quote(part, safe="") for part in package_id.split(".")]
    return (
        f"{RAW}/{quote(package_id[0].lower(), safe='')}/{'/'.join(parts)}/{quote(version, safe='')}"
    )


def _fetch(fetcher: Fetcher, url: str) -> dict:
    return _load(fetcher.get(url, HOSTS, MAX_MANIFEST))


def manifests(package_id: str, version: str, fetcher: Fetcher) -> tuple[dict, dict]:
    """The installer manifest and the default-locale manifest (one dict twice for a
    singleton)."""
    base = folder(package_id, version)
    name = quote(package_id, safe="")
    head = _fetch(fetcher, f"{base}/{name}.yaml")
    _same_package(head, package_id)
    if str(head.get("ManifestType", "")).casefold() == "singleton":
        return head, head
    locale = str(head.get("DefaultLocale", ""))
    if not _LOCALE.fullmatch(locale):
        raise SourceError(_UNREADABLE)
    installer = _fetch(fetcher, f"{base}/{name}.installer.yaml")
    _same_package(installer, package_id)
    try:
        texts = _fetch(fetcher, f"{base}/{name}.locale.{quote(locale, safe='')}.yaml")
    except SourceError:
        texts = {}  # the descriptions are a nicety; the installer is what matters
    return installer, texts


def _same_package(manifest: dict, package_id: str) -> None:
    """A manifest that names another package is not read as this one."""
    found = manifest.get("PackageIdentifier")
    if found is not None and str(found).casefold() != package_id.casefold():
        raise SourceError(_UNREADABLE)


def installers(manifest: dict) -> list[dict]:
    """Each installer with the root fields it inherits."""
    given = manifest.get("Installers")
    if not isinstance(given, list):
        raise SourceError(_UNREADABLE)
    merged = []
    for entry in given:
        if not isinstance(entry, dict):
            continue
        item = {key: manifest[key] for key in _INHERITED if manifest.get(key) is not None}
        root_switches = manifest.get("InstallerSwitches")
        item.update({key: value for key, value in entry.items() if value is not None})
        if isinstance(root_switches, dict) and isinstance(entry.get("InstallerSwitches"), dict):
            item["InstallerSwitches"] = {**root_switches, **entry["InstallerSwitches"]}
        merged.append(item)
    return merged


def _usable(item: dict) -> bool:
    try:
        packaged_type(item.get("InstallerType"))
    except SourceError:
        return False
    return True


def _preference(locale: str, languages: tuple[str, ...]) -> int:
    """0 for every installer when no language is preferred; else the rank of its language,
    then an installer for every language, then one in a language not asked for."""
    if not languages:
        return 0
    found = language_rank(locale, languages)
    if found is not None:
        return found
    return 3 * len(languages) + (1 if locale else 0)


def pick(
    items: list[dict],
    architecture: str = "x64",
    scope: str = "machine",
    languages: tuple[str, ...] = (),
) -> dict:
    """The installer to package: the architecture asked (or one that runs there), machine
    scope first, then the preferred languages (``clean_languages``), an MSI before an EXE.
    Refused when only types the tool cannot package are offered."""
    architecture, scope = architecture.casefold(), scope.casefold()
    order = _ARCH_ORDER.get(architecture, (architecture, "neutral"))

    def rank(item: dict) -> tuple:
        arch = str(item.get("Architecture", "")).casefold()
        item_scope = str(item.get("Scope", "")).casefold()
        locale = str(item.get("InstallerLocale", "")).casefold()
        return (
            order.index(arch) if arch in order else len(order),
            0 if item_scope == scope else (1 if not item_scope else 2),
            _preference(locale, languages),
            0 if packaged_type(item.get("InstallerType")) == "msi" else 1,
            # An installer for every language, or in English, before one in another language.
            0 if locale in ("", "en-us") else (1 if locale.startswith("en") else 2),
        )

    usable = [item for item in items if _usable(item)]
    if not usable:
        kinds = sorted({_text(item.get("InstallerType"), 20) for item in items})
        raise SourceError("error.source_unsupported_type", ", ".join(kinds)[:80])
    candidates = [item for item in usable if str(item.get("Architecture", "")).casefold() in order]
    if not candidates:
        raise SourceError("error.source_no_installer", architecture)
    return min(candidates, key=rank)


def _switches(item: dict) -> dict:
    given = item.get("InstallerSwitches")
    if not isinstance(given, dict):
        return {}
    names = {"Silent": "silent", "SilentWithProgress": "silent_progress", "Custom": "custom"}
    return {names[key]: _text(value, 500) for key, value in given.items() if key in names and value}


def _arp(item: dict) -> list[dict]:
    entries = item.get("AppsAndFeaturesEntries")
    if not isinstance(entries, list):
        return []
    keys = {
        "DisplayName": "name",
        "Publisher": "publisher",
        "DisplayVersion": "version",
        "ProductCode": "product_code",
        "UpgradeCode": "upgrade_code",
    }
    return [
        {short: _text(entry.get(key)) for key, short in keys.items()}
        for entry in entries[:10]
        if isinstance(entry, dict)
    ]


def _return_codes(item: dict) -> list[dict]:
    codes = item.get("ExpectedReturnCodes")
    if not isinstance(codes, list):
        return []
    found = []
    for entry in codes[:20]:
        code = entry.get("InstallerReturnCode") if isinstance(entry, dict) else None
        if isinstance(code, int) and not isinstance(code, bool):
            found.append(
                {
                    "code": entry["InstallerReturnCode"],
                    "response": _text(entry.get("ReturnResponse"), 40),
                }
            )
    return found


def release(
    package_id: str,
    version: str,
    fetcher: Fetcher,
    architecture: str = "x64",
    scope: str = "machine",
    languages: tuple[str, ...] = (),
) -> Release:
    """The installer of ``package_id`` at ``version`` that the tool would package."""
    installer, texts = manifests(package_id, version, fetcher)
    item = pick(installers(installer), architecture, scope, languages)
    language = str(item.get("InstallerLocale", ""))
    url = str(item.get("InstallerUrl", ""))
    check_url(url, hosts=None)
    if not url.startswith("https://"):  # a vendor link on plain http is not taken
        raise SourceError("error.source_bad_url")
    sha256 = str(item.get("InstallerSha256", ""))
    if not _SHA256.fullmatch(sha256):
        raise SourceError("error.source_bad_hash")
    released = str(item.get("ReleaseDate", ""))
    hints = {
        "package_id": package_id,
        "winget_type": str(item.get("InstallerType", "")).casefold(),
        "architecture": str(item.get("Architecture", "")).casefold(),
        "scope": str(item.get("Scope", "")).casefold(),
        # "" when the installer is for every language (or does not say).
        "language": language if _LOCALE.fullmatch(language) else "",
        "product_code": _text(item.get("ProductCode")),
        "switches": _switches(item),
        "arp": _arp(item),
        "return_codes": _return_codes(item),
        "publisher": _text(texts.get("Publisher")),
        "name": _text(texts.get("PackageName")),
        "license": _text(texts.get("License")),
        "homepage": _text(texts.get("PackageUrl"), 500),
        "description": _text(texts.get("ShortDescription"), 500),
    }
    return Release(
        source="winget",
        version=version,
        url=url,
        sha256=sha256.casefold(),
        installer_type=packaged_type(item.get("InstallerType")),
        released_at=released if _DATE.fullmatch(released) else "",
        hints=hints,
    )
