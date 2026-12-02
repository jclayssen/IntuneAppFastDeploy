"""The CSV files the tool hands out (Scripts tab, Windows versions sub-tab): safe to open in
a spreadsheet, split with the separator of the page's language.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable

# Rows an export holds at most.
MAX_ROWS = 100_000
# A spreadsheet runs a cell that starts like a formula: such text is kept as text.
FORMULA = ("=", "+", "-", "@", "\t", "\r", "\n")
# The byte order mark lets Excel read accents correctly.
BOM = "﻿"


def cell(value: object) -> str:
    """Text safe to open in a spreadsheet: what would run as a formula gets a leading ``'``.

    Also behind leading blanks and line breaks, which a spreadsheet may drop before it
    reads the cell.
    """
    text = "" if value is None else str(value)
    risky = text.startswith(FORMULA) or text.lstrip().startswith(("=", "+", "-", "@"))
    return f"'{text}" if risky else text


def delimiter(sep: object) -> str:
    """``;`` when the page asks for it (a French spreadsheet splits on it), else ``,``."""
    return ";" if sep == ";" else ","


def text(rows: Iterable[Iterable[object]], sep: object) -> str:
    """The rows as a CSV file, byte order mark first, every cell guarded; the ``csv``
    module quotes a cell holding the separator, a quote or a line break."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=delimiter(sep), lineterminator="\r\n")
    for row in rows:
        writer.writerow([cell(value) for value in row])
    return BOM + buffer.getvalue()
