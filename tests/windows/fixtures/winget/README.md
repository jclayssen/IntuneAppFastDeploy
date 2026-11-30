# winget output fixtures

Read by `tests/windows/Winget-Common.Tests.ps1` (and the tests of the collector and of the update script), either
directly or replayed by the fake `winget.exe` of `tests/windows/WingetFake.ps1`.

**Every file here is synthetic.** None is a capture of a real device: the package
names and Ids are public winget packages chosen for the case they show, the versions
are made up. Do not replace them with a real capture, which would list a person's
software.

The files are UTF-8 without BOM with CRLF line ends, as winget writes them, and keep
raw escape (`0x1B`) and carriage-return bytes; `.gitattributes` stops git from
rewriting them.

| File | Case |
|---|---|
| `upgrade-en.txt` | English, with the Source column, the `N upgrades available.` footer and the unknown-version note |
| `upgrade-nosource.txt` | English, no Source column: the shape winget 1.29 prints with `--source winget`; its last row has an installed version holding a space (`5.17.11 (34827)`), read whole through the column positions of the header |
| `upgrade-range.txt` | An approximate installed version (`< 6.2.11`), then an ordinary row |
| `upgrade-explicit-en.txt` | English, followed by the table of packages that need explicit targeting |
| `upgrade-truncated-en.txt` | A narrow console: names, Ids and one version cut with `…` |
| `upgrade-fr.txt` | French, from a console: spinner, progress bar, VT and OSC codes before the header, footer `2 mises à niveau disponibles.`, then the explicit-targeting table |
| `upgrade-none-fr.txt` | French, nothing to update: no table at all |
| `list-found.txt` | `winget list --id Git.Git --exact`: one row, with the Available and Source columns |
| `list-approx.txt` | `winget list` of a package whose installed version winget only approximates (`< 133.0`) |
| `list-truncated.txt` | `winget list` from a narrow console: name and Id cut with `…`, version whole |
| `list-none.txt` | `winget list` of a package that is not installed: no table, only the message |
| `export.json` | `winget export --source winget --include-versions`, for recovering the cut Ids |

## What was checked against a real run

One run of `winget upgrade --source winget --accept-source-agreements
--disable-interactivity` with **winget v1.29.380** on Windows 11, output redirected to
a pipe (as the collector reads it), checked the layout only; the capture itself was
not kept. It showed:

- The header line, then a line of dashes as wide as the table, then one line per
  row. Each column is as wide as its longest value plus one space; the last column
  is not padded, so lines end at different lengths.
- No Source column with `--source winget` (`upgrade-nosource.txt` has that shape).
- No blank line between the last row and the `N upgrades available.` footer, then
  the line `1 package(s) have version numbers that cannot be determined. Use
  --include-unknown to see all results.`.
- An approximate installed version printed as `< x.y.z`, with a space after `<`.
- An installed version starting with a letter (`v2.0.3`). The Zoom-style version with
  a space (`5.17.11 (34827)`) was not in that capture.
- No spinner, no progress bar and no escape code at all when the output is
  redirected; no BOM; UTF-8 for accented names; CRLF line ends.
- Nothing cut: a 128-character table was printed whole (no `…`) through the pipe.
- The text was in English although the Windows culture of that machine is fr-FR.

## What was not checked against a real run

- The French texts (that winget printed English), the spinner, progress bar and
  escape codes of `upgrade-fr.txt` and `upgrade-none-fr.txt`: written after winget's
  console behaviour, to make sure such lines are ignored.
- The Source column of `upgrade-en.txt`, `upgrade-truncated-en.txt` and
  `upgrade-fr.txt` (printed without `--source`, or by other versions).
- The explicit-targeting table and its introduction line.
- How a narrow console cuts values (`upgrade-truncated-en.txt`): modelled on
  winget's table output, which cuts a value to the column width minus one and adds
  `…`.
- `export.json`: modelled on winget's published export schema (`packages.schema.2.0.json`).
