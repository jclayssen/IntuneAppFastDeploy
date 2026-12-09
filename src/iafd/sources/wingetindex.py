"""Searching the winget community catalog without winget.

The catalog is published as a pre-indexed package (``source2.msix``): a zip holding a
SQLite database, ``Public/index.db``. It is downloaded at most once a day into the work
folder, only that member is unpacked (with a size cap), and the database is opened read
only. The tables read are those of the V2 schema of winget-cli
(``src/AppInstallerRepositoryCore/Microsoft/Schema/2_0``): ``packages`` (``id``, ``name``,
``moniker``, ``latest_version``), and when present ``norm_names2``, ``norm_publishers2``
and ``productcodes2`` (each ``<value>, package``). A table missing in a later schema is
left out of the search instead of breaking it. The published catalog was checked on
2026-12-04: schema 2.1, 16 661 packages, a 4 MB package holding a 9 MB database.

winget stores names and publishers normalised: lower case, letters and digits only, with
the architecture added (``7zip``, ``7zip(X64)``, ``notepadteam``). Product codes are in
lower case and also hold the names of the uninstall entries (``mozilla firefox``).

The package carries Microsoft's signature (``AppxSignature.p7x``), which is not checked:
the copy is trusted because it comes over HTTPS from the CDN host alone.

The database comes from Microsoft's CDN but is still read as untrusted: ``packages`` must
be a plain table, the schema is not trusted (no view or trigger runs), only the known
tables can be read, and a query that runs too long is stopped. When a day's refresh
fails, yesterday's copy keeps answering.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
import zipfile
import zlib
from collections.abc import Callable
from pathlib import Path

from .. import winget
from . import SourceError
from .fetch import Fetcher

log = logging.getLogger("iafd.sources")

INDEX_URL = "https://cdn.winget.microsoft.com/cache/source2.msix"
INDEX_HOSTS = ("cdn.winget.microsoft.com",)
MEMBER = "Public/index.db"
# 4 MB and 9 MB on 2026-12-04: room for the catalog to grow many times over.
MAX_PACKAGE = 64 * 1024 * 1024  # the msix as downloaded
MAX_DATABASE = 256 * 1024 * 1024  # index.db once unpacked
DOWNLOAD_DEADLINE = 900.0
CACHE_SECONDS = 24 * 3600
QUERY_MIN, QUERY_MAX = 2, 100
MAX_WORDS = 6
RESULTS = 25
MAX_EDITIONS = 1000  # packages of one software: Firefox has about 300 (3 channels × 100)
# The last part of a language package's id, and the language its name ends with.
_LANGUAGE_PART = re.compile(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,2}", re.ASCII)
_NAMED_LANGUAGE = re.compile(r"\(([a-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,2})\)\s*$", re.ASCII)
_CANDIDATES = 300  # rows read, best first, before the final ranking
_MAX_STEPS = 50_000_000  # SQLite virtual-machine steps for one query
_UNREADABLE = "error.source_index_unreadable"
# Optional tables of normalised values each word is looked for in: (table, column).
_WORD_TABLES = (("norm_names2", "norm_name"), ("norm_publishers2", "norm_publisher"))
# Optional table the whole query is compared with, exactly: (table, column).
_CODES = ("productcodes2", "productcode")
_READABLE = {"packages", "sqlite_master", _CODES[0], *(table for table, _ in _WORD_TABLES)}
# One lock per folder, for every WingetIndex of the process.
_LOCKS: dict[Path, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(folder: Path) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(folder.resolve(), threading.Lock())


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _normalized(text: str) -> str:
    """Letters and digits only, folded: how winget stores names and publishers."""
    return "".join(char for char in text.casefold() if char.isalnum())


def _words(query: str) -> list[str]:
    """The words of a query that hold a letter or a digit, each once, at most ``MAX_WORDS``."""
    words = [word for word in query.casefold().split() if _normalized(word)]
    return list(dict.fromkeys(words))[:MAX_WORDS]


def _authorize(action: int, first, second, _database, _trigger) -> int:
    """Only reads of the known tables, and the functions the search uses."""
    if action == sqlite3.SQLITE_READ:
        return sqlite3.SQLITE_OK if first in _READABLE else sqlite3.SQLITE_DENY
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA and first in ("table_info", "trusted_schema"):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


class WingetIndex:
    def __init__(self, work_dir: Path, fetcher: Fetcher) -> None:
        self.folder = work_dir / "winget-index"
        self.fetcher = fetcher
        self.clock: Callable[[], float] = time.time
        self._lock = _lock_for(self.folder)

    @property
    def database(self) -> Path:
        return self.folder / "index.db"

    def _fresh(self) -> bool:
        try:
            age = self.clock() - self.database.stat().st_mtime
        except OSError:
            return False
        return 0 <= age < CACHE_SECONDS

    def _temp(self, suffix: str) -> Path:
        handle, name = tempfile.mkstemp(dir=self.folder, prefix=".index-", suffix=suffix)
        os.close(handle)
        return Path(name)

    def _refresh(self) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            package = self._temp(".msix")
            unpacked = self._temp(".db")
        except OSError as exc:
            raise SourceError("error.source_failed", type(exc).__name__) from exc
        try:
            self.fetcher.get_to_file(
                INDEX_URL, INDEX_HOSTS, MAX_PACKAGE, package, DOWNLOAD_DEADLINE
            )
            self._unpack(package, unpacked)
            self._check(unpacked)
            os.replace(unpacked, self.database)
            # The age of the copy is the time it was fetched, whatever the clock of the zip.
            now = self.clock()
            os.utime(self.database, (now, now))
        except OSError as exc:
            raise SourceError("error.source_failed", type(exc).__name__) from exc
        finally:
            package.unlink(missing_ok=True)
            unpacked.unlink(missing_ok=True)

    @staticmethod
    def _unpack(package: Path, dest: Path) -> None:
        try:
            with zipfile.ZipFile(package) as archive:
                try:
                    info = archive.getinfo(MEMBER)  # that exact name, nothing else is read
                except KeyError as exc:
                    raise SourceError(_UNREADABLE) from exc
                if info.file_size > MAX_DATABASE:
                    raise SourceError("error.too_large")
                written = 0
                with archive.open(info) as source, dest.open("wb") as out:
                    while chunk := source.read(1024 * 1024):
                        written += len(chunk)
                        if written > MAX_DATABASE:  # a size that lied in the zip header
                            raise SourceError("error.too_large")
                        out.write(chunk)
        except (
            zipfile.BadZipFile,
            zlib.error,
            EOFError,
            RuntimeError,  # an encrypted member
            NotImplementedError,  # a compression method zipfile does not know
        ) as exc:
            raise SourceError(_UNREADABLE) from exc

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
        try:
            db = sqlite3.connect(uri, uri=True, check_same_thread=False)
            db.execute("PRAGMA trusted_schema = OFF")
        except sqlite3.Error as exc:
            raise SourceError(_UNREADABLE) from exc
        db.set_authorizer(_authorize)
        steps = {"left": _MAX_STEPS // 1000}

        def progress() -> int:
            steps["left"] -= 1
            return 1 if steps["left"] < 0 else 0  # non-zero stops the query

        db.set_progress_handler(progress, 1000)
        return db

    def _check(self, path: Path) -> None:
        db = self._connect(path)
        try:
            kind = db.execute("SELECT type FROM sqlite_master WHERE name = 'packages'").fetchone()
            columns = {row[1] for row in db.execute("PRAGMA table_info(packages)")}
        except sqlite3.Error as exc:
            raise SourceError(_UNREADABLE) from exc
        finally:
            db.close()
        if kind is None or kind[0] != "table" or not {"id", "name", "latest_version"} <= columns:
            raise SourceError(_UNREADABLE)

    def _open(self) -> sqlite3.Connection:
        with self._lock:
            if not self._fresh():
                try:
                    self._refresh()
                except SourceError as exc:
                    if not self.database.exists():
                        raise
                    log.warning(
                        "winget catalog not refreshed (%s): yesterday's copy is used", exc.code
                    )
        return self._connect(self.database)

    @staticmethod
    def _tables(db: sqlite3.Connection) -> set[str]:
        return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def search(self, query: str) -> list[dict]:
        """Up to 25 packages where every word of the query is found in the id, the name,
        the moniker, a normalised name or the publisher, or whose product code is the whole
        query. Best first: exact id, exact name or moniker, id or name that starts with the
        query; then the shortest id, so ``Mozilla.Firefox`` comes before its hundred
        language packages."""
        query = str(query or "").strip()
        if not QUERY_MIN <= len(query) <= QUERY_MAX:
            return []
        words = _words(query)
        if not words:
            return []
        folded = query.casefold()
        escaped = _escape_like(folded)
        params = {
            "prefix": f"{escaped}%",
            "suffix": f"%.{escaped}",
            "exact": folded,
        }
        db = self._open()
        try:
            tables = self._tables(db)
            matches = []
            for number, word in enumerate(words):
                params[f"like{number}"] = f"%{_escape_like(word)}%"
                params[f"nlike{number}"] = f"%{_escape_like(_normalized(word))}%"
                # Parameter, table and column names are built here, never from the query,
                # which only reaches SQLite as bound parameters.
                tests = [
                    f"lower(p.id) LIKE :like{number} ESCAPE '\\'",
                    f"lower(p.name) LIKE :like{number} ESCAPE '\\'",
                    f"lower(coalesce(p.moniker, '')) LIKE :like{number} ESCAPE '\\'",
                ]
                # A single letter is in almost every normalised name or publisher.
                if len(_normalized(word)) >= 2:
                    tests += [
                        f"p.rowid IN (SELECT package FROM {table}"  # noqa: S608
                        f" WHERE lower({column}) LIKE :nlike{number} ESCAPE '\\')"
                        for table, column in _WORD_TABLES
                        if table in tables
                    ]
                matches.append("(" + " OR ".join(tests) + ")")
            where = "(" + " AND ".join(matches) + ")"
            if _CODES[0] in tables:
                table, column = _CODES
                where += (
                    f" OR p.rowid IN (SELECT package FROM {table}"  # noqa: S608
                    f" WHERE lower({column}) = :exact)"
                )
            sql = (
                "SELECT p.id, p.name, p.moniker, p.latest_version FROM packages p WHERE "  # noqa: S608
                + where
                + " ORDER BY CASE"
                " WHEN lower(p.id) = :exact THEN 0"
                " WHEN lower(coalesce(p.moniker, '')) = :exact OR lower(p.name) = :exact THEN 1"
                " WHEN lower(p.id) LIKE :prefix ESCAPE '\\' OR lower(p.id) LIKE :suffix ESCAPE '\\'"
                " THEN 2"
                " WHEN lower(p.name) LIKE :prefix ESCAPE '\\' THEN 3"
                " ELSE 4 END, length(p.id), lower(p.name), p.id"
                f" LIMIT {_CANDIDATES}"
            )
            rows = db.execute(sql, params).fetchall()
        except sqlite3.Error as exc:
            raise SourceError(_UNREADABLE) from exc
        finally:
            db.close()
        return [_row(row) for row in rows][:RESULTS]

    def by_names(self, names: list[str]) -> dict[str, dict]:
        """The package whose normalised name is that of each software name, when there is
        one (the shortest id first): ``{name: package}``. A name is compared without its
        version and its architecture (``7-Zip 24.09 (x64)`` is ``7zip``), the way winget
        stores names, so the match is approximate."""
        wanted: dict[str, list[str]] = {}
        for name in names[:MAX_NAMES]:
            key = software_key(name)
            if len(key) >= 2:
                wanted.setdefault(key, []).append(name)
        if not wanted:
            return {}
        keys = list(wanted)
        # The copy there is (even an old one): a page of the inventory never waits for a
        # download of the catalog.
        if not self.database.exists():
            return {}
        db = self._connect(self.database)
        try:
            if "norm_names2" not in self._tables(db):
                return {}
            # Stored names are folded already: compared as they are, through the table's key.
            rows = db.execute(
                "SELECT n.norm_name, p.id, p.name, p.moniker, p.latest_version"  # noqa: S608
                " FROM norm_names2 n JOIN packages p ON p.rowid = n.package"
                " WHERE n.norm_name IN (" + ",".join("?" * len(keys)) + ")"
                " ORDER BY length(p.id), p.id LIMIT 2000",
                keys,
            ).fetchall()
        except sqlite3.Error as exc:
            raise SourceError(_UNREADABLE) from exc
        finally:
            db.close()
        found: dict[str, dict] = {}
        for key, *package in rows:
            for name in wanted.get(key, []):
                found.setdefault(name, _row(tuple(package)))
        return found

    def lookup(self, package_id: str) -> dict | None:
        """The package of that id (any case), or None."""
        db = self._open()
        try:
            row = db.execute(
                "SELECT id, name, moniker, latest_version FROM packages WHERE lower(id) = ?",
                (str(package_id).casefold(),),
            ).fetchone()
        except sqlite3.Error as exc:
            raise SourceError(_UNREADABLE) from exc
        finally:
            db.close()
        return _row(row) if row else None

    def editions(self, package_id: str) -> dict | None:
        """The other packages of the same software that winget lists apart: its channels
        (``Mozilla.Firefox.ESR``, ``Mozilla.Firefox.DeveloperEdition``) and the languages
        of the channel of ``package_id`` (``Mozilla.Firefox.fr``). None for an unknown id.

        ``{"channel", "language", "truncated", "channels": [{id, name, version}],
        "languages": [{code, id, version}]}``; ``languages`` is empty when the software has
        no language packages, and then ``language`` is "".

        The software is the shortest id of the catalog that ``package_id`` starts with (two
        parts at least): ``Foo.Bar.Baz`` lists ``Foo.Bar`` and its other packages as
        channels, even when they are other software. A family of more than
        ``MAX_EDITIONS`` packages is cut, longest ids first (``truncated``); the asked
        package and its channel are always kept.
        """
        wanted = str(package_id or "").strip()
        parts = wanted.split(".")
        if not 0 < len(wanted) <= 128 or len(parts) < 2:
            return None
        prefixes = [".".join(parts[:count]).casefold() for count in range(2, len(parts) + 1)]
        db = self._open()
        try:
            known = db.execute(
                "SELECT id FROM packages WHERE lower(id) IN ("  # noqa: S608
                + ",".join("?" * len(prefixes))
                + ") ORDER BY length(id) LIMIT 1",
                prefixes,
            ).fetchone()
            if known is None:
                return None
            root = str(known[0]).casefold()
            rows = db.execute(
                "SELECT id, name, latest_version FROM packages"
                " WHERE lower(id) = ? OR lower(id) LIKE ? ESCAPE '\\'"
                " ORDER BY length(id), lower(id) LIMIT ?",
                (root, _escape_like(root) + ".%", MAX_EDITIONS + 1),
            ).fetchall()
            truncated = len(rows) > MAX_EDITIONS
            if truncated:
                rows = (
                    rows[:MAX_EDITIONS]
                    + db.execute(
                        "SELECT id, name, latest_version FROM packages WHERE lower(id) IN (?, ?)",
                        (prefixes[-1], ".".join(parts[:-1]).casefold()),
                    ).fetchall()
                )
        except sqlite3.Error as exc:
            raise SourceError(_UNREADABLE) from exc
        finally:
            db.close()
        return _editions(rows, wanted, truncated)


def _language_part(package_id: str, name: str) -> str:
    """The language a package id ends with (``Mozilla.Firefox.fr`` → ``fr``) when its name
    says the same in brackets (``Mozilla Firefox (fr)``); "" otherwise, so that
    ``Vendor.Tool.cli`` stays a channel."""
    last = package_id.rsplit(".", 1)[-1]
    if package_id.count(".") < 2 or not _LANGUAGE_PART.fullmatch(last):
        return ""
    named = _NAMED_LANGUAGE.search(name)
    return last if named and named.group(1).casefold() == last.casefold() else ""


def _split(packages: dict[str, dict]) -> tuple[list[dict], dict[str, list[dict]]]:
    """The channels, shortest id first, and the language packages of each channel, by the
    folded id of the channel. A language package needs its channel in ``packages``."""
    channels: list[dict] = []
    languages: dict[str, list[dict]] = {}
    for key, item in packages.items():
        code = _language_part(item["id"], item["name"])
        parent = key.rsplit(".", 1)[0]
        if code and parent in packages:
            languages.setdefault(parent, []).append({"code": code, **item})
        else:
            channels.append(item)
    channels.sort(key=lambda item: (len(item["id"]), item["id"].casefold()))
    return channels, languages


def _languages_of(channel: dict, packages: list[dict]) -> list[dict]:
    """The language packages of a channel by code, the channel first when its name gives
    its language (``Mozilla Firefox (en-US)``); none when it has no language packages."""
    found = sorted(packages, key=lambda item: item["code"].casefold())
    named = _NAMED_LANGUAGE.search(channel["name"])
    if found and named:
        found.insert(0, {"code": named.group(1), **channel})
    return found


def _editions(rows: list[tuple], wanted: str, truncated: bool) -> dict | None:
    packages = {str(row[0]).casefold(): _edition(row) for row in rows}
    asked = packages.get(wanted.casefold())
    if asked is None:
        return None
    channels, languages = _split(packages)
    code = _language_part(asked["id"], asked["name"])
    parent = packages.get(asked["id"].casefold().rsplit(".", 1)[0]) if code else None
    channel = parent or asked
    found = _languages_of(channel, languages.get(channel["id"].casefold(), []))
    own = found[0]["code"] if found and found[0]["id"] == channel["id"] else ""
    return {
        "channel": channel["id"],
        "language": (code if parent else "") or own,
        "truncated": truncated,
        "channels": [{key: item[key] for key in ("id", "name", "version")} for item in channels],
        "languages": [{key: item[key] for key in ("code", "id", "version")} for item in found],
    }


def _edition(row: tuple) -> dict:
    return {
        "id": winget.clean_text(str(row[0]), 128),
        "name": winget.clean_text(str(row[1]), 200),
        "version": winget.clean_text(str(row[2]), 64),
    }


# A version (24.09, 8.7.0.1), and a short text in brackets (an architecture is left out):
# both linear, on a name cut to NAME_LIMIT characters (names come from the devices).
_VERSION_WORD = re.compile(r"\bv?\d+(?:\.\d+)+\b")
_BRACKETS = re.compile(r"\(([^()]{0,40})\)")
_ARCHITECTURE = re.compile(r"x64|x86|64-bit|32-bit|arm64", re.I)
NAME_LIMIT = 200
MAX_NAMES = 200


def software_key(name: str) -> str:
    """A software name as winget normalises names: without version and architecture,
    letters and digits only, folded."""
    text = str(name or "")[:NAME_LIMIT]
    text = _BRACKETS.sub(
        lambda found: " " if _ARCHITECTURE.search(found.group(1)) else found.group(0), text
    )
    return _normalized(_VERSION_WORD.sub(" ", text))


def _row(row: tuple) -> dict:
    return {
        "id": winget.clean_text(str(row[0]), 128),
        "name": winget.clean_text(str(row[1]), 200),
        "moniker": winget.clean_text(str(row[2] or ""), 100),
        "version": winget.clean_text(str(row[3]), 64),
    }
