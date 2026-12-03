"""Searching the winget community catalog without winget.

The catalog is published as a pre-indexed package (``source2.msix``): a zip holding a
SQLite database, ``Public/index.db``. It is downloaded at most once a day into the work
folder, only that member is unpacked (with a size cap), and the database is opened read
only. The tables read are those of the V2 schema of winget-cli
(``src/AppInstallerRepositoryCore/Microsoft/Schema/2_0``): ``packages`` (``id``, ``name``,
``moniker``, ``latest_version``), and when present ``norm_names2``, ``norm_publishers2``
and ``productcodes2`` (each ``<value>, package``). A table missing in a later schema is
left out of the search instead of breaking it.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

from . import SourceError
from .fetch import Fetcher

INDEX_URL = "https://cdn.winget.microsoft.com/cache/source2.msix"
INDEX_HOSTS = ("cdn.winget.microsoft.com",)
MEMBER = "Public/index.db"
MAX_PACKAGE = 128 * 1024 * 1024  # the msix as downloaded
MAX_DATABASE = 512 * 1024 * 1024  # index.db once unpacked
CACHE_SECONDS = 24 * 3600
QUERY_MIN, QUERY_MAX = 2, 100
RESULTS = 25
_CANDIDATES = 300  # rows read before ranking
_UNREADABLE = "error.source_index_unreadable"
# Optional value tables: (table, value column, how the query is compared).
_VALUE_TABLES = (
    ("norm_names2", "norm_name", "like_normalized"),
    ("norm_publishers2", "norm_publisher", "like_normalized"),
    ("productcodes2", "productcode", "exact"),
)


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _normalized(text: str) -> str:
    """Letters, digits, + and & only, folded: close to how winget stores its names."""
    return re.sub(r"[^\w+&]|_", "", text.casefold())


class WingetIndex:
    def __init__(self, work_dir: Path, fetcher: Fetcher) -> None:
        self.folder = work_dir / "winget-index"
        self.fetcher = fetcher
        self.clock: Callable[[], float] = time.time
        self._lock = threading.Lock()

    @property
    def database(self) -> Path:
        return self.folder / "index.db"

    def _fresh(self) -> bool:
        try:
            age = self.clock() - self.database.stat().st_mtime
        except OSError:
            return False
        return 0 <= age < CACHE_SECONDS

    def _refresh(self) -> None:
        package = self.folder / "source2.msix.part"
        unpacked = self.folder / "index.db.part"
        try:
            self.fetcher.get_to_file(INDEX_URL, INDEX_HOSTS, MAX_PACKAGE, package)
            self._unpack(package, unpacked)
            self._check(unpacked)
            os.replace(unpacked, self.database)
            # The age of the copy is the time it was fetched, whatever the clock of the zip.
            now = self.clock()
            os.utime(self.database, (now, now))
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
        except (zipfile.BadZipFile, OSError, EOFError) as exc:
            raise SourceError(_UNREADABLE) from exc

    def _connect(self, path: Path) -> sqlite3.Connection:
        uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
        try:
            return sqlite3.connect(uri, uri=True, check_same_thread=False)
        except sqlite3.Error as exc:
            raise SourceError(_UNREADABLE) from exc

    def _check(self, path: Path) -> None:
        db = self._connect(path)
        try:
            columns = {row[1] for row in db.execute("PRAGMA table_info(packages)")}
        except sqlite3.Error as exc:
            raise SourceError(_UNREADABLE) from exc
        finally:
            db.close()
        if not {"id", "name", "latest_version"} <= columns:
            raise SourceError(_UNREADABLE)

    def _open(self) -> sqlite3.Connection:
        with self._lock:
            if not self._fresh():
                self._refresh()
        return self._connect(self.database)

    @staticmethod
    def _tables(db: sqlite3.Connection) -> set[str]:
        return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def search(self, query: str) -> list[dict]:
        """Up to 25 packages whose id, name, moniker, publisher or product code matches."""
        query = str(query or "").strip()
        if not QUERY_MIN <= len(query) <= QUERY_MAX:
            return []
        folded = query.casefold()
        normalized = _normalized(query)
        like = f"%{_escape_like(folded)}%"
        clauses = [
            "lower(p.id) LIKE :like ESCAPE '\\'",
            "lower(p.name) LIKE :like ESCAPE '\\'",
            "lower(coalesce(p.moniker, '')) LIKE :like ESCAPE '\\'",
        ]
        params = {"like": like, "nlike": f"%{_escape_like(normalized)}%", "exact": folded}
        db = self._open()
        try:
            tables = self._tables(db)
            for table, column, mode in _VALUE_TABLES:
                if table not in tables or (mode == "like_normalized" and len(normalized) < 2):
                    continue
                test = (
                    f"lower({column}) = :exact"
                    if mode == "exact"
                    else (f"lower({column}) LIKE :nlike ESCAPE '\\'")
                )
                # Table and column names come from _VALUE_TABLES, never from the query,
                # which only reaches SQLite as bound parameters.
                clauses.append(f"p.rowid IN (SELECT package FROM {table} WHERE {test})")  # noqa: S608
            sql = (
                "SELECT p.id, p.name, p.moniker, p.latest_version FROM packages p WHERE "  # noqa: S608
                + " OR ".join(clauses)
                + f" LIMIT {_CANDIDATES}"
            )
            rows = db.execute(sql, params).fetchall()
        except sqlite3.Error as exc:
            raise SourceError(_UNREADABLE) from exc
        finally:
            db.close()
        found = [_row(row) for row in rows]
        found.sort(key=lambda item: (_rank(item, folded), item["name"].casefold(), item["id"]))
        return found[:RESULTS]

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


def _row(row: tuple) -> dict:
    return {
        "id": str(row[0])[:128],
        "name": str(row[1])[:200],
        "moniker": str(row[2] or "")[:100],
        "version": str(row[3])[:64],
    }


def _rank(item: dict, folded: str) -> int:
    """Exact id, then id that starts with the query, exact name or moniker, name that
    starts with it, then the rest."""
    package_id = item["id"].casefold()
    name = item["name"].casefold()
    if package_id == folded:
        return 0
    if item["moniker"].casefold() == folded or name == folded:
        return 1
    if package_id.startswith(folded) or package_id.split(".")[-1] == folded:
        return 2
    if name.startswith(folded):
        return 3
    return 4
