# Windows versions sub-tab Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A read-only **Windows versions** sub-tab of **Updates** that lists every Windows PC Intune manages by version, says which ones are behind on Windows security updates and why, and helps the administrator follow them up by hand (portal link, copied email addresses, CSV export).

**Architecture:** A pure module `windowsversions.py` reads Intune's update catalog and classifies each device (state, patch level, missing releases, flags); `windowsversionsweb.py` reads the inventory, the catalog and the reports of the **Windows Update status** script (PR #53) and serves the page and the CSV; `static/windowsversions.js` draws the sub-tab. Nothing is written to Intune.

**Tech Stack:** Python 3 / FastAPI, httpx against Microsoft Graph beta (delegated), vanilla JS modules, Windows PowerShell 5.1 + Pester for the device script, pytest with the in-memory fake tenant `tests/fake_intune.py`.

**Spec:** `docs/superpowers/specs/2026-12-01-windows-fleet-design.md`

## Order of work

- **Task 1** goes on the branch of PR #53, `feat/windows-update-status` (worktree `.claude/worktrees/windows-update-status`), before #53 is merged, and is pushed there.
- **Tasks 2 to 7** go on `feat/windows-fleet` (worktree `.claude/worktrees/windows-fleet`, which holds the spec and this plan). Start them only once **#53 and #54 are merged into `main`**: then `git fetch origin && git rebase origin/main` and check that `src/iafd/windowsbuild.py` and `src/iafd/scripts/detections/Get-WindowsUpdateStatus.ps1` exist. File paths and names below are those of `main` after both merges.

## Global Constraints

- Answer the maintainer in French; code, comments, commit messages and docs in English; every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files by name, never `git add -A` or `git add .`.
- Every string shown to a person lives in `src/iafd/locales/en.json` and `fr.json` with the same keys; new keys use the prefix `winver.`, server errors `error.windows_versions_*`.
- Delegated Microsoft Graph **beta** only. Every new Graph field is checked against the beta reference before being written and linked in README → Development → Microsoft Graph reference.
- New optional section `windows_versions`: `FEATURE_PERMISSIONS["windows_versions"] = ("DeviceManagementConfiguration.Read.All",)`, `FEATURE_NEEDS["windows_versions"] = ("device_inventory",)`. The script columns need the `scripts` section; without it the page still answers.
- "Behind" uses the Windows sub-tab's delay: `WindowsBuildStore.settings()["lag_days"]` (default `windowsbuild.LAG_DAYS` = 14).
- A PC is never shown as up to date when the tool cannot know (anti-goal of the spec).
- Device scripts target Windows PowerShell 5.1 (no `??`, `?.`, ternary, `&&`); settings are base64 JSON; every branch has a Pester test.
- Identifiers put in a Graph URL or a portal URL are validated (`inventory.safe_id`, `healthscripts.GUID`).
- Checks before each commit: `uv run pytest -q` and `uv run ruff check . && uv run ruff format --check .`.
- Nothing from a real tenant goes in the repository.

## Review Focus

1. **The catalog cannot be read** (403, 500, empty): the page still lists every device, all as "cannot tell" with reason `catalog_unavailable`, none as up to date. Test in Task 5.
2. **Device fields missing or odd** (no `osVersion`, `"10.0.26100"`, no `lastSyncDateTime`, no user, a name that is not a string): the row is drawn with empty fields and a "cannot tell" or "not reported" state, no 500. Test in Task 3.
3. **A script report that does not fit the device** (`{"Error": …}`, text that is not JSON, a report about an older build than the device now runs, a report older than 3 days): it never settles a patch level it does not describe; old reports are marked not fresh. Tests in Task 3.
4. **Names that come from devices in the CSV** (starting with `=`, `+`, `-`, `@`, containing `,`, `"` or a line break): prefixed with `'` and quoted, so a spreadsheet never runs them. Test in Task 5.
5. **No scripts permission, or the scripts list refused by Graph**: the page answers without the script columns and says so; no script call is made without the permission. Test in Task 5.

---

### Task 1: The Windows Update status model reports hotpatch and VBS, and carries a marker

On `feat/windows-update-status` (PR #53).

**Files:**
- Modify: `src/iafd/scripts/detections/Get-WindowsUpdateStatus.ps1`
- Modify: `src/iafd/scripttemplates.py` (`settings()`, the `windows_update` branch)
- Test: `tests/windows/Windows-Update-Status.Tests.ps1`, `tests/test_healthscripts.py`
- Modify: `README.md`, `README.fr.md` (the field list of the model), `tests/demo.py` (its demo outputs gain the two fields)

**Interfaces:**
- Produces: the script's JSON gains `HotpatchEnrolled` and `VbsRunning`, each `true`, `false` or `null` (Windows did not say). The embedded settings of a rendered `windows_update` script are exactly `{"collector": "windows_update", "v": 1}`; constant `scripttemplates.WINDOWS_UPDATE_COLLECTOR = "windows_update"`.

- [ ] **Step 1: Write the failing Pester tests**

In `Windows-Update-Status.Tests.ps1`, with the existing Library-mode pattern:
- `Get-VbsRunning -Reader { [pscustomobject]@{ VirtualizationBasedSecurityStatus = 2 } }` is `$true`; status `1` and `0` give `$false`; a reader that throws gives `$null`.
- `Get-HotpatchEnrolled -Reader { 1 }` is `$true`, `{ 0 }` is `$false`, `{ $null }` is `$null`, a reader that throws gives `$null`.
- `Get-UpdateStatus … -Hotpatch $true -Vbs $false` returns `HotpatchEnrolled = $true` and `VbsRunning = $false`, and both keys come after `LastResult`.
- `Format-Status` of a report with `HotpatchEnrolled = $null` writes `"HotpatchEnrolled":null`.

- [ ] **Step 2: Run them and see them fail**

Run (Windows): `Invoke-Pester tests/windows/Windows-Update-Status.Tests.ps1`
Expected: FAIL, `Get-VbsRunning` not recognised.

- [ ] **Step 3: Implement**

- `Get-VbsRunning -Reader`: the reader returns the `Win32_DeviceGuard` instance (`Get-CimInstance -Namespace root\Microsoft\Windows\DeviceGuard -ClassName Win32_DeviceGuard` in the real reader); `VirtualizationBasedSecurityStatus -eq 2` means running (Microsoft: *Validate enabled VBS and memory integrity features*).
- `Get-HotpatchEnrolled -Reader`: the real reader returns the DWORD `AllowRebootlessUpdates` under `HKLM\SOFTWARE\Microsoft\PolicyManager\current\device\Update` (64-bit view, as `Read-Machine`), or `$null` when absent. Microsoft documents the setting under that name (*Hotpatch updates*, the `Update/AllowRebootlessUpdates` policy) but not where Windows stores it: the header comment says so, and the server treats `$null` as "unknown", never as "not enrolled".
- `Get-UpdateStatus` takes `-Hotpatch` and `-Vbs` and adds the two keys after `LastResult`; the main block passes the readers' results. Update the header comment's sample line.
- `scripttemplates.settings("windows_update", …)` returns `{"collector": WINDOWS_UPDATE_COLLECTOR, "v": 1}`.

- [ ] **Step 4: Write the failing pytest test, then make it pass**

`tests/test_healthscripts.py::test_the_windows_update_model_embeds_its_marker`: `winget.embedded_config(scripttemplates.render("windows_update", {}))` equals `{"collector": "windows_update", "v": 1}`.

- [ ] **Step 5: Run everything**

Run: `uv run pytest -q` → all pass; `uv run ruff check . && uv run ruff format --check .` → clean; Pester on Windows → all pass (CI job `windows-scripts` otherwise).

- [ ] **Step 6: Docs and demo**

README / README.fr: add `HotpatchEnrolled` and `VbsRunning` to the model's field list (one line each: what it means, `null` when Windows does not say). `tests/demo.py`: the demo outputs of this model include both fields.

- [ ] **Step 7: Commit and push to #53**

```bash
git add src/iafd/scripts/detections/Get-WindowsUpdateStatus.ps1 src/iafd/scripttemplates.py tests/windows/Windows-Update-Status.Tests.ps1 tests/test_healthscripts.py tests/demo.py README.md README.fr.md
git commit -m "feat: the Windows Update status model reports hotpatch and VBS, and carries a marker"
git push
```

Add to #53's description, under *Not verified*: where Windows keeps the hotpatch policy (`AllowRebootlessUpdates`) is not documented; the field is `null` when the value is absent.

---

### Task 2: Reading the catalog for every Windows version

On `feat/windows-fleet`, rebased on `main` (see *Order of work*).

**Files:**
- Create: `src/iafd/windowsversions.py`
- Modify: `src/iafd/windowsbuild.py` (rename `_parse_date` to `parse_date`, update its callers)
- Modify: `tests/windowsbuild_data.py` (helpers below)
- Test: `tests/test_windowsversions.py`

**Interfaces:**
- Consumes: `windowsbuild.parse_date(value: object) -> datetime | None`.
- Produces:

```python
SEVERITIES = ("low", "moderate", "important", "critical")  # increasing

@dataclass(frozen=True)
class CatalogRevision:
    product: str          # "Windows 11" or "Windows 10"
    version: str          # "24H2"
    build: int
    revision: int
    kb: str
    released: datetime
    security: bool        # classification == "security"
    monthly: bool         # qualityUpdateCadence == "monthly"
    exploited: tuple[str, ...]   # cveNumber of cveSeverityInformation.exploitedCves
    severity: str         # cveSeverityInformation.maxSeverityLevel, lower case, "" if absent

def catalog_revisions(items: list[dict]) -> dict[int, list[CatalogRevision]]
def end_of_support(items: list[dict]) -> dict[tuple[str, str], datetime]
```

`catalog_revisions` keeps every quality item (any classification, any cadence) and every product revision whose `productName` is "Windows 10" or "Windows 11", keyed by build, sorted by revision ascending. `end_of_support` reads the `#microsoft.graph.windowsFeatureUpdateCatalogItem` items: product from "Windows 10"/"Windows 11" in `version` or `displayName`, version from the first `\d{2}H\d` in them, date from `endOfSupportDate`.

- [ ] **Step 1: Extend the test helpers**

In `tests/windowsbuild_data.py`: `revision(…, product: str = "Windows 11")`; `catalog_item(…, exploited: tuple[str, ...] = (), severity: str = "")`, which adds `cveSeverityInformation` with `maxSeverityLevel` and `exploitedCves` (`[{"cveNumber": c, "cveInformationUrl": ""}]`) only when one is given; new `feature_item(version_text: str, end: str | None) -> dict` with `@odata.type` `#microsoft.graph.windowsFeatureUpdateCatalogItem`, `displayName` and `version` set to `version_text`, `endOfSupportDate` = `end`.

- [ ] **Step 2: Write the failing tests** (`tests/test_windowsversions.py`)

- `test_the_catalog_keeps_every_classification_and_cadence`: a monthly security item (26100.7171), a non-security item (26100.7250), an out-of-band security item (26100.7300) → `catalog_revisions(items)[26100]` has revisions `[7171, 7250, 7300]` with `security`/`monthly` = `(True, True)`, `(False, True)`, `(True, False)`.
- `test_the_catalog_reads_exploited_vulnerabilities_and_severity`: item with `exploited=("CVE-2026-1111",)`, `severity="Critical"` → `exploited == ("CVE-2026-1111",)`, `severity == "critical"`.
- `test_the_catalog_reads_windows_10`: a revision with `product="Windows 10"`, build 19045 → present under 19045 with `product == "Windows 10"`, `version == "22H2"`.
- `test_unusable_revisions_are_skipped`: no `osBuild`, a `releaseDateTime` of `"soon"`, `productName` "Windows Server 2025", a non-dict entry → none kept, no exception.
- `test_end_of_support_comes_from_feature_items`: `feature_item("Windows 11, version 24H2", "2027-10-12T00:00:00Z")` → `{("Windows 11", "24H2"): datetime(2027, 10, 12, tzinfo=UTC)}`; an item with `end=None` and a quality item add nothing.

- [ ] **Step 3: Run them and see them fail**

Run: `uv run pytest tests/test_windowsversions.py -q` → FAIL (module missing).

- [ ] **Step 4: Implement** `windowsversions.py` (module docstring: pure functions, no Graph, no I/O) and the `parse_date` rename.

- [ ] **Step 5: Run** `uv run pytest -q` → all pass; ruff clean.

- [ ] **Step 6: Commit**

```bash
git add src/iafd/windowsversions.py src/iafd/windowsbuild.py tests/windowsbuild_data.py tests/test_windowsversions.py
git commit -m "feat: read Intune's update catalog for every Windows version"
```

---

### Task 3: Classifying each device

**Files:**
- Modify: `src/iafd/windowsversions.py`
- Test: `tests/test_windowsversions.py`

**Interfaces:**
- Consumes: Task 2's `CatalogRevision`, `catalog_revisions`, `end_of_support`.
- Produces:

```python
STATES = ("out_of_support", "behind", "unknown", "up_to_date")   # sort order, worst first
REASONS = ("not_reported", "no_revision", "catalog_unavailable", "build_not_in_catalog",
           "older_than_catalog", "revision_not_in_catalog")
STALE_SYNC_DAYS = 7
REPORT_FRESH_DAYS = 3
PORTAL_DEVICE = "https://intune.microsoft.com/#view/Microsoft_Intune_Devices/DeviceSettingsMenuBlade/~/overview/mdmDeviceId/"

@dataclass(frozen=True)
class Catalog:
    revisions: dict[int, list[CatalogRevision]]
    ends: dict[tuple[str, str], datetime]
    available: bool

def read_catalog(items: list[dict] | None) -> Catalog          # None -> available=False
def parse_report(output: str, updated: str, now: datetime) -> dict | None
def classify(device: dict, catalog: Catalog, report: dict | None, lag_days: int, now: datetime) -> dict
def fleet(devices: list[dict], catalog: Catalog, reports: dict[str, dict], lag_days: int, now: datetime) -> dict
```

`parse_report` returns `None` for empty text, text that is not a JSON object, or an object with `Error`; otherwise `{"version", "build", "last_kb", "last_update", "last_update_build", "days_since", "reboot_pending", "service_start", "service_status", "last_result", "hotpatch", "vbs", "reported_at", "fresh"}` from `DisplayVersion`, `Build`, `LastUpdateKB`, `LastUpdateDate`, `LastUpdateBuild`, `DaysSinceLastUpdate`, `RebootPending`, `WuauservStartType`, `WuauservStatus`, `LastResult`, `HotpatchEnrolled`, `VbsRunning`; a field of the wrong type becomes `None` (booleans stay `True`/`False`/`None`); `fresh` is `now - updated <= REPORT_FRESH_DAYS`.

`classify` returns one row: `id, name, user, user_name, email, portal_url, product, version, group, build, os_version, edition, is_server, state, reason, patch ({"kb", "released", "month"} or None), behind (int), oldest_missing ("YYYY-MM" or ""), exploited (list of CVE), severity, end_of_support (ISO or ""), last_sync, sync_days (int or None), not_syncing (bool), hotpatch (True/False/None), report (the parsed report or None)`. Every text field is a string, `""` when missing.

The rules, in order (copied from the spec; the tests pin them):

1. **Server**: `skuFamily` containing "server" (case-insensitive) → `is_server`, `group` "Windows Server", `user`, `user_name`, `email` emptied; it is still classified.
2. **Version**: `osVersion` `10.0.<build>[.<revision>]`; empty → state `unknown`, reason `not_reported`, group `not_reported`. The catalog revisions of the build give `product` and `version`; a build the catalog does not list → product by build (≥ 22000 "Windows 11", else "Windows 10"), version from the report's `DisplayVersion` when the report's build is this build, reason `build_not_in_catalog`. `group` = `f"{product} {version}"` (or the product alone).
3. **Unknown before anything else**: no revision → `no_revision`; `catalog.available` False → `catalog_unavailable`; revision below the lowest catalog revision of the build → `older_than_catalog`.
4. **Patch level**, revision listed in the catalog (any classification or cadence): the newest monthly security revision at or below it.
   **Revision not listed**: settled only when the report is about this exact build (`report.build == f"{build}.{revision}"` and `report.last_update_build` equal to it), `report.last_update` is a date, and `report.hotpatch is not False`: the patch level is the newest monthly security release published on or before that date. Otherwise `unknown`, `revision_not_in_catalog`.
5. **Missing**: security releases of the build (monthly or out-of-band) published after the patch level and whose revision the device has not reached (for a listed revision; for a settled hotpatch, every one published after the patch level). `exploited`/`severity` look at all of them; `behind` counts the monthly ones published at least `lag_days` before `now`; `oldest_missing` is the month of the oldest counted one.
6. **State**: end of support of `(product, version)` before `now` → `out_of_support` (whatever else); else `behind` > 0 → `behind`; else a reason → `unknown`; else `up_to_date`.
7. **Flags**: `sync_days` from `lastSyncDateTime`; `not_syncing` when > `STALE_SYNC_DAYS` or missing. `hotpatch` = `report.hotpatch` when there is a report.
8. **Portal link** only when `id` matches `healthscripts.GUID`.

`fleet` returns `{"groups": [...], "devices": [...]}`: devices sorted by `STATES` index, then `behind` descending, then name; one group per `group` value with `key, product, version, is_server, end_of_support, devices, up_to_date, behind, unknown, out_of_support`, PC groups first (Windows 11 newest version first, then Windows 10, then `not_reported`), "Windows Server" last.

Test data: `tests/windowsbuild_data.py` `MONTHLY` (24H2 build 26100: 7462 released 5 days ago, 7171 20 days ago, 6899 50 days ago), lag 14, `now` fixed.

- [ ] **Step 1: Write the failing tests**

- `test_a_device_on_the_newest_old_enough_release_is_up_to_date`: 10.0.26100.7171 → `up_to_date`, `patch["kb"] == "KB5070773"`, `behind == 0`.
- `test_a_device_two_releases_back_is_behind_by_one`: 10.0.26100.6899 → `behind`, `behind == 1` (7462 is younger than 14 days), `oldest_missing` = month of the 7171 release.
- `test_the_exploited_flag_ignores_the_delay_and_counts_out_of_band`: 7462 carries `CVE-2026-1111`, an out-of-band security 26100.7500 carries `CVE-2026-2222` with severity "Critical" → device 7171 stays `up_to_date` with `exploited == ["CVE-2026-1111", "CVE-2026-2222"]`, `severity == "critical"`.
- `test_a_non_security_revision_keeps_the_security_level_below`: non-security 26100.7250 listed, device on it → patch KB5070773.
- `test_a_revision_not_in_the_catalog_is_never_behind_on_its_build_alone`: device 26100.7300, nothing listed at 7300, no report → `unknown`, `revision_not_in_catalog`.
- `test_a_hotpatch_report_settles_the_patch_level`: same device, report `Build`/`LastUpdateBuild` "26100.7300", `LastUpdateDate` one day after the 7462 release, `HotpatchEnrolled` true → patch KB5072033, `up_to_date`; with `HotpatchEnrolled` null → same result.
- `test_a_report_that_does_not_describe_the_device_settles_nothing`: report `Build` "26100.7171" → `revision_not_in_catalog`; `HotpatchEnrolled` false → same.
- `test_a_version_past_its_end_of_support_ranks_first`: `ends[("Windows 11", "24H2")]` yesterday → device 7171 `out_of_support`.
- `test_what_cannot_be_told_is_never_up_to_date`: `""` → `not_reported`; `"10.0.26100"` → `no_revision`; `read_catalog(None)` → `catalog_unavailable`; build 22000 → `build_not_in_catalog`; 26100.100 → `older_than_catalog`; each `state == "unknown"`.
- `test_odd_device_fields_do_not_break_a_row`: `deviceName` 42, no user, no `lastSyncDateTime` → strings `""`/`"42"` as given, `not_syncing` True.
- `test_a_windows_10_device_is_grouped_as_windows_10`: build 19045 listed as Windows 10 22H2 → `group == "Windows 10 22H2"`.
- `test_a_server_is_listed_apart_without_contact`: `skuFamily` "ServerDatacenter", user set → `is_server`, `group == "Windows Server"`, `email == ""`.
- `test_parse_report_reads_known_fields_and_rejects_the_rest`: `'{"Error":"x"}'`, `"plain text"`, `""` → None; a full sample → typed fields; `"RebootPending":"yes"` → `reboot_pending is None`; a report 4 days old → `fresh` False.
- `test_fleet_sorts_worst_first_and_counts_each_group`: out-of-support, behind (2), behind (1), unknown, up to date → that order; the 24H2 group counts them.
- `test_the_portal_link_needs_a_guid`: id `"dev-1"` → `portal_url == ""`; a GUID → `PORTAL_DEVICE + id`.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest tests/test_windowsversions.py -q` → FAIL.

- [ ] **Step 3: Implement** the interfaces above in `windowsversions.py`. Keep each function under 50 lines (split `classify` into helpers for version, patch level, missing).

- [ ] **Step 4: Run** `uv run pytest -q` → all pass; ruff clean.

- [ ] **Step 5: Commit**

```bash
git add src/iafd/windowsversions.py tests/test_windowsversions.py
git commit -m "feat: classify each Windows device against the catalog and its status report"
```

---

### Task 4: Reading the devices' contact fields and the status reports

**Files:**
- Modify: `src/iafd/graph.py` (`managed_devices` `$select`)
- Create: `src/iafd/windowsversionsweb.py` (loading only, routes come in Task 5)
- Modify: `tests/fake_intune.py` (`add_device` fields)
- Test: `tests/test_windowsversions_web.py`

**Interfaces:**
- Consumes: `healthscripts.decode`, `healthscripts.device_row(state) -> dict` (`device_id`, `output`, `updated`), `winget.embedded_config`, `inventory.safe_id`, `graph.health_scripts()`, `graph.health_script(id)`, `graph.health_script_states(id)`, `scripttemplates.WINDOWS_UPDATE_COLLECTOR`, Task 3's `parse_report`.
- Produces: `windowsversionsweb.status_reports(graph: Graph, now: datetime) -> dict[str, dict]` (managed-device id → parsed report, newest `reported_at` wins across scripts); `windowsversionsweb.is_status_script(script: dict) -> bool`. Raises `GraphError` as Graph does (Task 5 decides what the page shows).

`managed_devices` adds `userDisplayName,emailAddress,skuFamily` to its `$select` (check the three names on the beta `managedDevice` page first). `FakeIntune.add_device` sets `userDisplayName` (from the user part of the UPN), `emailAddress` (= UPN) and `skuFamily` "Enterprise".

- [ ] **Step 1: Write the failing tests**

- `test_reports_come_from_marked_scripts_only`: one script rendered from the `windows_update` template, one `uptime` script, both with states for `dev-1` → only the first's report.
- `test_the_newest_report_wins_across_two_scripts`: two marked scripts, `dev-1` reported on 2026-11-20 and 2026-11-28 → the 28th.
- `test_a_script_listed_without_content_is_read_on_its_own`: the fake list leaves `detectionScriptContent` empty → `GET deviceHealthScripts/{id}` is called and the reports are found.
- `test_the_inventory_asks_for_the_contact_fields`: the `managedDevices` query's `$select` contains `userDisplayName`, `emailAddress`, `skuFamily`.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest tests/test_windowsversions_web.py -q` → FAIL.

- [ ] **Step 3: Implement** `status_reports` and `is_status_script` (content read on its own when the list leaves it empty, as `updatesweb._collector_of`), the `$select` change and the fake fields.

- [ ] **Step 4: Run** `uv run pytest -q` → all pass (existing inventory and Windows tests included); ruff clean.

- [ ] **Step 5: Commit**

```bash
git add src/iafd/graph.py src/iafd/windowsversionsweb.py tests/fake_intune.py tests/test_windowsversions_web.py
git commit -m "feat: read the devices' contacts and the Windows Update status reports"
```

---

### Task 5: The section, its page and the CSV export

**Files:**
- Modify: `src/iafd/config.py` (`FEATURE_PERMISSIONS`, `FEATURE_NEEDS`)
- Modify: `src/iafd/windowsversionsweb.py` (`register`)
- Modify: `src/iafd/web.py` (one `windowsversionsweb.register(...)` call next to `windowsbuildweb.register`)
- Modify: `tests/test_permissions.py` (the expected `features()` dict gains `windows_versions`)
- Test: `tests/test_windowsversions_web.py`

**Interfaces:**
- Consumes: Tasks 3–4; `windowsbuildweb.CATALOG_KEY`, `windowsbuildweb.DEVICES_KEY` (the same session cache, so both sub-tabs show the same data for 5 minutes); `sessioncache.cached`; `updatesweb.with_graph`; `WindowsBuildStore.settings()["lag_days"]`; `missing_permissions("scripts", session.permissions)`.
- Produces:
  - `register(app, current, allowed, identifier, make_graph, store: WindowsBuildStore) -> None`
  - `GET /api/windows-versions?refresh=` → `{"fetched_at", "lag_days", "catalog_available": bool, "scripts": {"allowed": bool, "found": int, "error": bool}, "groups": [...], "devices": [...]}` (groups and devices from `fleet`).
  - `POST /api/windows-versions/export` body `{"device_ids": [str, …]}` (at most 5000) → `text/csv; charset=utf-8` with a UTF-8 BOM, file name `windows-versions.csv`, one row per known id in the order given (unknown ids skipped), columns: device, user name, email, version, build, state, reason, patch month, patch KB, releases behind, oldest missing, exploited CVEs (space-separated), severity, end of support, last sync, hotpatch, reboot pending, Windows Update service, last result, last KB, report date, edition, portal link. Headers come from the locale of the request (`winver.csv_*` keys).
  - `windowsversionsweb.csv_cell(value: object) -> str`: text that starts with `=`, `+`, `-`, `@`, tab or carriage return gets a leading `'`; the `csv` module does the quoting.
  - Errors: `error.windows_versions_bad_export` (body not a list of strings, or more than 5000).

A catalog read that raises `GraphError` makes `read_catalog(None)` (all devices "cannot tell") and `catalog_available` False; a scripts read that raises `GraphError` gives `scripts.error` True and no reports; without the `scripts` section no script call is made.

- [ ] **Step 1: Write the failing tests**

- `test_the_section_is_locked_without_the_permission` (both routes): permissions `[BASE, INVENTORY]` → 403 `error.permission_missing` naming `DeviceManagementConfiguration.Read.All`, no catalog read.
- `test_read_permission_alone_opens_it`: permissions `[BASE, INVENTORY, "DeviceManagementConfiguration.Read.All"]` → 200.
- `test_the_page_lists_every_device_with_its_state`: demo seed → every `managedDevices` id appears once in `devices`; the 26100.6899 device is `behind`.
- `test_without_the_scripts_permission_the_page_still_answers`: no `DeviceManagementScripts.Read.All` → 200, `scripts.allowed` False, no request to `deviceHealthScripts`.
- `test_a_catalog_that_cannot_be_read_leaves_every_device_unknown`: `Graph.windows_update_catalog` monkeypatched to raise `GraphError(403, …)` → 200, `catalog_available` False, no device `up_to_date`.
- `test_both_sub_tabs_share_the_cached_catalog`: `GET /api/windows-build` then `GET /api/windows-versions` → one catalog query in the fake (`catalog_queries`).
- `test_the_export_neutralises_formulas_and_quotes`: a device named `=HYPERLINK("x")` and a user `-a,b` → cells `'=HYPERLINK(""x"")` (quoted) and `"'-a,b"`; the response starts with the BOM.
- `test_the_export_keeps_the_order_and_skips_unknown_ids`; `test_a_bad_export_body_is_refused` (`{"device_ids": "x"}`, 5001 ids → 400 `error.windows_versions_bad_export`).
- Update `test_each_section_names_the_permissions_it_needs` with `"windows_versions": {"available": False, "missing": [INVENTORY, "DeviceManagementConfiguration.Read.All"]}`.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest tests/test_windowsversions_web.py tests/test_permissions.py -q` → FAIL.

- [ ] **Step 3: Implement** the permissions, `register`, `csv_cell`, the routes and the `web.py` call; add `error.windows_versions_bad_export` and the `winver.csv_*` header keys to both locale files.

- [ ] **Step 4: Run** `uv run pytest -q` → all pass; ruff clean.

- [ ] **Step 5: Commit**

```bash
git add src/iafd/config.py src/iafd/windowsversionsweb.py src/iafd/web.py src/iafd/locales/en.json src/iafd/locales/fr.json tests/test_permissions.py tests/test_windowsversions_web.py
git commit -m "feat: serve the Windows versions of the fleet and their CSV export"
```

---

### Task 6: The sub-tab, and demo data to see it

**Files:**
- Create: `src/iafd/static/windowsversions.js`
- Modify: `src/iafd/static/windowsbuild.js` (`subTabs`: a third tab), `src/iafd/static/updates.js` (`showUpdates` fallback), `src/iafd/static/app.js` (route, `LOCKED_TABS`, `LOCKED_ABOUT`, the Updates nav tab, `showLocked`'s nav mapping), `src/iafd/static/style.css`
- Modify: `src/iafd/locales/en.json`, `fr.json`; `tests/test_locales.py` (`PREFIXES` gains `winver`)
- Modify: `tests/demo.py` (`seed_windows_versions`, called from `build`), `tests/windowsbuild_data.py` if more catalog data is needed

**Interfaces:**
- Consumes: Task 5's routes; `api, busy, button, config, currentScreen, drawNav, errorBox, h, lockedNote, setRoute, show, showLocked, t, table, when` from `app.js`; `subTabs` from `windowsbuild.js`; `flashBox` from `scripts.js`.
- Produces: `export async function showWindowsVersions(flash = null, refresh = false)` on route `#/updates/versions`; `subTabs(current)` accepts `"versions"`; `config.windows_versions` opens the Updates nav tab like `config.updates` and `config.windows_build`.

What the page shows (the spec, *Goals*): the head with the three sub-tabs; an intro; a folded **Where to check hotpatch** note with the three places of the spec (tenant setting, quality-update policies, the device's Settings page) and the report; the per-version summary table (with the end of support and a note that Microsoft's dates differ by edition); the script note (`lockedNote("scripts")` without the permission; a hint to deploy the **Windows Update status** model from the Scripts tab when `scripts.found` is 0; an error line when `scripts.error`); filters (version, state, exploited vulnerability missing, pending restart, not syncing, text search on device and user); **Copy email addresses** (the shown rows' unique non-empty emails, `; `-separated, to the clipboard, with a status message) and **Export CSV** (posts the shown ids, downloads the answer); the device table, worst first, the device name a link to `portal_url` (`target="_blank"`, `rel="noopener noreferrer"`) when present. Every value from Graph or a device is set as text. Badge classes for states reuse the existing ones (`failed`, `pilot`, `idle`, `ok`).

`seed_windows_versions(intune, now)`: add its PCs straight into `intune.devices` with GUID ids (the `dev-N` ids of `add_device` get no portal link), with names, users and contact fields; one per state of the spec (*Left to the builder*: a few PCs per version, one Windows 10, one not syncing, one with a pending restart, one missing a release with an exploited vulnerability, one without revision, one hotpatched settled by its report), one server, a deployed **Windows Update status** script (rendered from the template) with reports for most of them, feature items with an end of support passed for 23H2.

- [ ] **Step 1: Locale keys and the locale test**

Add `winver` to `PREFIXES` in `tests/test_locales.py`; add every `winver.*` key and `locked.about_windows_versions` used by the JS to both files. Run `uv run pytest tests/test_locales.py -q` → PASS only once both files have the same keys.

- [ ] **Step 2: Implement the page, the routing and the demo seed**

- [ ] **Step 3: Check it in the demo**

Run the demo (add a `demo-windows-fleet` entry to `D:\Intune\.claude\launch.json`, port 8090: `$env:PORT='8090'; uv --directory <worktree> run python -m tests.demo`), open `#/updates/versions`:
- every state appears, worst first; the link opens the portal URL in a new tab;
- each filter narrows the table and the summary is unchanged;
- **Copy email addresses** copies only the shown rows' addresses; **Export CSV** downloads a file whose rows are the shown ones;
- the sub-tab bar moves between winget, Windows and Windows versions; with only `DeviceManagementConfiguration.Read.All` and the inventory granted (demo `build(permissions=…)`), Windows versions opens and the two others are locked;
- no error in the browser console.

- [ ] **Step 4: Run** `uv run pytest -q` → all pass; ruff clean.

- [ ] **Step 5: Commit**

```bash
git add src/iafd/static/windowsversions.js src/iafd/static/windowsbuild.js src/iafd/static/updates.js src/iafd/static/app.js src/iafd/static/style.css src/iafd/locales/en.json src/iafd/locales/fr.json tests/test_locales.py tests/demo.py tests/windowsbuild_data.py
git commit -m "feat: the Windows versions sub-tab of Updates"
```

---

### Task 7: Documentation and screenshots

**Files:**
- Modify: `README.md`, `README.fr.md`, `CLAUDE.md`, `SECURITY.md`
- Modify: `docs/screenshots/make.js`; Create: `docs/screenshots/en/30-windows-versions.png`, `docs/screenshots/fr/30-windows-versions.png`; regenerate the other Updates shots whose sub-tab bar changed (23–29)

- [ ] **Step 1: README and README.fr, in step**

A section **The Windows versions sub-tab** after *The Windows sub-tab*: what the list shows and how "behind" is decided (the delay of the Windows sub-tab), the states and flags, hotpatch (how a PC on hotpatch is read, where to check the setting), end of support from the catalog only (dates differ by edition), the script columns and how to deploy the model, the follow-up (portal link, copy, CSV). Permission table: the new section and `DeviceManagementConfiguration.Read.All`. Graph reference: `managedDevice` (the three new fields), `windowsFeatureUpdateCatalogItem`, `windowsQualityUpdateCatalogItem` (`cveSeverityInformation`); check each link answers 200.

- [ ] **Step 2: CLAUDE.md and SECURITY.md**

CLAUDE.md layout table: a row for `windowsversions.py`, `windowsversionsweb.py`, `static/windowsversions.js`. *What only a real tenant can settle*: the items of the spec's last section, plus where Windows keeps `AllowRebootlessUpdates`. SECURITY.md (both languages): the read permission and the CSV export guard.

- [ ] **Step 3: Screenshots**

In `make.js`, a shot `30-windows-versions` after `29-windows-build-apply` (click the `winver.tab` sub-tab). Restart the demo before each language: `node docs/screenshots/make.js en`, then `fr`. Look at each new image.

- [ ] **Step 4: Run** `uv run pytest -q` and ruff → clean.

- [ ] **Step 5: Commit**

```bash
git add README.md README.fr.md CLAUDE.md SECURITY.md docs/screenshots/make.js docs/screenshots/en docs/screenshots/fr
git commit -m "docs: the Windows versions sub-tab"
```

Then finish the branch: push `feat/windows-fleet`, open a **draft** PR whose body says what was tested and, separately, that nothing was run against a real tenant (list the CLAUDE.md items), ending with `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
