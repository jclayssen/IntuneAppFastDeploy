"""Read the metadata of an EXE installer and guess which installer made it."""

from __future__ import annotations

import json
import mmap
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import pefile

from . import isolated

_MACHINES = {0x014C: "x86", 0x8664: "x64", 0xAA64: "arm64"}


@dataclass(frozen=True)
class InstallerType:
    key: str
    label: str
    install_args: str
    # Uninstall cannot be known from the file: this is only a hint for the user.
    uninstall_hint: str


INSTALLER_TYPES: dict[str, InstallerType] = {
    "inno": InstallerType(
        "inno",
        "Inno Setup",
        "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP-",
        r'"%ProgramFiles%\<App>\unins000.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART',
    ),
    "nsis": InstallerType("nsis", "NSIS", "/S", r'"%ProgramFiles%\<App>\uninstall.exe" /S'),
    "burn": InstallerType(
        "burn", "WiX Burn", "/quiet /norestart", "{setup} /uninstall /quiet /norestart"
    ),
    "installshield": InstallerType(
        "installshield",
        "InstallShield",
        '/s /v"/qn /norestart"',
        'msiexec /x "{ProductCode}" /qn /norestart',
    ),
    "advanced": InstallerType(
        "advanced",
        "Advanced Installer",
        "/exenoui /qn /norestart",
        'msiexec /x "{ProductCode}" /qn /norestart',
    ),
    "squirrel": InstallerType(
        "squirrel",
        "Squirrel",
        "--silent",
        r'"%LocalAppData%\<App>\Update.exe" --uninstall -s',
    ),
}

# Order matters: the first match wins.
_SIGNATURES: list[tuple[str, tuple[bytes, ...]]] = [
    ("inno", (b"Inno Setup Setup Data", b"JR.Inno.Setup")),
    ("nsis", (b"Nullsoft.NSIS", b"NullsoftInst")),
    ("squirrel", (b"SquirrelSetup", b"Squirrel.Windows")),
    ("advanced", (b"Advanced Installer",)),
    ("installshield", (b"InstallShield",)),
]


# Every signature in one expression: the file is read once, not once per needle.
# Where the signatures are looked for: the start of the file (the setup program, its
# resources, the data it unpacks first) and its end. Every byte of an installer of
# several GB, once per signature, held the server for a long time; outside these two
# parts the type is left unknown, which only means no silent switch is proposed.
HEAD_BYTES = 64 * 1024**2
TAIL_BYTES = 16 * 1024**2
# pefile parses the resources of a file anyone may have built, and some version resources
# take it time and memory that grow faster than the file. It runs in a process of its
# own, stopped past these limits (the memory one on Linux, where the tool runs, and only
# for what it allocates: the installer itself is mapped read only, whatever its size).
# Past them the EXE is analysed as one without version information.
PARSE_SECONDS = 60
PARSE_MEMORY_BYTES = 1024**3


@dataclass
class ExeInfo:
    product_name: str = ""
    publisher: str = ""
    version: str = ""
    architecture: str = "x86"
    installer_type: str | None = None


def _clean_version(value: str) -> str:
    return value.replace(", ", ".").replace(",", ".").strip().split(" ", 1)[0]


def _detect_type(path: Path, pe: pefile.PE) -> str | None:
    if any(section.Name.rstrip(b"\x00") == b".wixburn" for section in pe.sections):
        return "burn"
    size = path.stat().st_size
    if size == 0:
        return None
    parts = [(0, min(size, HEAD_BYTES))]
    if size > HEAD_BYTES:
        parts.append((max(HEAD_BYTES, size - TAIL_BYTES), size))
    with path.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        # The order of _SIGNATURES decides, not the place in the file.
        for key, needles in _SIGNATURES:
            for needle in needles:
                if any(data.find(needle, start, end) != -1 for start, end in parts):
                    return key
    return None


def read_exe(path: Path) -> ExeInfo:
    """The metadata of an EXE, read in a child process (see ``PARSE_SECONDS``).

    A file the child cannot read in time, or at all, gives an empty ``ExeInfo``: the
    analysis goes on without version information, as for a file that is not a PE.
    """
    try:
        answer = json.loads(isolated.run(_command(path), PARSE_SECONDS))
    except (isolated.ChildError, ValueError):
        return ExeInfo()
    return _from_answer(answer)


def _command(path: Path) -> list[str]:
    return isolated.command("iafd.exe", path, PARSE_MEMORY_BYTES)


def _from_answer(answer: object) -> ExeInfo:
    """The child's answer, checked field by field: nothing else is taken from it."""
    if not isinstance(answer, dict):
        return ExeInfo()
    texts = {
        key: answer.get(key)
        for key in ("product_name", "publisher", "version", "architecture")
        if isinstance(answer.get(key), str)
    }
    installer_type = answer.get("installer_type")
    if texts.get("architecture") not in _MACHINES.values():
        return ExeInfo()
    if installer_type is not None and installer_type not in INSTALLER_TYPES:
        return ExeInfo()
    return ExeInfo(**texts, installer_type=installer_type)


def _read_here(path: Path) -> ExeInfo:
    """The reading itself, in the child process (see ``read_exe``)."""
    info = ExeInfo()
    if path.stat().st_size == 0:
        return info
    with path.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        # Mapped read only: pefile maps a file it opens itself as private and writable,
        # which the memory limit would count whole.
        try:
            pe = pefile.PE(data=data, fast_load=True)
        except pefile.PEFormatError:
            return info
        try:
            _read_pe(path, pe, info)
        finally:
            pe.close()
    return info


def _read_pe(path: Path, pe: pefile.PE, info: ExeInfo) -> None:
    info.architecture = _MACHINES.get(pe.FILE_HEADER.Machine, "x86")
    pe.parse_data_directories(
        directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]]
    )
    strings: dict[str, str] = {}
    for file_info in getattr(pe, "FileInfo", []) or []:
        for entry in file_info:
            for table in getattr(entry, "StringTable", []) or []:
                for key, value in table.entries.items():
                    strings[key.decode("utf-8", "replace")] = value.decode(
                        "utf-8", "replace"
                    ).strip()
    info.product_name = strings.get("ProductName") or strings.get("FileDescription", "")
    info.publisher = strings.get("CompanyName", "")
    info.version = _clean_version(strings.get("ProductVersion") or strings.get("FileVersion", ""))
    if not info.version and hasattr(pe, "VS_FIXEDFILEINFO"):
        fixed = pe.VS_FIXEDFILEINFO[0]
        info.version = (
            f"{fixed.FileVersionMS >> 16}.{fixed.FileVersionMS & 0xFFFF}"
            f".{fixed.FileVersionLS >> 16}.{fixed.FileVersionLS & 0xFFFF}"
        )
    info.installer_type = _detect_type(path, pe)


def _child(arguments: list[str]) -> int:
    """``python -m iafd.exe <path> <memory bytes>``: print the metadata as JSON."""
    isolated.limit_memory(int(arguments[1]), heap_only=True)
    try:
        info = _read_here(Path(arguments[0]))
    except MemoryError:
        print("the EXE needs too much memory to be read", file=sys.stderr)
        return 3
    except Exception:  # noqa: BLE001 - the message may name the path: a plain one instead
        print("the EXE could not be read", file=sys.stderr)
        return 4
    print(json.dumps(asdict(info)))
    return 0


if __name__ == "__main__":
    sys.exit(_child(sys.argv[1:]))
