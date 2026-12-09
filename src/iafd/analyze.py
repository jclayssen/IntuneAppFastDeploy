"""Turn a downloaded installer into the settings Intune needs."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import exe, msi
from .download import DownloadResult


@dataclass
class Analysis:
    kind: str  # "msi" or "exe"
    file_name: str
    size: int
    sha256: str
    product_name: str = ""
    publisher: str = ""
    version: str = ""
    architecture: str = "x64"  # "x64", "x86", "arm64" or "any" (unknown: allow x86 and x64)
    install_command: str = ""
    uninstall_command: str = ""
    uninstall_hint: str = ""
    installer_type: str | None = None
    installer_label: str | None = None
    msi: dict[str, str] = field(default_factory=dict)
    # The metadata of the EXE could not be read: the review screen asks for a check.
    unread: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


# Text read from an installer anyone may have built, shown and sent back on every poll
# of the job: no real product name, publisher or version is this long.
MAX_TEXT = 256
_GUID = re.compile(r"\{[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}")


def _clip(value: object) -> str:
    # Control characters (C0, DEL, C1) show nothing or break a line: an escape sequence
    # in a log, a second line in a field. They are dropped before the text is cut.
    text = "".join(char for char in str(value or "") if unicodedata.category(char) != "Cc")
    return text.strip()[:MAX_TEXT]


def analyze(result: DownloadResult) -> Analysis:
    path: Path = result.path
    kind = "msi" if result.file_name.lower().endswith(".msi") else "exe"
    analysis = Analysis(
        kind=kind, file_name=result.file_name, size=result.size, sha256=result.sha256
    )
    if kind == "msi":
        properties = msi.read_properties(path)
        product_code = msi.product_code(properties.get("ProductCode", ""))
        upgrade_code = str(properties.get("UpgradeCode") or "").strip()
        analysis.product_name = _clip(properties.get("ProductName"))
        analysis.publisher = _clip(properties.get("Manufacturer"))
        analysis.version = _clip(properties.get("ProductVersion"))
        analysis.architecture = msi.architecture_from_template(properties.get("_Template", ""))
        analysis.install_command = f'msiexec /i "{result.file_name}" /qn /norestart'
        if product_code:
            analysis.uninstall_command = f'msiexec /x "{product_code}" /qn /norestart'
        analysis.installer_label = "Windows Installer (MSI)"
        analysis.msi = {
            "product_code": product_code,
            # Written into the .intunewin and compared with other apps: a GUID or nothing.
            "upgrade_code": upgrade_code if _GUID.fullmatch(upgrade_code) else "",
            "package_type": msi.package_type(properties.get("ALLUSERS")),
        }
    else:
        info = exe.read_exe(path)
        analysis.product_name = _clip(info.product_name)
        analysis.publisher = _clip(info.publisher)
        analysis.version = _clip(info.version)
        # A 32-bit setup stub often installs a 64-bit program, so "x86" proves nothing;
        # an unread file proves nothing either: x86 and x64, the choice left on the form.
        analysis.architecture = (
            info.architecture if info.architecture in ("x64", "arm64") else "any"
        )
        analysis.unread = info.unread
        analysis.installer_type = info.installer_type
        kind_info = exe.INSTALLER_TYPES.get(info.installer_type or "")
        if kind_info:
            analysis.installer_label = kind_info.label
            analysis.install_command = f'"{result.file_name}" {kind_info.install_args}'
            analysis.uninstall_hint = kind_info.uninstall_hint.replace(
                "{setup}", f'"{result.file_name}"'
            )
        else:
            analysis.install_command = f'"{result.file_name}"'
    return analysis
