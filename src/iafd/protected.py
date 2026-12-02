"""Software the tool refuses to remove from the devices.

Removing one of these breaks device management, security or Windows itself.
The list is enforced on the server: the interface cannot bypass it.

Add your own entries in ``config/protected.txt``, one per line: an exact name,
or ``re:`` followed by a regular expression. Lines starting with ``#`` are
comments. The built-in entries cannot be switched off.
"""

from __future__ import annotations

import re
import threading
import time
import unicodedata
from pathlib import Path

BUILT_IN = [
    # Intune and device management
    r"^microsoft intune management extension$",
    r"company portal|portail d'entreprise",
    r"^microsoft\.companyportal$",
    r"^microsoft update health tools$",
    r"^configuration manager client$",
    # Security
    r"defender",
    r"^windows security$",
    r"^microsoft\.sechealthui$",
    r"\blaps\b",
    # Windows itself and its runtimes
    r"^microsoft edge( update)?$",
    r"^microsoft edge webview2",
    r"^microsoft visual c\+\+ .*(redistributable|runtime)",
    r"^microsoft \.net\b",
    r"^microsoft windows desktop runtime",
    r"^microsoft asp\.net core",
    r"^windows (software development kit|driver|pc health check)",
    r"^microsoft\.(windowsstore|storepurchaseapp|desktopappinstaller|vclibs|net\.native|ui\.xaml)",
    r"^microsoft\.(windowsappruntime|aad\.brokerplugin|accountscontrol|lockapp|windows\.)",
    # Store packages that are parts of Windows (Start, taskbar, settings, printing)
    r"^microsoftwindows\.",
    r"^windows\.",
    # Microsoft 365
    r"^microsoft 365 apps",
    r"^microsoft office .*click-to-run",
    r"^office 16 click-to-run",
    r"^microsoft onedrive$",
    r"^microsoft teams meeting add-in",
    # Hardware drivers: a vendor, then anywhere after it a part. Anchored, and committed to
    # the first vendor word (atomic group): no vendor word holds another, so a part after
    # any vendor word is also after the first, and the check takes linear time where
    # searching from every vendor word took the square of the length. Line breaks count as
    # any other character: a name split over two lines is still protected.
    r"(?s)^(?>.*?(?:intel|nvidia|amd|realtek|qualcomm|synaptics|mediatek|broadcom)\b).*"
    r"(?:driver|pilote|chipset|graphics|audio|bluetooth|wireless|wi-fi|management engine"
    r"|serial io)",
]

_BUILT_IN = [re.compile(pattern, re.IGNORECASE) for pattern in BUILT_IN]
# Longer than any real program name (a removal refuses names over 300 characters), and
# entries of config/protected.txt may take time that grows faster than the length: such a
# name, as a device may report it, is not checked but taken as protected.
MAX_NAME = 300


# config/protected.txt compiled, per file: read again when it changes, and at least every
# ten seconds (a change of the same size within the precision of the file's time, as on a
# bind mount whose file times are coarse).
_EXTRA_TTL = 10
_extra: dict[Path, tuple[tuple, float, list[re.Pattern]]] = {}
_extra_lock = threading.Lock()


def load_extra(config_dir: Path) -> list[re.Pattern]:
    """Entries added by the administrator in ``config/protected.txt``."""
    path = config_dir / "protected.txt"
    try:
        info = path.stat()
    except OSError:
        return []
    stamp = (info.st_mtime_ns, info.st_size, info.st_ino)
    with _extra_lock:
        kept = _extra.get(path)
    if kept is not None and kept[0] == stamp and time.monotonic() - kept[1] < _EXTRA_TTL:
        return list(kept[2])  # a copy: a caller changing it changes nothing here
    patterns = _compile_extra(path)
    if patterns is None:
        # Not readable now (an editor saving it, say): the last list read stays in force,
        # and nothing is kept, so the next call reads the file again.
        return list(kept[2]) if kept is not None else []
    with _extra_lock:
        _extra[path] = (stamp, time.monotonic(), patterns)
    return list(patterns)


def _compile_extra(path: Path) -> list[re.Pattern] | None:
    """The entries of the file, or None when it cannot be read."""
    patterns: list[re.Pattern] = []
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return None
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            if line.lower().startswith("re:"):
                patterns.append(re.compile(line[3:].strip(), re.IGNORECASE))
            else:
                patterns.append(re.compile(f"^{re.escape(line)}$", re.IGNORECASE))
        except re.error:
            continue  # a broken line protects nothing, it must not break the tool
    return patterns


def is_protected(name: str, extra: list[re.Pattern] | None = None) -> bool:
    if len(name) > MAX_NAME:
        return True
    # Full-width letters and other compatibility forms are read as the plain name.
    name = unicodedata.normalize("NFKC", name).strip()
    return any(pattern.search(name) for pattern in [*_BUILT_IN, *(extra or [])])


def blocked(names: list[str], extra: list[re.Pattern] | None = None) -> list[str]:
    """The names of the list that must not be removed."""
    return [name for name in names if is_protected(name, extra)]
