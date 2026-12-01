# Following Windows updates: build compliance and update status — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the maintainer a WSUS-like follow-up of Windows updates: a README procedure for Intune's own reports, a Scripts-tab model that reports each device's update status, and a **Windows** sub-tab of **Updates** that manages one compliance policy holding the minimum Windows 11 build per version, raised by hand or automatically.

**Architecture:** Pure logic in `src/iafd/windowsbuild.py` (catalog → releases → proposed ranges, inventory versions, policy body); Graph calls in `graph.py`; settings and history in a store; routes in `windowsbuildweb.py` (registered like `updatesweb.register`); the page in `static/windowsbuild.js`; the automatic mode as a `DailyCheck` subclass in `windowsbuildcheck.py`, started at sign-in like `updatesweep.UpdateSweeper`. The Scripts model is one more template in `scripttemplates.py`.

**Tech Stack:** Python 3 / FastAPI, pytest, ruff; vanilla JS modules; Windows PowerShell 5.1, Pester 6.2, PSScriptAnalyzer 1.25; Playwright (screenshots, from the session scratchpad with `NODE_PATH`).

**Spec:** `docs/superpowers/specs/2026-12-01-windows-build-compliance-design.md` (read its *Calls made while writing* section: they are binding).

## Global Constraints

- Code, comments, commits in English; every shown string in `src/iafd/locales/en.json` **and** `fr.json`; server errors as `error.…` keys; `tests/test_locales.py` `PREFIXES` gains any new key group (`windows_build`).
- Delegated access only; Graph **beta**; each Graph call checked against the beta reference before it is written; the README *Microsoft Graph reference* list gains every new page.
- New section `windows_build`: `FEATURE_PERMISSIONS["windows_build"] = ("DeviceManagementConfiguration.ReadWrite.All",)`, `FEATURE_NEEDS["windows_build"] = ("device_inventory",)`.
- Files under 800 lines; `web.py`, `app.js`, `updates.js` get hook lines only.
- Device script: Windows PowerShell 5.1, settings through one `'@@CONFIG@@'` base64 JSON marker, one line of JSON ≤ 2000 characters, always `exit 0`, read-only (never searches for or installs updates), Pester for every branch, PSScriptAnalyzer `-Severity Error` clean.
- Policy display name `IntuneAppFastDeploy - Windows 11 minimum build`; description marker `[iafd:windows-build]`; the tool only ever PATCHes `validOperatingSystemBuildRanges` and the assignments of that policy.
- Threshold: latest `classification == "security"`, `qualityUpdateCadence == "monthly"` release of each allowed Windows 11 version, released at least `lag_days` ago (default 14). Automatic mode never lowers and never adds a first range.
- PR bodies say what was tested and, separately, that nothing ran on a real tenant (list the spec's *Only a real tenant can settle*).

## Review Focus

1. A catalog entry whose product revisions mix Windows 10 and Windows 11, or carry an unknown version name: only Windows 11 revisions of allowed versions count. → Task 4, `test_only_windows_11_revisions_of_allowed_versions_count`.
2. An apply that would leave a version (or the whole policy) without a range: listed before confirming; zero ranges refused. → Task 7, `test_an_apply_without_any_range_is_refused` and `test_the_preview_lists_devices_left_without_a_range`.
3. An empty `config` folder with the policy still in Intune: adopted by its marker, never duplicated. → Task 7, `test_a_marked_policy_is_adopted_not_created_twice`.
4. A proposal lower than the current threshold: automatic leaves it, manual shows it as a decrease. → Tasks 4 and 9, `test_a_lower_proposal_is_a_decrease`, `test_the_daily_check_never_lowers`.
5. Inventory `osVersion` values `10.0.26100`, `10.0.26100.7171`, `10.0.19045.5131`, empty: Windows 11 with unknown revision, Windows 11, not Windows 11, not reported. → Task 4, `test_inventory_versions_are_read`.

---

## PR 1 — the Scripts model and the README procedure

### Task 1: Scripts-tab model *Windows Update status*

**Files:**
- Create: `src/iafd/scripts/detections/Get-WindowsUpdateStatus.ps1`, `tests/windows/Windows-Update-Status.Tests.ps1`
- Modify: `src/iafd/scripttemplates.py` (`TEMPLATES["windows_update"] = {"file": "Get-WindowsUpdateStatus.ps1", "params": []}`, `settings()` returns `{}`), `src/iafd/static/scripts.js` (template labels map: `windows_update: "template.windows_update"`, hint `template.windows_update_hint`), locales, `tests/test_healthscripts.py` (PowerShell 5.1 token check covers the new template), `tests/demo.py` (a detection script from this model with varied device outputs), README.md / README.fr.md (models list)

**Interfaces:**
- Produces: script functions (Library mode): `Get-UpdateStatus -Registry <hashtable or $null> -History <object[]> -Now <datetime>` → ordered hashtable; `Format-Status` → the JSON line. Output keys exactly: `DisplayVersion`, `Build` (`"<CurrentBuild>.<UBR>"`), `LastUpdateKB`, `LastUpdateDate` (ISO date), `DaysSinceLastUpdate`, `RebootPending` (bool), `WuauservStartType`, `WuauservStatus`, `LastResult` (`Succeeded` / `Failed` / `…` from the history's result code).
- Sources: `HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion` (`DisplayVersion`, `CurrentBuild`, `UBR`); the Windows Update history through `Microsoft.Update.Session` → `CreateUpdateSearcher().QueryHistory(0, n)` (read-only; newest successful *Cumulative Update* title with a `KB\d+`); reboot pending from `HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending`, `HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired`, `PendingFileRenameOperations`; `Get-Service wuauserv`.

- [ ] **Step 1: Failing tests** — pytest: `test_the_windows_update_model_renders` (one `$ConfigBase64` line, ASCII-safe, offered by `catalogue()`), extend the PS 5.1 token test. Pester (render through `python -m iafd.scripttemplates windows_update`, Library mode, inputs injected, no admin rights): `reads the build and its revision`, `finds the last cumulative update and its KB`, `says when no cumulative update is in the history`, `detects each reboot-pending marker`, `reports the Windows Update service`, `writes one line of JSON under 2000 characters and exits 0, also from a 32-bit process`, `reports an error as {"Error":...} and still exits 0`, `passes analysis`.
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement** the script (header comment like `Get-InstalledApps.ps1`), the template entry, labels, locales, demo script.
- [ ] **Step 4: Run** `uv run pytest -q`, ruff, Pester on the new file — expected PASS.
- [ ] **Step 5: Commit** `feat: a Scripts model that reports the Windows Update status of each device`

### Task 2: README procedure — following Windows updates

**Files:** Modify `README.md`, `README.fr.md` (new section *Following Windows updates* / *Suivre les mises à jour Windows*, in step, with a contents entry).

- [ ] **Step 1: Write** the procedure (spec, *Part 1*): *Tenant administration > Connectors and tokens > Windows data*; the Settings-catalog diagnostic-data policy (*Allow Telemetry* ≥ *Required*, device name allowed); where the reports are; optional Windows Update for Business reports (Azure Monitor, Log Analytics); then the Scripts model (link to its section). Say the portal names may move.
- [ ] **Step 2: Commit** `docs: how to follow Windows updates with Intune`; open the PR 1 draft.

---

## PR 2 — the Windows sub-tab (manual mode)

### Task 3: The `windows_build` section

**Files:** Modify `src/iafd/config.py:16-28`, `tests/test_permissions.py` (exact `features()` dict).

- [ ] Failing test: `windows_build` missing `[INVENTORY, "DeviceManagementConfiguration.ReadWrite.All"]` with only BASE; available with both. Implement; full suite green; commit `feat: the Windows build section and its permission`.

### Task 4: Releases, thresholds and inventory versions (pure)

**Files:** Create `src/iafd/windowsbuild.py`, `tests/test_windowsbuild.py`.

**Interfaces (produces):**
- `MARKER = "[iafd:windows-build]"`, `POLICY_NAME = "IntuneAppFastDeploy - Windows 11 minimum build"`, `HIGH_REVISION = 65535` (one constant; a real-tenant question), `WINDOWS_11_FIRST_BUILD = 22000`, `LAG_DAYS = 14`.
- `@dataclass(frozen=True) class Release: version: str; build: int; revision: int; kb: str; released: datetime`
- `releases(items: list[dict]) -> dict[str, list[Release]]` — Windows 11 revisions of monthly security items, per `versionName`, newest first; ignores malformed entries.
- `propose(by_version: dict[str, list[Release]], versions: list[str], lag_days: int, now: datetime) -> dict[str, Release | None]`
- `range_of(release: Release) -> dict` → `{"@odata.type": "#microsoft.graph.operatingSystemVersionRange", "description": "Windows 11 <version> (<kb>)", "lowestVersion": "10.0.<build>.<revision>", "highestVersion": "10.0.<build>.<HIGH_REVISION>"}`
- `current_ranges(policy: dict) -> dict[int, tuple[int, int]]` — build → (lowest revision, highest revision), from `validOperatingSystemBuildRanges`.
- `compare(current: tuple[int, int] | None, proposed: Release | None) -> str` — `"same" | "raise" | "lower" | "first" | "missing"`.
- `device_version(os_version: str) -> tuple[int, int | None] | None` — (build, revision or None) for Windows 11; None otherwise.
- `fleet(devices: list[dict], thresholds: dict[int, int]) -> dict` — per build: `devices`, `below`, `revision_unknown`; plus `other_windows_11` (builds with no threshold) and `not_reported`.
- `policy_body(ranges: list[dict], grace_days: int) -> dict` — `#microsoft.graph.windows10CompliancePolicy`, `displayName`, `description` with `MARKER`, `validOperatingSystemBuildRanges`, `scheduledActionsForRule` with the required block action (`gracePeriodHours = grace_days * 24`), `roleScopeTagIds: ["0"]`.
- `is_ours(policy: dict) -> bool` — `MARKER` in the description and the Windows type.

- [ ] **Step 1: Failing tests** (fixtures: catalog items shaped like the beta reference sample, with real-looking builds `26100` / `26200`): `test_releases_keep_monthly_security_windows_11_revisions`, `test_only_windows_11_revisions_of_allowed_versions_count`, `test_the_proposal_waits_lag_days` (a release 10 days old is skipped with lag 14, taken with lag 7), `test_a_version_absent_from_the_catalog_has_no_proposal`, `test_ranges_are_built_from_a_release`, `test_a_lower_proposal_is_a_decrease`, `test_a_version_without_range_is_a_first`, `test_inventory_versions_are_read` (the five values of Review Focus 5), `test_fleet_counts_devices_below_and_apart`, `test_the_policy_body_is_marked_and_holds_only_ranges`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS. **Step 5: Commit** `feat: Windows 11 thresholds from Intune's update catalog`

### Task 5: Settings and history store

**Files:** Modify `src/iafd/store.py` (class `WindowsBuildStore`, same pattern as `PreferencesStore`/`RuleStore`: lock, read-modify-write, atomic replace), tests in `tests/test_store.py` or a new `tests/test_windowsbuild_store.py`.

**Interfaces:** `settings() -> dict` (defaults `{"mode": "manual", "lag_days": 14, "grace_days": 0, "versions": None, "policy_id": ""}`), `update_settings(changes: dict) -> dict` (validates: mode in manual/automatic, `lag_days` 0–60, `grace_days` 0–30, versions = list of `^\d{2}H\d$`; `StoreError("error.windows_build_bad_setting")`), `history() -> list[dict]`, `add_history(entry: dict)` (newest first, 200 at most).

- [ ] Failing tests (defaults, validation, cap, file without keys reads) → implement → PASS → commit `feat: settings and history of the Windows build policy`.

### Task 6: Graph calls and the fake tenant

**Files:** Modify `src/iafd/graph.py`, `tests/fake_intune.py`, tests.

**Interfaces:** `windows_update_catalog() -> list[dict]` (`GET /deviceManagement/windowsUpdateCatalogItems`, paged; if the list leaves `productRevisions` out, read with `$expand=productRevisions` — check the reference), `compliance_policies() -> list[dict]`, `compliance_policy(id) -> dict`, `create_compliance_policy(body) -> dict`, `patch_compliance_policy(id, body) -> None`, `compliance_policy_assignments(id) -> list[dict]`, `assign_compliance_policy(id, assignments) -> None` (`POST …/assign` with `{"assignments": [...]}` — check the exact body name in the reference). Ids through `inventory.safe_id` / GUID checks before any URL.
Fake: catalog items with product revisions (seeded), compliance policies store with GET/POST/PATCH/assign/assignments, a refusal switch for each write.

- [ ] Failing tests through the fake (each call's method, path and body) → implement → PASS → commit `feat: Graph calls for the update catalog and compliance policies`.

### Task 7: Routes

**Files:** Create `src/iafd/windowsbuildweb.py` (`register(app, current, allowed, identifier, make_graph, store)`), `tests/test_windowsbuild_web.py`; modify `src/iafd/web.py` (store + register: hook lines).

**Interfaces:** the routes of the spec's API table, plus `GET /api/windows-build` returning `{settings, policy: {id, exists, assignments}, rows: [{version, build, current, proposed, change, release: {kb, released}, devices, below, revision_unknown}], other_windows_11, not_reported, history, fetched_at}` (catalog and inventory cached per session with `sessioncache`); `POST /api/windows-build/apply` with `{"confirm": true}` after a preview (`POST /api/windows-build/apply` without `confirm` answers the preview: changes per version and the devices left without a range).

- [ ] **Step 1: Failing tests** — locked without the permission (403 `error.permission_missing`); `test_a_marked_policy_is_adopted_not_created_twice`; `test_creating_the_policy_sends_only_ranges_and_no_assignment`; `test_the_preview_lists_devices_left_without_a_range`; `test_an_apply_without_any_range_is_refused` (`error.windows_build_no_range`); `test_apply_patches_only_the_ranges_and_writes_history`; `test_a_deleted_policy_is_reported_and_can_be_created_again`; `test_assignments_replace_and_are_read_back`; `test_devices_below_a_threshold_are_listed`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** full suite, ruff — PASS. **Step 5: Commit** `feat: routes of the Windows build policy`.

### Task 8: The Windows sub-tab

**Files:** Create `src/iafd/static/windowsbuild.js`; modify `static/updates.js` / `static/app.js` (sub-tabs **Applications (winget)** | **Windows** under **Updates**, routes `#/updates` and `#/updates/windows`, the tab opens when `config.updates || config.windows_build`, each sub-tab locked on its own), `style.css`, locales, `tests/demo.py` (catalog, a policy left uncreated, devices with `osVersion` on 24H2 and 25H2, some below), `docs/screenshots/make.js` (two shots), README.md / README.fr.md (the sub-tab, the warning about conditional access, the settings).

- Page: settings panel (mode, lag days, grace days, allowed versions with the versions found in the catalog and the fleet); the policy panel (create; assignments with `stageEditor`; the conditional-access warning and pilot advice); per-version table (current → proposed, release KB and date, devices, below) with a list of devices below on demand; **Apply** (preview, confirmation listing decreases and devices left without a range); history table. All device-provided text as text nodes.
- [ ] Locales → page → `uv run pytest -q` (locales) → demo checked in a browser (both themes, 375 px card layout, 1100 px French, locked sub-tab) → screenshots regenerated (only the changed shots committed) → commit `feat: the Windows sub-tab of Updates` → open the PR 2 draft.

---

## PR 3 — automatic mode

### Task 9: The daily check

**Files:** Create `src/iafd/windowsbuildcheck.py` (`WindowsBuildCheck(DailyCheck)`, feature `windows_build`, subject `"Windows build"`), wire it in `web.py` at sign-in next to the two sweeps (hook lines), tests `tests/test_windowsbuild_check.py`.

**Behaviour:** only when `settings.mode == "automatic"` and a policy id is set (or a marked policy is found); reads catalog + policy; for each allowed version with a current range, raises it when the proposal is higher; leaves `first`, `lower`, `missing` alone (logged); one PATCH when anything changed; a history entry `{"automatic": true, "by": <account of the sign-in>, ...}`; a Graph error → logged, the check does not count as done.

- [ ] **Step 1: Failing tests:** `test_the_daily_check_raises_existing_ranges`, `test_the_daily_check_never_lowers`, `test_the_daily_check_never_adds_a_first_range`, `test_manual_mode_does_nothing_at_sign_in`, `test_without_a_policy_nothing_is_written`, `test_a_graph_error_does_not_count_the_check`, `test_the_history_names_the_account_of_the_sign_in`.
- [ ] **Step 2–4:** implement, full suite + ruff green.
- [ ] **Step 5: Commit** `feat: raise the Windows build thresholds automatically once a day`.

### Task 10: Documentation

**Files:** README.md / README.fr.md (automatic mode: when it runs, what it never does, history), `CLAUDE.md` (layout rows; *What only a real tenant can settle*: the spec's list).

- [ ] Write, commit `docs: automatic mode of the Windows build policy`, open the PR 3 draft.

## Verification (each PR)

- `uv run pytest -q`; `uv run ruff check . && uv run ruff format --check .`; Pester (`tests/windows/`, CI job `windows-scripts`).
- The demo in a browser on a dedicated `launch.json` entry pointing at the worktree (`uv --directory <worktree>`); screenshots with `node docs/screenshots/make.js en|fr`, the demo restarted before each.
- PR body: tested vs not verified on a real tenant.
