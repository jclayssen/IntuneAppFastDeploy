# Winget updates, part 1 (collection and read-only view) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Collect the pending winget updates of every device through two Intune detection scripts (machine and user scope), and show them per application in a new **Updates** section, with the health of the collection and a button to set the collectors up.

**Architecture:** A PowerShell 5.1 collector (`Get-WingetUpdates.ps1`, sharing `Winget-Common.ps1`) prints one line of ASCII JSON. The server finds its collectors among the deviceHealthScripts by their embedded settings, reads their `deviceRunStates`, and a pure module (`winget.py`) validates, parses and aggregates. Routes live in `updatesweb.py` (registered like `scriptsweb.register`), the page in `static/updates.js`. Pushing updates is part 2 (after PR #44).

**Tech Stack:** Python 3 / FastAPI, pytest, ruff; vanilla JS modules; Windows PowerShell 5.1, Pester 6.2, PSScriptAnalyzer 1.25.

**Spec:** `docs/superpowers/specs/2026-11-30-winget-updates-design.md`

## Global Constraints

- Code, comments, commit messages in English; every string shown to a person in `src/iafd/locales/en.json` **and** `fr.json` (same keys); server errors raise translation keys (`error.…`), never sentences.
- Device scripts: Windows PowerShell 5.1 (no `??`, `?.`, ternary, `&&`, `||`); settings only through one `'@@CONFIG@@'` marker holding base64 JSON; every branch has a Pester test; PSScriptAnalyzer `-Severity Error` clean.
- Collector output: ASCII only, at most **2000** characters after escaping, always `exit 0`.
- As SYSTEM, winget is only taken from `%ProgramFiles%\WindowsApps\Microsoft.DesktopAppInstaller_*_<arch>__8wekyb3d8bbwe\winget.exe`; never from `PATH`.
- The scope of a result comes from the script's `runAsAccount` (`system` → `machine`, `user` → `user`), never from its output.
- A winget Id never goes in a Graph URL or filter, nor in a path segment of the tool's API.
- Files under 800 lines; `web.py` and `app.js` get hook lines only.
- Graph calls: only ones that already exist in `graph.py`; nothing here is verified on a real tenant (say so in the PR).
- Commands: `uv run pytest`, `uv run ruff check . && uv run ruff format .`, Pester as in `.github/workflows/ci.yml` (`Run.Path = 'tests/windows'`).

## Review Focus

1. A device whose output is cut by Intune (invalid JSON) or comes from an older collector: shown as *unreadable*, never crashes the page, never invents an update. → Task 3, `test_a_cut_output_is_unreadable`.
2. A user-scope output claiming another scope or carrying a hostile Id (`..`, spaces, `"`, a 300-character Id): the entry is skipped and counted. → Task 3, `test_hostile_entries_are_skipped_and_counted`.
3. Two collectors for the same scope, or one whose `runAsAccount` contradicts its settings: newest state per device wins; the contradicting one is *misconfigured* and its results are ignored. → Task 4, `test_a_collector_with_the_wrong_account_is_ignored`.
4. winget output in French, with a spinner and VT escape codes before the table, and the second "explicit targeting" table after it: only the first table is read. → Task 5, Pester `reads the French table and stops before the second one`.
5. An Id with `+` (`Notepad++.Notepad++`) through the API: accepted, found, and its devices returned. → Task 7, `test_an_id_with_plus_signs_opens_its_devices`.

---

### Task 1: Sections that depend on several others, and the `updates` section

**Files:**
- Modify: `src/iafd/config.py:16-41`
- Test: `tests/test_permissions.py:33-45`

**Interfaces:**
- Produces: `config.FEATURE_PERMISSIONS["updates"] == ()`; `config.FEATURE_NEEDS: dict[str, tuple[str, ...]]` with `"device_groups": ("device_inventory",)`, `"scripts_write": ("scripts",)`, `"updates": ("scripts", "device_inventory")`; `missing_permissions(feature, held) -> list[str]` walks parents transitively (parents' permissions first, in declaration order, no duplicates).

- [ ] **Step 1: Write the failing tests** — extend `test_each_section_names_the_permissions_it_needs` with
```python
        "updates": {"available": False, "missing": [SCRIPTS, INVENTORY]},
```
and add
```python
def test_the_updates_section_needs_scripts_and_the_inventory():
    assert config.features([BASE, SCRIPTS])["updates"]["missing"] == [INVENTORY]
    assert config.features([BASE, SCRIPTS_WRITE, INVENTORY])["updates"]["available"] is True
```
- [ ] **Step 2: Run** `uv run pytest tests/test_permissions.py -v` — expected FAIL (`KeyError: 'updates'`).
- [ ] **Step 3: Implement** the tuple `FEATURE_NEEDS` and the transitive walk in `missing_permissions`; add `"updates": ()`.
- [ ] **Step 4: Run** `uv run pytest -q` — expected all PASS (`/api/me` lists the new section; `tests/demo.demo_permissions()` already grants what it needs).
- [ ] **Step 5: Commit** `feat: a section may depend on several others; add the updates section`

### Task 2: winget's version ordering

**Files:**
- Create: `src/iafd/winget.py`, `tests/fixtures/winget_versions.json`, `tests/test_winget.py`

**Interfaces:**
- Produces: `winget.compare_versions(a: str, b: str) -> int` (−1, 0, 1); `winget.max_version(versions: Iterable[str]) -> str` (`""` for none). The fixture is a JSON list of `[a, b, expected]` read by this task and by Task 5's Pester.

- [ ] **Step 1: Write the fixture and the failing test.** Rules (check them against winget-cli `src/AppInstallerSharedLib/Versions.cpp` before writing; adjust the fixture if winget differs, and say so in the commit): split on `.`, trim spaces; trailing parts equal to zero are ignored; each part is a leading integer then a text rest; integers compare numerically; at equal integers, a part with no rest is greater than one with a rest; two rests compare case-insensitively. At least these rows:
```json
[["1.0", "1", 0], ["1.0.0.0", "1", 0], ["1.10", "1.9", 1], ["2.0", "10.0", -1],
 ["1.0-beta", "1.0", -1], ["1.0-alpha", "1.0-beta", -1], ["1.0-BETA", "1.0-beta", 0],
 ["131.0.6778.86", "131.0.6778.109", -1], ["8.7.1", "8.6.9", 1], ["", "1.0", -1]]
```
```python
CASES = json.loads((Path(__file__).parent / "fixtures" / "winget_versions.json").read_text())


@pytest.mark.parametrize(("a", "b", "expected"), CASES)
def test_versions_follow_winget_ordering(a, b, expected):
    assert winget.compare_versions(a, b) == expected
    assert winget.compare_versions(b, a) == -expected


def test_the_highest_version_is_kept():
    assert winget.max_version(["1.9", "1.10", "1.10-beta"]) == "1.10"
    assert winget.max_version([]) == ""
```
- [ ] **Step 2: Run** `uv run pytest tests/test_winget.py -v` — expected FAIL (module missing).
- [ ] **Step 3: Implement** both functions in `src/iafd/winget.py` (module docstring: what the module does, pure, no Graph).
- [ ] **Step 4: Run** the test — expected PASS.
- [ ] **Step 5: Commit** `feat: compare versions the way winget does`

### Task 3: Package Ids and the collector's report

**Files:**
- Modify: `src/iafd/winget.py`
- Test: `tests/test_winget.py`

**Interfaces:**
- Produces:
  - `winget.package_id(value: object) -> str` — raises `ValueError("error.updates_bad_id")`. Printable ASCII, length ≤ 128, full match of `^[^.\s\\/:*?"<>|\x01-\x1f]{1,32}(\.[^.\s\\/:*?"<>|\x01-\x1f]{1,32}){1,7}$` (copy it from the winget manifest schema `PackageIdentifier`; adjust if the schema differs).
  - `@dataclass(frozen=True) class Update: package_id: str; installed: str; available: str; name: str`
  - `@dataclass(frozen=True) class Report: kind: str  # "ok" | "error" | "empty" | "unreadable"; updates: tuple[Update, ...] = (); error: str = ""; detail: str = ""; winget: str = ""; found: int = 0; skipped: int = 0; dropped: int = 0; user: str = ""`
  - `winget.parse_report(output: str) -> Report`; `winget.REPORT_VERSION = 1`; `winget.ERRORS = ("no_winget", "winget_too_old", "winget_failed", "timeout", "parse_failed")`.
  - Rules: blank → `empty`; not a JSON object, `v` not an int, or `v > REPORT_VERSION` → `unreadable`; `e` in `ERRORS` → `error` (`detail` kept only if it matches `^0x[0-9A-Fa-f]{1,8}$`), unknown `e` → `unreadable`; `u` must be a list (≤ 200 entries read); each entry is a list of 3 or 4 strings; an entry with a bad Id or a version that is empty, longer than 64, not printable ASCII or not starting with a digit is skipped and added to `skipped` (on top of `x`); `name` cut to 200 characters with control characters removed; `user` (`us`) cut to 64 characters; `found = n`, `dropped = t` when they are non-negative ints, else 0.

- [ ] **Step 1: Write the failing tests**
```python
@pytest.mark.parametrize(
    "value", ["Notepad++.Notepad++", "Mozilla.Firefox.fr", "Microsoft.VisualStudioCode"]
)
def test_real_ids_are_accepted(value):
    assert winget.package_id(value) == value


@pytest.mark.parametrize(
    "value", ["9NBLGGH4NNS1", "a..b", "Bad Id.X", 'A."B', "Ünï.Code", "A." + "b" * 200, None, 3]
)
def test_other_ids_are_refused(value):
    with pytest.raises(ValueError, match="error.updates_bad_id"):
        winget.package_id(value)


def test_a_report_lists_its_updates():
    report = winget.parse_report(
        '{"v":1,"w":"1.9.25200","u":[["Notepad++.Notepad++","8.6.9","8.7.1","Notepad++ (64-bit x64)"],["Zoom.Zoom","6.2.0","6.2.11"]],"n":2,"x":0,"t":0}'
    )
    assert report.kind == "ok" and report.winget == "1.9.25200" and report.found == 2
    assert report.updates[0] == winget.Update(
        "Notepad++.Notepad++", "8.6.9", "8.7.1", "Notepad++ (64-bit x64)"
    )
    assert report.updates[1].name == ""


def test_an_error_report_keeps_its_code():
    report = winget.parse_report('{"v":1,"e":"no_winget","d":"0x8A15000F"}')
    assert (report.kind, report.error, report.detail) == ("error", "no_winget", "0x8A15000F")


def test_a_cut_output_is_unreadable():
    assert winget.parse_report('{"v":1,"u":[["Zoom.Zoom","6.2.0"').kind == "unreadable"
    assert winget.parse_report('{"v":2,"u":[]}').kind == "unreadable"
    assert winget.parse_report('{"v":1,"e":"rm -rf"}').kind == "unreadable"
    assert winget.parse_report("   ").kind == "empty"


def test_hostile_entries_are_skipped_and_counted():
    report = winget.parse_report(
        '{"v":1,"u":[["a..b","1","2"],["Ok.App","1","2"],["Ok.App2","1","<script>"],["Ok.App3","1"]],"x":1}'
    )
    assert [u.package_id for u in report.updates] == ["Ok.App"]
    assert report.skipped == 4
```
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement** `package_id`, `Update`, `Report`, `parse_report`.
- [ ] **Step 4: Run** — expected PASS.
- [ ] **Step 5: Commit** `feat: validate winget ids and read the collector's report`

### Task 4: Recognising the collectors and aggregating their results

**Files:**
- Modify: `src/iafd/winget.py`
- Test: `tests/test_winget.py`

**Interfaces:**
- Consumes: `healthscripts.decode(content) -> str`, `healthscripts.device_row(state) -> dict` (keys used: `device_id`, `device`, `user`, `detection`, `updated`, `output`).
- Produces:
  - `winget.embedded_config(script_text: str) -> dict | None` — the JSON behind the line `$ConfigBase64 = '<base64>'`; `None` when absent or not a JSON object.
  - `winget.collector(script: dict) -> dict | None` — `None` when the decoded `detectionScriptContent` does not embed `{"collector": "winget_updates"}`; else `{"id", "name", "scope", "misconfigured": bool, "outdated": bool}`, where `scope` comes from `runAsAccount` (`system` → `machine`, `user` → `user`), `misconfigured` when the embedded `scope` differs, `outdated` when the embedded `v` < `REPORT_VERSION`.
  - `winget.STALE_DAYS = 3`; `winget.SCOPES = ("machine", "user")`.
  - `winget.aggregate(results: list[tuple[dict, list[dict]]], now: datetime) -> dict` — input: pairs (collector dict with an added `"assigned": bool` and `"last_run": str`, its device rows). Misconfigured collectors' rows are ignored. Per scope, the newest row (`updated`) per `device_id` wins. Returns
    ```
    {"packages": [{"key", "id", "scope", "name", "available", "installed": {version: count}, "devices": int, "stale": int}],
     "devices": {key: [{"device_id", "device", "user", "installed", "available", "reported_at", "stale"}]},
     "health": {scope: {"collectors": [...], "reporting": int, "with_updates": int, "pending": int, "stale": int,
                        "errors": {code: int}, "unreadable": int, "truncated": int, "skipped": int}}}
    ```
    `key = f"{scope}|{id.casefold()}"`; `name` = most frequent non-empty name, else the Id; `available` = `max_version`; `user` = the report's `us` for the user scope, the device's primary user otherwise; a row with `detection == "pending"` and no output counts as `pending`; `scriptError`/`fail` rows count under `errors["script_error"]`; `truncated` counts reports with `dropped > 0`; packages sorted by name (casefold), then scope; devices sorted by device name.

- [ ] **Step 1: Write the failing tests** (build scripts with a helper `collector_script(scope, run_as, v=1)` that renders the embedded line with `base64` + `json`, and rows with `healthscripts.device_row` on hand-made states):
  - `test_a_collector_is_found_by_its_settings_not_its_name` — renamed script still found; a script embedding `{"names": []}` → `None`.
  - `test_a_collector_with_the_wrong_account_is_ignored` — settings `machine`, `runAsAccount: user` → `misconfigured is True`; its rows add nothing to `packages`.
  - `test_updates_are_grouped_per_package_and_scope` — two devices report `Notepad++.Notepad++` 8.6.9 → 8.7.1 and 8.5 → 8.7.0 on machine scope, one reports `Zoom.Zoom` on user scope: two packages; Notepad++ has `available == "8.7.1"`, `installed == {"8.6.9": 1, "8.5": 1}`, `devices == 2`.
  - `test_the_newest_state_per_device_wins` — same device in two machine collectors, the newer output has no update → no package.
  - `test_health_counts_errors_pending_stale_and_truncated` — one `no_winget` error, one pending, one `scriptError`, one report updated 5 days before `now`, one with `t: 3` → `errors == {"no_winget": 1, "script_error": 1}`, `pending == 1`, `stale == 1`, `truncated == 1`.
  - `test_the_user_scope_shows_who_reported` — user-scope report with `"us": "jdoe"` → device `user == "jdoe"`.
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement** `embedded_config`, `collector`, `aggregate` (keep each function under 50 lines; split helpers per concern).
- [ ] **Step 4: Run** `uv run pytest tests/test_winget.py -v` — expected PASS; `wc -l src/iafd/winget.py` under 400.
- [ ] **Step 5: Commit** `feat: find the winget collectors and aggregate what the devices report`

### Task 5: Shared winget functions for the devices, with Pester

**Files:**
- Create: `src/iafd/scripts/winget/Winget-Common.ps1`, `tests/windows/Winget-Common.Tests.ps1`, `tests/windows/fixtures/winget/` (`upgrade-en.txt`, `upgrade-fr.txt`, `upgrade-explicit-en.txt`, `upgrade-truncated-en.txt`, `export.json`, `upgrade-nosource.txt`, `upgrade-range.txt`, `upgrade-none-fr.txt`, `README.md`)

**Interfaces:**
- Produces (dot-sourced functions, used by Task 6 and by part 2's `Update-WingetPackage.ps1`):
  - `Find-Winget -Scope <'machine'|'user'> [-Root <string>]` → full path or `$null`. Machine: under `-Root` (default `$env:ProgramFiles\WindowsApps`) folders `Microsoft.DesktopAppInstaller_<version>_<arch>__8wekyb3d8bbwe` with `<arch>` = `x64`/`arm64`/`x86` matching the OS, highest `[version]`, folder and `winget.exe` without `ReparsePoint` attribute. User: `$env:LOCALAPPDATA\Microsoft\WindowsApps\winget.exe` if it exists.
  - `Invoke-Winget -Path <string> -Arguments <string[]> -TimeoutSeconds <int>` → `[pscustomobject]@{ ExitCode; Lines; TimedOut }`; `ProcessStartInfo` with `UseShellExecute = $false`, `CreateNoWindow`, `StandardOutputEncoding = UTF8`, asynchronous read; arguments quoted by a helper, never through `cmd`; on time-out `taskkill /T /F /PID`.
  - `ConvertTo-CleanLine -Lines <string[]>` → keeps the text after the last `\r` of each line, removes `\x1b\[[0-9;?]*[A-Za-z]`, trims the end.
  - `Get-WingetTable -Lines <string[]>` → rows (strings) of the first table: after the first line matching `^-{10,}$`, until a blank line or a line `ConvertFrom-UpgradeRow` refuses.
  - `ConvertFrom-UpgradeRow -Line <string> -HasSource <bool>` → `@{ Id; Installed; Available; Name; Skip }` or `$null` (not a row). Tokens from the right as in the spec; `Skip = $true` for a `<`/`>` version, a version ending with `…`; an Id ending with `…` is returned with `Truncated = $true`.
  - `Resolve-TruncatedId -Prefix <string> -Export <object>` → the single matching `PackageIdentifier` (case-insensitive prefix) or `$null`.
  - `Compare-WingetVersion -A <string> -B <string>` → −1/0/1, same rules as Task 2.
- Fixtures are **synthetic**, shaped like real output (say so in `README.md`): before writing them, run `winget upgrade --source winget --accept-source-agreements --disable-interactivity` locally to check the layout (header, dashes, footer, spinner) in French and English; **do not commit a real capture** (it lists a person's software). Use public package names only.

- [ ] **Step 1: Write the fixtures and the failing Pester tests** (`. (Join-Path $repo 'src\iafd\scripts\winget\Winget-Common.ps1')` in `BeforeAll`):
  - `reads the English table` — `upgrade-en.txt` gives the Ids, installed and available versions of each row.
  - `reads the French table and stops before the second one` — `upgrade-fr.txt` (spinner + VT codes before the header, footer `2 mises à niveau disponibles.`, then the explicit-targeting table) gives only the first table's rows.
  - `reads a table without the Source column` — `upgrade-nosource.txt`.
  - `skips version ranges` — `upgrade-range.txt` → that row has `Skip`.
  - `marks a cut Id and recovers it from the export` — `upgrade-truncated-en.txt` + `export.json`; zero or two matches → `$null`.
  - `finds no table when there is nothing to update` — `upgrade-none-fr.txt` → no rows.
  - `orders versions like the server` — every row of `tests/fixtures/winget_versions.json` through `Compare-WingetVersion`, both ways.
  - `finds the highest winget for this architecture and refuses a junction` — fake `WindowsApps` folder under `$TestDrive` with two versions and another architecture; then the highest replaced by a junction (`New-Item -ItemType Junction`) → the next one.
  - `never looks in PATH as SYSTEM` — empty fake root, a `winget.exe` in a folder put first in `$env:PATH` → `$null`.
  - `stops a run past its time-out` — `Invoke-Winget` on a compiled fake (`Add-Type … -OutputType ConsoleApplication`, as in `Remove-Software.Tests.ps1:25-50`) that sleeps → `TimedOut` is true within the time-out plus 5 seconds.
  - `passes analysis` — `Invoke-ScriptAnalyzer -Severity Error` returns nothing.
- [ ] **Step 2: Run** `Invoke-Pester tests/windows/Winget-Common.Tests.ps1` (Pester 6.2) — expected FAIL.
- [ ] **Step 3: Implement** `Winget-Common.ps1` (header comment like `Get-InstalledApps.ps1`: what it is, PowerShell 5.1).
- [ ] **Step 4: Run** — expected PASS.
- [ ] **Step 5: Commit** `feat: read winget's tables on the devices, whatever the language`

### Task 6: The collector and its template

**Files:**
- Create: `src/iafd/scripts/detections/Get-WingetUpdates.ps1`, `tests/windows/Winget-Updates.Tests.ps1`
- Modify: `src/iafd/scripttemplates.py`
- Test: `tests/test_healthscripts.py` (template tests), `tests/test_winget.py`

**Interfaces:**
- Consumes: Task 5 functions; `winget.parse_report`, `winget.collector`.
- Produces: `scripttemplates.TEMPLATES["winget_updates"] = {"file": "Get-WingetUpdates.ps1", "params": ["scope"], "hidden": True}`; `settings("winget_updates", {"scope": s})` → `{"collector": "winget_updates", "v": 1, "scope": s}` (`FormError("error.template_scope")` unless `machine`/`user`); `render()` also replaces the single line `# @@WINGET-COMMON@@` with the text of `scripts/winget/Winget-Common.ps1` (`RuntimeError` if not exactly once); `catalogue()` leaves out hidden templates. In the script: `Format-WingetReport -Updates <object[]> -Found <int> -Skipped <int> -Winget <string> -User <string> -MaxLength <int>` → the JSON line; `Invoke-Collector -WingetPath <string> -Scope <string> -TimeoutSeconds <int>` → the JSON line (Library mode exposes both; the Run mode calls `Find-Winget` then `Invoke-Collector`).

- [ ] **Step 1: Write the failing tests**
  - pytest: `test_the_winget_template_embeds_its_scope` (render, then `winget.collector({"detectionScriptContent": base64(utf-8-sig), "runAsAccount": "system"})["scope"] == "machine"`), `test_the_winget_template_refuses_another_scope`, `test_the_winget_template_is_not_offered_in_the_scripts_tab` (`"winget_updates" not in [t["id"] for t in catalogue()]`), and extend the PowerShell 5.1 token test (`tests/test_healthscripts.py:319`) to the rendered collector.
  - Pester (render through `python -m iafd.scripttemplates winget_updates <settings> <out>`, like `Detection-Templates.Tests.ps1`):
    - `reports the updates of the fixture` — fake winget replaying `upgrade-en.txt` → `parse`-able JSON, `u` rows equal the fixture's, `n`/`x` right.
    - `writes ASCII only` — a name with `é` and `…` appears as `é` / `…`; every character ≤ 0x7E.
    - `stays under 2000 characters` — 80 rows: names dropped first (entries of 3 elements), then entries dropped; `t` counts them; length ≤ 2000.
    - `says winget is missing` → `{"v":1,"e":"no_winget",...}`; `too old` (fake `--version` prints `v1.4.0`) → `winget_too_old`; fake exits `0x8A15000F` with no table → `winget_failed` with `d`; time-out → `timeout`.
    - `adds the user in user mode` → `us` equals `$env:USERNAME`.
    - `exits 0 and prints one line, also from a 32-bit process`.
    - `passes analysis`.
- [ ] **Step 2: Run** pytest and Pester — expected FAIL.
- [ ] **Step 3: Implement** the template entry, the include in `render`, the hidden flag, and `Get-WingetUpdates.ps1` (minimum winget version: the first release with `--disable-interactivity`, from winget-cli's release notes; put it in one variable).
- [ ] **Step 4: Run** — expected PASS.
- [ ] **Step 5: Commit** `feat: a detection script that lists the pending winget updates`

### Task 7: The Updates routes

**Files:**
- Create: `src/iafd/sessioncache.py`, `src/iafd/updatesweb.py`, `tests/test_updates_web.py`
- Modify: `src/iafd/scriptsweb.py:114-120` (use `sessioncache.cached`), `src/iafd/web.py` (one `updatesweb.register(...)` line next to `scriptsweb.register`, `web.py:572`), `tests/demo.py` (`seed_updates`, called from `build`)

**Interfaces:**
- Consumes: Tasks 1–4; `graph.health_scripts`, `health_script`, `health_script_states`, `health_script_assignments`, `create_health_script`, `assign_health_script`; `healthscripts.script_body`, `assignments_body`.
- Produces:
  - `sessioncache.cached(session: Session, key: str, refresh: bool, load: Callable[[], object], ttl: int = 300) -> dict` (`{"at", "items"}`).
  - `updatesweb.register(app, current, allowed, identifier, make_graph) -> None` with:
    - `GET /api/updates?refresh=` (`updates`) → `{"fetched_at", "health", "packages", "can_setup"}`; `can_setup` = session has `scripts_write`; `health` also lists `missing` scopes.
    - `GET /api/updates/devices?scope=&id=` (`updates`) → `{"devices": [...]}`; bad scope or Id → 400 `error.updates_bad_id`; unknown package → 400 `error.updates_unknown_package`.
    - `POST /api/updates/collectors` (`scripts_write`) body `{"targets": [...], "time": "HH:MM"}` → creates only the missing scopes (names `IntuneAppFastDeploy - winget updates (machine|user)`, publisher `IntuneAppFastDeploy`, `run_as` `system`/`user`, detection only), each target given a daily schedule (`{"type": "daily", "interval": 1, "time": time}`); returns `{"created": [scopes], "existing": [scopes], "assigned": bool}`; clears the `updates` cache.
  - `demo.seed_updates(intune)`: a machine collector over the demo devices (Notepad++, Chrome, 7-Zip updates; one `no_winget` error; one report with `t` > 0; one report 5 days old) and a user collector (Zoom on two devices, one with `us`).

- [ ] **Step 1: Write the failing tests** (`client` fixture as in `tests/test_scripts_web.py:14-18`):
  - `test_the_section_is_locked_without_the_inventory` — `build(permissions=[BASE, SCRIPTS])` → `GET /api/updates` 403 `error.permission_missing`.
  - `test_the_list_groups_what_the_collectors_report` — packages include `Notepad++.Notepad++` machine with its device count; `health["machine"]["errors"] == {"no_winget": 1}`; `health["user"]["collectors"]` has one entry.
  - `test_an_id_with_plus_signs_opens_its_devices` — `GET /api/updates/devices?scope=machine&id=Notepad%2B%2B.Notepad%2B%2B` → the devices, each with `installed` and `available`.
  - `test_a_bad_or_unknown_id_is_refused` — `id=a..b` → 400 `error.updates_bad_id`; `id=No.Such` → 400 `error.updates_unknown_package`; `scope=all` → 400.
  - `test_the_list_is_kept_a_few_minutes` — second GET makes no Graph call (count `intune.calls` or the transport, as `test_scripts_web.py` does); `refresh=true` reloads.
  - `test_setting_up_creates_only_the_missing_collectors` — demo without the user collector: POST → `created == ["user"]`, `existing == ["machine"]`; the new script runs as `user`, embeds scope `user`, has a daily assignment at the given time; a second POST creates nothing.
  - `test_setting_up_needs_the_write_permission` — without `scripts_write` → 403.
- [ ] **Step 2: Run** `uv run pytest tests/test_updates_web.py -v` — expected FAIL.
- [ ] **Step 3: Implement** `sessioncache.py`, switch `scriptsweb.cached` to it (its tests must stay green), `updatesweb.py` (load: list scripts → keep collectors (read the script when the list leaves its content out) → states and assignments per collector → `winget.aggregate`), the `register` line, `seed_updates`.
- [ ] **Step 4: Run** `uv run pytest -q` and `uv run ruff check . && uv run ruff format --check .` — expected PASS.
- [ ] **Step 5: Commit** `feat: routes of the Updates section, read-only`

### Task 8: The Updates page

**Files:**
- Create: `src/iafd/static/updates.js`
- Modify: `src/iafd/static/app.js` (import; `drawNav` tab `tab("updates", t("nav.updates"), showUpdates, !config.updates)` after Removals; `openRoute` branch `#/updates`; `LOCKED_TABS.updates = ["#/updates", "nav.updates"]`; `LOCKED_ABOUT.updates = "locked.about_updates"`; `export` on `table` (`app.js:1475`)), `src/iafd/static/style.css` (`:root[data-section="updates"]` accent, like the other sections), `src/iafd/locales/en.json`, `fr.json`, `tests/test_locales.py:11-15` (add `updates` to `PREFIXES`)

**Interfaces:**
- Consumes: Task 7 routes; from `app.js`: `api`, `busy`, `button`, `config`, `drawNav`, `errorBox`, `field`, `h`, `input`, `lockedNote`, `notes`, `setRoute`, `show`, `showLocked`, `stageEditor`, `t`, `table`, `when`.
- Produces: `export function showUpdates(flash)`.
- Page: `h1` + Refresh; **Collection** panel per scope (collectors, devices reporting, errors by code with a text per code, pending, stale, truncated, last run; *not set up* → *Set up collection* form with `stageEditor` targets and a time, or `lockedNote("scripts_write")`); a filter box (client-side, words on name and Id); the packages table (Application, winget Id, Scope badge, Available, Devices, stale note) where a row toggle (`aria-expanded`) loads `GET /api/updates/devices` once and shows device, user, installed → available, reported (with *stale* badge); empty state; `inventory.note`-style fetched time. No checkboxes yet (part 2).

- [ ] **Step 1: Write the locale keys** in both files: `nav.updates`, `locked.about_updates`, `updates.*` (title, intro, collection, scope_machine, scope_user, not_set_up, set_up, set_up_time, reporting, pending, stale, truncated, unreadable, skipped, misconfigured, outdated, error_no_winget, error_winget_too_old, error_winget_failed, error_timeout, error_parse_failed, error_script_error, filter, empty, col_app, col_id, col_scope, col_available, col_devices, col_device, col_user, col_installed, col_reported, show_devices, created), `error.updates_bad_id`, `error.updates_unknown_package`, `error.template_scope`. Keys built from variables (`updates.error_${code}`) are listed explicitly in the code next to their use so the locale test finds them.
- [ ] **Step 2: Run** `uv run pytest tests/test_locales.py -v` — expected PASS once the code that quotes the keys exists (run after Step 3).
- [ ] **Step 3: Implement** `updates.js` and the `app.js` hooks (keep `app.js` additions under 15 lines).
- [ ] **Step 4: Check in the browser**: `uv run python -m tests.demo`, open `http://localhost:8080/#/updates`: tab present, health panel counts match `seed_updates`, filter works, a row opens its devices, Notepad++ opens through its `+` Id, dark theme readable, narrow screen (375 px) uses the card layout; with `LOCKED=true` the tab shows the locked guide. Console without errors.
- [ ] **Step 5: Commit** `feat: the Updates page lists pending winget updates per application`

### Task 9: Documentation and screenshots

**Files:**
- Modify: `README.md`, `README.fr.md` (new section *Pending winget updates* after *Detection and remediation scripts*, in step; contents entry; settings table untouched), `SECURITY.md` (both languages: the user collector's output is controlled by the user; winget as SYSTEM runs community installers in part 2), `CLAUDE.md` (layout rows for `winget.py`, `updatesweb.py`, `sessioncache.py`, `scripts/winget/`, `updates.js`; *What only a real tenant can settle*: a new item with the collection questions from the spec), `docs/screenshots/make.js` (two new shots: the Updates list, a package opened)
- README content: prerequisites (Remediations licence and Enterprise/Education edition on the devices, App Installer with winget, permissions = Scripts read + inventory, write for set-up), how collection works (two scripts, daily, machine as SYSTEM / user as the user, what each sees), reading the page and the health panel, limits (latest version only, no msstore, daily delay, ~2000 characters per device, user scope shows the last user who ran it), where the scripts log nothing (they print only), *pushing comes in a later version*; Graph reference: no new page (only deviceHealthScript pages already listed).

- [ ] **Step 1: Write** the README sections (English then French, same structure).
- [ ] **Step 2: Regenerate screenshots**: restart the demo, `node docs/screenshots/make.js en`, restart, `node docs/screenshots/make.js fr`; check the new images.
- [ ] **Step 3: Run** `uv run pytest -q`, ruff, and Pester locally — expected PASS.
- [ ] **Step 4: Commit** `docs: the Updates section`
- [ ] **Step 5: Open a draft pull request** — what was tested (pytest, Pester, the demo in a browser) and, separately, what was not verified (no Graph call made on a real tenant; winget as SYSTEM under the Intune agent, output length and encoding, user-scope runs: the list from the spec).
