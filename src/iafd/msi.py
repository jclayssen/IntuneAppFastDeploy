"""Read the metadata of an MSI file without Windows.

An MSI is an OLE compound file. Table streams have mangled names, strings live
in a shared pool, and tables are stored column by column. Only the ``Property``
table and the summary information are needed here.
"""

from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

import olefile

_B64 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz._"
_CODEPAGES = {0: "cp1252", 65001: "utf-8", 932: "cp932", 936: "gbk", 949: "cp949", 950: "big5"}
# olefile reads a whole stream into memory when it opens it, and the package may have
# been built by anyone: streams larger than any real MSI needs are refused unread.
# The largest real packages (Office, Visual Studio) stay well under a tenth of these.
MAX_STREAM_BYTES = {
    "!_StringPool": 8 * 1024**2,  # 4 bytes per string: two million strings
    "!_StringData": 64 * 1024**2,
    "!Property": 4 * 1024**2,
}
MAX_SUMMARY_BYTES = 1024**2
# olefile loads the FAT and the whole directory chain when it opens a file, before the
# limits above apply: a crafted file can make that take memory several times its size,
# and time that grows with the square of it. The file is read in a process of its own,
# stopped past these limits (the memory one on Linux, where the tool runs): a hostile
# file stops that process, not the server with every session and job in it.
PARSE_SECONDS = 120
PARSE_MEMORY_BYTES = 1024**3


class MsiError(Exception):
    pass


_PRODUCT_CODE = re.compile(r"\{[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}")


def product_code(value: str) -> str:
    """The ProductCode of a package if it is a GUID, else "".

    It is read from a file anyone may have built and ends up in a command that
    Intune runs as SYSTEM: anything but a GUID is dropped.
    """
    value = (value or "").strip()
    return value if _PRODUCT_CODE.fullmatch(value) else ""


def decode_stream_name(name: str) -> str:
    out: list[str] = []
    for char in name:
        code = ord(char)
        if 0x3800 <= code < 0x4800:
            code -= 0x3800
            out.append(_B64[code & 0x3F])
            out.append(_B64[(code >> 6) & 0x3F])
        elif 0x4800 <= code < 0x4840:
            out.append(_B64[code - 0x4800])
        elif code == 0x4840:
            out.append("!")
        else:
            out.append(char)
    return "".join(out)


def _read_string_pool(pool: bytes, data: bytes) -> tuple[list[str], int]:
    """Return the strings (index 0 is the empty string) and the reference size."""
    if len(pool) < 4:
        raise MsiError("string pool missing")
    (header,) = struct.unpack_from("<I", pool, 0)
    ref_size = 3 if header & 0x80000000 else 2
    codepage = header & 0x7FFFFFFF
    encoding = _CODEPAGES.get(codepage, f"cp{codepage}")
    strings = [""]
    offset = 0
    position = 4
    while position + 4 <= len(pool):
        length, refs = struct.unpack_from("<HH", pool, position)
        position += 4
        if length == 0 and refs > 0 and position + 4 <= len(pool):
            # Strings over 64 KB: the high word of the length sits in this
            # entry's reference count and the low word in the next entry.
            low, _ = struct.unpack_from("<HH", pool, position)
            position += 4
            length = (refs << 16) | low
        raw = data[offset : offset + length]
        offset += length
        try:
            strings.append(raw.decode(encoding))
        except (LookupError, UnicodeDecodeError):
            strings.append(raw.decode("latin-1"))
    return strings, ref_size


def _read_ref(buffer: bytes, position: int, ref_size: int) -> int:
    if ref_size == 2:
        return struct.unpack_from("<H", buffer, position)[0]
    return buffer[position] | (buffer[position + 1] << 8) | (buffer[position + 2] << 16)


def _read_stream(ole: olefile.OleFileIO, streams: dict[str, list[str]], name: str) -> bytes:
    """Read one table stream, refusing it unread when it is larger than its limit."""
    if name not in streams:
        raise MsiError(f"missing MSI stream {name!r}")
    if ole.get_size(streams[name]) > MAX_STREAM_BYTES[name]:
        raise MsiError(f"MSI stream {name!r} too large")
    return ole.openstream(streams[name]).read()


def read_properties(path: Path) -> dict[str, str]:
    """Return the ``Property`` table of an MSI as a dictionary, read in a child process."""
    if not olefile.isOleFile(str(path)):
        raise MsiError("not an MSI file")
    command = [sys.executable, "-I", "-m", "iafd.msi", str(path), str(PARSE_MEMORY_BYTES)]
    try:
        done = subprocess.run(  # noqa: S603 - our own module, the path as one argument
            command, capture_output=True, timeout=PARSE_SECONDS, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise MsiError("reading the MSI took too long") from exc
    if done.returncode != 0:
        lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise MsiError(lines[-1][:200] if lines else "the MSI could not be read")
    try:
        properties = json.loads(done.stdout)
    except ValueError as exc:
        raise MsiError("the MSI could not be read") from exc
    if not isinstance(properties, dict):
        raise MsiError("the MSI could not be read")
    return {str(key): str(value) for key, value in properties.items()}


def _read_properties_here(path: Path) -> dict[str, str]:
    """The reading itself, in the child process (see ``read_properties``)."""
    with olefile.OleFileIO(str(path)) as ole:
        streams = {
            decode_stream_name(entry[0]): entry for entry in ole.listdir() if len(entry) == 1
        }
        pool = _read_stream(ole, streams, "!_StringPool")
        data = _read_stream(ole, streams, "!_StringData")
        table = _read_stream(ole, streams, "!Property")
        strings, ref_size = _read_string_pool(pool, data)
        rows = len(table) // (2 * ref_size)
        properties: dict[str, str] = {}
        for row in range(rows):
            key = _read_ref(table, row * ref_size, ref_size)
            value = _read_ref(table, (rows + row) * ref_size, ref_size)
            if 0 < key < len(strings) and value < len(strings):
                properties[strings[key]] = strings[value]
        template = ""
        try:
            if ole.get_size("\x05SummaryInformation") > MAX_SUMMARY_BYTES:
                raise MsiError("summary information too large")
            summary = ole.getproperties("\x05SummaryInformation")
            raw = summary.get(7, "")
            template = raw.decode("latin-1") if isinstance(raw, bytes) else str(raw)
        except Exception:  # noqa: BLE001 - summary info is optional
            template = ""
        properties["_Template"] = template
    return properties


def architecture_from_template(template: str) -> str:
    platform = template.split(";", 1)[0].strip().lower()
    if platform in ("x64", "amd64", "intel64"):
        return "x64"
    if platform == "arm64":
        return "arm64"
    return "x86"


def package_type(all_users: str | None) -> str:
    """Map the ALLUSERS property to the Intune package type."""
    if all_users == "1":
        return "perMachine"
    if all_users == "2":
        return "dualPurpose"
    return "perUser"


def _limit_memory(limit: int) -> None:
    """Cap the address space of this process (Linux, where the tool runs)."""
    if os.name == "posix":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


def _child(arguments: list[str]) -> int:
    """``python -m iafd.msi <path> <memory bytes>``: print the properties as JSON."""
    _limit_memory(int(arguments[1]))
    try:
        properties = _read_properties_here(Path(arguments[0]))
    except MsiError as exc:
        print(exc, file=sys.stderr)
        return 2
    except MemoryError:
        print("the MSI needs too much memory to be read", file=sys.stderr)
        return 3
    except Exception:  # noqa: BLE001 - the message may name the path: a plain one instead
        print("the MSI could not be read", file=sys.stderr)
        return 4
    print(json.dumps(properties))
    return 0


if __name__ == "__main__":
    sys.exit(_child(sys.argv[1:]))
