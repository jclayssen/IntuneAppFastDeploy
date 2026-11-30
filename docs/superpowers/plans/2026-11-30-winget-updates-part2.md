# Pending winget updates, part 2 (pushing) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** From the Updates section, push the winget update of picked applications, each on its own, to every device that reported it or to picked devices, through one Win32 app + Entra device group per (winget Id, scope); follow, end and expire those rules.

**Architecture:** Three refactors first, without behaviour change: a generic JSON rule store, a daily-check base class, and device-group helpers taken out of `publish.py`. Then a device script `Update-WingetPackage.ps1` (rendered with the shared winget functions), a pure module `updaterule.py` building the Graph payloads, a workflow module `updatepush.py` (push one package, extend, finish), a sweeper `updatesweep.py`, routes in a new `updaterulesweb.py`, and the interface in `static/updates.js` + a new `static/updaterules.js`.

**Tech Stack:** Python 3 / FastAPI / httpx, pytest against `tests/fake_intune.py`; Windows PowerShell 5.1 + Pester 5 (CI job `windows-scripts`); vanilla JS, no build step.

**Spec:** `docs/superpowers/specs/2026-11-30-winget-updates-design.md` (sections *Server side — pushing*, *Permissions*, *API*, *Interface*, *Delivery → Part 2* with its carried-over notes). Project rules: `CLAUDE.md`.

## Global Constraints

- Delegated access only; Graph **beta**; every new Graph call checked against the Graph beta reference before it is written, and its page added to the README list (Development → Microsoft Graph reference).
- Nothing here is verified on a real tenant: tests run against `tests/fake_intune.py`, scripts against Pester on Windows.
- Device scripts: Windows PowerShell 5.1 (no `??`, `?.`, ternary, `&&`), settings as base64 JSON in `$ConfigBase64 = '@@CONFIG@@'`, mode in `'@@MODE@@'`; arguments through `ProcessStartInfo`, never `cmd`; **one Pester test per branch**.
- A winget Id only travels after `winget.package_id()`; never in a Graph URL/filter; in the display name and nickname only after validation/slugging.
- Every shown string in `src/iafd/locales/en.json` and `fr.json` (same keys); server errors are `error.…` keys.
- `web.py` (1174 lines) and `app.js` (2353 lines) get **hook lines only**; new code goes in new modules. Files stay under 800 lines.
- Limits: **20 packages per push, 2000 devices per package**, member adds in **batches of 20**, history **200 entries**, rules expire after **30 days**.
- Win32 app: display name `Update - <Id> (<scope>)`, publisher `IntuneAppFastDeploy`, run as `system` (machine) / `user` (user), uninstall `cmd.exe /c exit 0`, return codes 0 success / 3010 softReboot / 1641 hardReboot / 1618 retry, assignment **Required** to the rule's group, notifications `hideAll`; mail nickname `iafd-update-<slug>-<app id[:8]>`.
- Commits: conventional (`feat:`, `refactor:`, `test:`, `docs:`), English, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Work only in the worktree `D:\Intune\IntuneAppFastDeploy\.claude\worktrees\winget-push`, branch `feat/winget-updates-push`.
- Checks after each task: `uv run ruff check . && uv run ruff format --check .` and `uv run pytest -q`. Pester runs only on Windows: `Invoke-Pester tests/windows -Output Detailed` (this machine is Windows; Pester 5 must be available — if `Get-Module -ListAvailable Pester` shows only 3.x, say so rather than installing).

## Calls made for this plan (not in the spec; flag them in the PR)

- **Expiry counts from the later of `created_at` and `extended_at`**: devices added on day 29 still get 30 days.
- **Requirement mode prints `present` when winget fails**: a device that reported the update must not turn *not applicable* (which would end the rule) because winget hiccupped.
- **Logs**: as SYSTEM only in `%ProgramData%\Microsoft\IntuneManagementExtension\Logs` (admin-only), as the user only in the user's `%TEMP%`; never `C:\Windows\Temp`. No log otherwise.
- **Removals keep adding members one by one** (`batch_size=1`); only updates use the batched `members@odata.bind` PATCH, so the removal path's Graph calls do not change.
- **A rule is "done" when every device stored in the rule** (not every device Intune lists) has `installed` or `notApplicable`.

## Review Focus

1. A package picked twice in one push, or pushed again while its rule is active → one rule, devices merged, no second app (Task 7 test `test_second_push_extends_rule`, Task 7 test `test_duplicate_package_in_one_push_refused`).
2. A device id the browser sends that did not report this update (or not a GUID, or another scope's device) → whole push refused before any Graph write (Task 8 `test_push_refuses_unknown_device`).
3. The session expiring in the middle of a 5-package push → done ones kept, the rest marked `not_attempted`, no half-made app left (Task 7 `test_auth_error_marks_rest_not_attempted`).
4. The user-scope script running as SYSTEM, or winget not found / too old → refuses, exits 1 in Install, never touches PATH (Task 5 Pester `refuses user scope as SYSTEM`).
5. A rule whose app was deleted in the portal, or an administrator without rights on it (403) → 404 cleans the rule, 403 stops the check without counting it (Task 9 `test_app_gone_cleans_rule`, `test_403_stops_check_not_completed`).

---

### Task 1: Generic rule store (refactor) + `UpdateStore`

**Files:**
- Modify: `src/iafd/store.py` (the `RemovalStore` class)
- Test: `tests/test_update_store.py` (new); existing `tests/test_removal*.py` must pass unchanged

**Interfaces:**
- Produces: `class RuleStore` with `__init__(self, config_dir: Path, file_name: str)` and every method `RemovalStore` has today (`all, get, save, delete, known_ids, adopt, replace, ended, end`), same behaviour. `class RemovalStore(RuleStore)` with `__init__(self, config_dir)` → `removals.json`. `class UpdateStore(RuleStore)` → `updates.json`, plus `active_for(self, package_id: str, scope: str) -> dict | None` (case-insensitive Id match). `HISTORY_LIMIT = 200` shared.

- [ ] **Step 1:** Write `tests/test_update_store.py`: `test_update_store_file_is_updates_json` (save then `(tmp_path/"updates.json").exists()` and `removals.json` does not); `test_active_for_matches_id_casefolded` (rule `{"id":"a","package_id":"Git.Git","scope":"machine"}` found by `active_for("git.git","machine")`, not by `active_for("Git.Git","user")`); `test_history_capped_at_200` (end 205 rules → `len(ended()) == 200`, newest first).
- [ ] **Step 2:** `uv run pytest tests/test_update_store.py -q` → FAIL (`UpdateStore` missing).
- [ ] **Step 3:** Move the body of `RemovalStore` into `RuleStore`, keyed by `file_name`; `RemovalStore`/`UpdateStore` are thin subclasses; keep the class docstrings (rename the removal-specific one to `RemovalStore`).
- [ ] **Step 4:** `uv run pytest -q` → all pass.
- [ ] **Step 5:** Commit `refactor: share the JSON rule store between removals and updates`.

### Task 2: Device-group helpers (refactor) + batched member adds

**Files:**
- Create: `src/iafd/devicegroups.py`
- Modify: `src/iafd/publish.py` (`target_devices`, `finish_removal` use the helpers), `src/iafd/graph.py` (new `add_group_members`), `tests/fake_intune.py` (`PATCH /groups/{id}` with `members@odata.bind`)
- Test: `tests/test_devicegroups.py` (new); `tests/test_removals.py`, `tests/test_removal_recovery.py` unchanged and green

**Interfaces:**
- Produces in `devicegroups.py`:
  - `class ObjectIds` — per-job cache: `__init__(self, graph: Graph)`, `of(self, azure_ad_device_id: str | None) -> str | None` (calls `graph.entra_device_object_id` once per id).
  - `ensure_group(graph: Graph, group: dict | None, name: str, description: str, nickname: str) -> dict` → existing group or a new `{"id", "name", "devices": []}`.
  - `add_devices(graph: Graph, group: dict, devices: list[dict], ids: ObjectIds, batch_size: int = 1) -> tuple[dict, list[str]]` → new group dict (immutable: `devices` list copied) and names of devices without an Entra object. `devices` items are managed devices (`id`, `deviceName`, `azureADDeviceId`). Already-known `id`s skipped.
  - `delete_group(graph: Graph, group: dict | None, rule_id: str) -> str` → `""` when deleted, gone (404) or none; otherwise the group's name (logged warning, same text as today).
- Produces in `graph.py`: `add_group_members(self, group_id: str, object_ids: list[str]) -> None` — `PATCH /groups/{group_id}` with `{"members@odata.bind": [f"{base}/directoryObjects/{id}", ...]}` (≤ 20, checked); on HTTP 400 whose message contains "already exist", falls back to `add_group_member` for each id. Check the beta page *Add members* (`group-post-members`, example "Add multiple members to a group in a single request") first and add it to the README list in Task 12.
- Fake: `PATCH /groups/{id}` with `members@odata.bind` adds every object id; answers 400 `"One or more added object references already exist"` if any is already a member; more than 20 → 400.

- [ ] **Step 1:** Tests in `tests/test_devicegroups.py` against the fake: `test_add_devices_batches_of_20` (45 devices with Entra ids, `batch_size=20` → fake counts 3 PATCH requests, group has 45 members), `test_add_devices_skips_known_and_reports_missing` (one device without `azureADDeviceId` → its `deviceName` in missing), `test_batch_already_member_falls_back_one_by_one`, `test_object_ids_resolved_once` (same device twice across two `add_devices` calls with one `ObjectIds` → one `/devices` GET), `test_delete_group_404_is_quiet` (returns `""`), `test_delete_group_403_returns_name`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement `devicegroups.py`, `Graph.add_group_members`, the fake route; rewrite `publish.target_devices` (`batch_size=1`, a fresh `ObjectIds`, same nickname `iafd-removal-…`, same names/description) and the group part of `finish_removal` with `delete_group`.
- [ ] **Step 4:** `uv run pytest -q` → all pass (removal tests unchanged).
- [ ] **Step 5:** Commit `refactor: take the device-group helpers out of the removal workflow`.

### Task 3: Daily-check base (refactor)

**Files:**
- Create: `src/iafd/dailycheck.py`
- Modify: `src/iafd/removalsweep.py`
- Test: `tests/test_dailycheck.py` (new); `tests/test_removal_sweep.py` unchanged and green

**Interfaces:**
- Produces: `CHECK_INTERVAL = 24 * 3600`; `@dataclass(frozen=True) class SweepResult(completed: bool, ended: list[dict])` (moved; `removalsweep` re-exports it); `reason(exc: Exception) -> str` (moved `_reason`); `class DailyCheck` with `__init__(self, feature: str, thread_name: str, logger: logging.Logger)`, attributes `clock`, `start`, `running`, `last_done`, methods `on_sign_in(session) -> bool` (skips when `missing_permissions(feature, …)`), `_check(session)`, abstract `run(session) -> SweepResult`, and `signed_out(exc: AuthError, ended: list[dict]) -> SweepResult` (same log text, subject word from a class attribute `subject = "removal"`/`"update"`).
- `RemovalSweeper(DailyCheck)` keeps its constructor signature and its `run`/`_finished`/`_end`.

- [ ] **Step 1:** `tests/test_dailycheck.py`: a tiny subclass whose `run` returns `SweepResult(True, [])`: `test_runs_once_a_day` (second `on_sign_in` within 24 h → False; after `clock` + 24 h → True), `test_not_completed_retries_next_sign_in`, `test_missing_feature_permission_skips`, `test_start_failure_resets_running`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement; move code, do not change log messages of the removal sweep. **Step 4:** `uv run pytest -q` → pass. **Step 5:** Commit `refactor: a daily-check base shared by the rule sweeps`.

### Task 4: Winget hardening carried over from part 1

**Files:**
- Modify: `src/iafd/scripts/winget/Winget-Common.ps1` (`Stop-WingetTree`, `Invoke-Winget`, new `Test-RunningAsSystem`), `src/iafd/updatesweb.py` (`_collector_of` / `_load`)
- Test: `tests/windows/Winget-Common.Tests.ps1`, `tests/test_updates_web.py`

**Interfaces:**
- Produces: `Test-RunningAsSystem` → `[Security.Principal.WindowsIdentity]::GetCurrent().IsSystem` (a function so Pester can mock it). `Invoke-Winget` restricts `PATH` and the working folder when `$Scope -eq 'machine'` **or** `Test-RunningAsSystem`. `Stop-WingetTree` calls `[System.Diagnostics.Process]::GetProcessById($ProcessId).Kill()` (errors swallowed: the process may be gone) when taskkill cannot start, does not end in 10 s, or exits non-zero. `Invoke-Winget` reads standard output with `BaseStream.CopyToAsync` into a `MemoryStream` and, when the 5-second wait gives up, decodes the bytes copied so far (UTF-8) instead of dropping everything.
- `updatesweb._load`: a `GraphError` while reading one script (`health_script`) or its states skips that script with a warning; the list still answers.

- [ ] **Step 1:** Pester: `Invoke-Winget uses the restricted PATH when running as SYSTEM even for user scope` (mock `Test-RunningAsSystem` → `$true`, fake winget prints `$env:PATH`; assert it equals `Get-WingetSearchPath` output); `Stop-WingetTree falls back to Kill when taskkill fails` (point `$env:SystemRoot` at a folder without taskkill in a child scope, start `ping -n 30 127.0.0.1`, call, assert `HasExited`); `Invoke-Winget keeps the output printed before the wait gave up` (WingetFake mode that prints a line then starts a child holding the pipe, timeout 1 s; assert `Lines` contains the line). pytest: `test_updates_list_skips_unreadable_script` (fake `health_script` 500 for one script → 200, other collector still read).
- [ ] **Step 2:** Run (`Invoke-Pester tests/windows/Winget-Common.Tests.ps1`, `uv run pytest tests/test_updates_web.py`) → FAIL.
- [ ] **Step 3:** Implement. **Step 4:** Both green, plus `Invoke-Pester tests/windows` whole. **Step 5:** Commit `fix: winget as SYSTEM always gets the restricted PATH; kill and partial output fallbacks`.

### Task 5 (run after Task 6, which renders it): Device script `Update-WingetPackage.ps1`

**Files:**
- Create: `src/iafd/scripts/Update-WingetPackage.ps1`, `tests/windows/Update-WingetPackage.Tests.ps1`, fixtures under `tests/windows/fixtures/winget/` (`list-found.txt`, `list-none.txt`, `list-approx.txt`)
- Modify: `tests/windows/WingetFake.ps1` only if a new canned exit code/output is needed

**Interfaces:**
- Consumes: `Find-Winget`, `Invoke-Winget`, `Compare-WingetVersion`, `ConvertTo-CleanLine`, `Get-WingetToken`, `Test-RunningAsSystem` (Task 4), the include line `# @@WINGET-COMMON@@`.
- Produces: script with `param([ValidateSet('Install','Detect','Requirement','Library')][string]$Mode = '@@MODE@@')`, `$ConfigBase64 = '@@CONFIG@@'` holding `{package_id, scope, target, slug, timeout_seconds}`. Functions (tested in Library mode): `Get-UpdateLogFile`, `Write-Log`, `Test-ScopeAllowed` (false when user scope and `Test-RunningAsSystem`), `Get-InstalledVersion` (runs `list --id <id> --exact --scope <scope> --source winget --accept-source-agreements --disable-interactivity`; returns the version token right after the token equal to the Id (case-insensitive) on a data row, `$null` when no row, `'?'` when the version starts with `<` or `>`), `ConvertTo-IntuneExitCode([int]$WingetCode, [bool]$TimedOut)`, `Invoke-Main`.
- Behaviour:
  - 64-bit relaunch exactly like `Remove-Software.ps1` (passes `-Mode`).
  - Install: refused scope / winget missing / too old (`1.4.3132-preview`, same constant as the collector) → log, exit 1. Else `upgrade --id <id> --exact --scope <scope> --source winget --silent --accept-package-agreements --accept-source-agreements --disable-interactivity`, timeout `timeout_seconds` (default 1800, clamped 60–3600 by the server). Exit mapping, **each value checked against winget-cli `doc/windows/package-manager/winget/returnCodes.md` and cited in a comment**: 0, UPDATE_NOT_APPLICABLE, NO_APPLICATIONS_FOUND, INSTALL_ALREADY_INSTALLED → 0; INSTALL_REBOOT_REQUIRED_TO_FINISH, INSTALL_REBOOT_REQUIRED_FOR_INSTALL → 3010; INSTALL_REBOOT_INITIATED → 1641; INSTALL_PACKAGE_IN_USE, INSTALL_INSTALL_IN_PROGRESS, INSTALL_FILE_IN_USE → 1618; time-out → 1618; anything else → 1 with `0x%08X` logged.
  - Detect: version ≥ `target` (`Compare-WingetVersion`) → `Write-Output ('Up to date: ' + $version)`; otherwise nothing. Always exit 0, also on refused scope or error.
  - Requirement: package row found → `present`, no row → `absent`; refused scope → `absent`; winget missing or failing → `present` (see *Calls made*). Always exit 0.
  - Log name `IAFD-Update-<slug>.log`: as SYSTEM only the IME Logs folder, as the user only `$env:TEMP`; never fails the script.

- [ ] **Step 1:** Pester, one `It` per branch, rendering the script through `python -m iafd.updaterule` (Task 6 — write Task 6's `main` first if needed, or render with a test helper that replaces the two markers): install success 0; each mapped code (one `It` per row of the table above) ; timeout → 1618; refused user scope as SYSTEM → 1 and winget never started; winget missing → 1; too old → 1; Detect up to date / older / approximate `'?'` / not listed / error → output; Requirement present / absent / refused scope absent / winget failing present; log goes to IME folder as SYSTEM and to TEMP as user (mock `Test-RunningAsSystem`); arguments passed as an array (assert WingetFake received `--exact` and the Id as separate arguments).
- [ ] **Step 2:** Run `Invoke-Pester tests/windows/Update-WingetPackage.Tests.ps1` → FAIL. **Step 3:** Write the script. **Step 4:** Green. **Step 5:** Commit `feat: a device script that updates one winget package`.

### Task 6: `updaterule.py` — settings, rendering, Graph payloads

**Files:**
- Create: `src/iafd/updaterule.py`, `tests/test_updaterule.py`

**Interfaces:**
- Consumes: `winget.package_id`, `winget.SCOPES`, `scripttemplates.include_winget_common`, `removal.encode_script`, `removal.slug`, `appmodel.assignment_for`.
- Produces:
  - `TEMPLATE`, `MODES = ("Install","Detect","Requirement")`, `NAME = "Update - {id} ({scope})"`, `PUBLISHER = "IntuneAppFastDeploy"`, `MARKER = "Update rule by IntuneAppFastDeploy: it ends once its devices are up to date, or after 30 days."`, `NICKNAME = "iafd-update-"`, `GROUP_NAME = "IntuneAppFastDeploy update - "`, `EXPIRY_DAYS = 30`, `RUN_AS = {"machine": "system", "user": "user"}`.
  - `clean_config(raw: dict) -> dict` → `{package_id, scope, target, slug, timeout_seconds}`; raises `UpdateError("error.updates_bad_id")` etc. (`UpdateError(ValueError)` with `.detail`, registered in `jobs.describe_error` and the web error handler like `RemovalError`).
  - `render_script(config: dict, mode: str) -> str`; `script_file_name(config) -> str` (`Update-<slug>.ps1`).
  - `description(config: dict, reported_name: str) -> str` (MARKER first, then `Brings <Id> to <target> or later (<scope> scope).`, then `Name reported by the devices: <name>` with control/format characters dropped, ≤ 1000 chars).
  - `detection_rule(config) -> dict`, `requirement_rule(config) -> dict` (runAsAccount from `RUN_AS[scope]`, `comparisonValue: "present"`).
  - `app_body(config: dict, reported_name: str) -> dict` (fields of *Global Constraints*; `displayVersion` = target; `installCommandLine` = `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "<file>" -Mode Install`).
  - `content_patch(config, reported_name) -> dict` (description + rules only: used to extend without upload).
  - `assignments(group: dict) -> list[dict]` (one Required, notifications `hideAll`).
  - `nickname(config, app_id) -> str`; `group_name(config) -> str`.
  - `status_rows(statuses: list[dict], devices: list[dict]) -> dict` → `{"rows": [...], "counts": {...}, "waiting_for": [names]}`; states `installed→updated`, `notApplicable→not_applicable`, `failed→failed`, `pendingInstall|notInstalled→pending`, missing from Intune → `waiting`.
  - `done(statuses, devices) -> bool` (every rule device `installed` or `notApplicable`), `expired(rule, now: float) -> bool` (later of `created_at`/`extended_at` + 30 days), `pending_count(statuses, devices) -> int`.
  - `main(argv)` → `python -m iafd.updaterule <settings.json> <mode> <out.ps1>` for Pester.

- [ ] **Step 1:** Tests: `test_clean_config_refuses_bad_id` (`"a b"`, `"msstore:9N"`, `"..x"`), `test_render_embeds_config_and_common` (no `@@` left, `Compare-WingetVersion` present, decoding `$ConfigBase64` gives the config), `test_app_body_fields` (name `Update - Git.Git (user)`, `runAsAccount == "user"`, return codes `[0,3010,1641,1618]`, uninstall `cmd.exe /c exit 0`), `test_description_starts_with_marker_and_cleans_name` (name with `\u202e` and newline), `test_assignments_required_hidden`, `test_done_needs_every_rule_device`, `test_expired_counts_from_extension`, `test_status_rows_waiting_for_unlisted`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** Green (+ Task 5 Pester green with real rendering). **Step 5:** Commit `feat: settings and Intune payloads of a winget update rule`.

### Task 7: `updatepush.py` — push one package, extend, finish

**Files:**
- Create: `src/iafd/updatepush.py`, `tests/test_updatepush.py`
- Modify: `tests/fake_intune.py` — `deviceStatuses` for apps whose name starts with `Update - ` (Required intent): every device of its assigned group listed `pendingInstall` unless `self.update_results[app_id][device_id]` says otherwise (`installed`, `failed`, `notApplicable`); `errorCode` for `failed`.

**Interfaces:**
- Consumes: Tasks 1, 2, 6.
- Produces:
  - `@dataclass(frozen=True) class PushItem(package_id: str, scope: str, target: str, name: str, devices: tuple[dict, ...])` (devices: managed devices with `id`, `deviceName`, `azureADDeviceId`).
  - `push_package(graph, store: UpdateStore, item: PushItem, user: str, work_dir: Path, ids: devicegroups.ObjectIds, step, progress) -> dict` → `{"rule_id", "extended": bool, "added": int, "missing": [names]}`. Under `lock_for(package_id, scope)` (module dict of `threading.Lock`, keyed `scope|id.casefold()`). Active rule → extend: add devices (batch 20), `store.replace` with `devices` merged and `extended_at`; when `compare_versions(item.target, rule.target) > 0` PATCH `content_patch` and store the new target. Otherwise create: package (`intunewin.build_package` of the rendered Install script), `create_app`, upload, commit, `store.save(rule)`, group (`ensure_group` with nickname/name), `add_devices`, `assign`. Any failure after the app exists → delete app and group, `store.delete`, re-raise.
  - Rule shape: `{"id": app_id, "app_id", "package_id", "scope", "name", "target", "config", "devices": [{"id","name"}], "device_group": {...}, "created_at", "created_by", "extended_at"?}`.
  - `push_all(graph, store, items: list[PushItem], user, work_dir, on_result: Callable[[list[dict]], None], step, progress) -> list[dict]` → one result per item `{"id","scope","state": "done"|"failed"|"not_attempted", "rule_id"?, "error"?: {"code","detail"}, "missing"?: [...]}`; a failure goes on; an `AuthError` marks the rest `not_attempted`; `on_result` called after each package (feeds `job.result`).
  - `finish_update(graph, store, rule, ended_by: str, reason: str, pending: int = 0) -> dict | None` — `reason` in `("manual","done","expired","app_gone")`; unassign + delete app (404 = gone; other failure → put Required assignment back, re-raise), `devicegroups.delete_group`, history entry `{id, package_id, scope, name, target, devices: n, created_at, created_by, ended_at, ended_by, reason, pending, group_left}` via `store.end`.

- [ ] **Step 1:** Tests: `test_push_creates_app_group_assignment` (fake has app `Update - Git.Git (machine)`, run as system, Required assignment to a group with the 2 devices, nickname starts `iafd-update-git-git-`), `test_second_push_extends_rule` (no new app, 3 members, `extended_at` set), `test_extend_with_higher_target_patches_detection` (fake records PATCH with new `rules`, no new contentVersion), `test_failure_after_create_cleans_up` (fake `assign` 500 → no app, no group, nothing stored), `test_one_failure_does_not_stop_others`, `test_auth_error_marks_rest_not_attempted`, `test_finish_manual_moves_to_history`, `test_finish_refused_puts_assignment_back` (delete 403).
- [ ] **Step 2:** FAIL. **Step 3:** Implement + fake. **Step 4:** Green. **Step 5:** Commit `feat: push a winget update to picked devices, one package at a time`.

### Task 8: Routes — push, rules, rule page, finish

**Files:**
- Create: `src/iafd/updaterulesweb.py`, `tests/test_updaterules_web.py`
- Modify: `src/iafd/updatesweb.py` (`GET /api/updates` adds `can_push` and, per package, `rule`: active rule id or null), `src/iafd/web.py` (hook lines: `UpdateStore`, `UpdateSweeper`, `register(...)`, `UpdateError` handler), `src/iafd/jobs.py` (`describe_error` knows `UpdateError`)

**Interfaces:**
- Consumes: Tasks 1, 6, 7, `sessioncache.cached`, `updatesweb.entry_of` (expose it: `register` returns it, or move to a module function `entry_of(session, make_graph, refresh)`).
- Produces routes (all `allowed(session, "updates")`):
  - `POST /api/updates/push` body `{packages: [{id, scope, device_ids: [...]}]}`; also `allowed(session, "device_groups")`. Validation **before the job starts**: list 1–20 items, no (id casefold, scope) twice (`error.updates_duplicate`), `package_id()`, scope in `SCOPES`, `device_ids` 1–2000 GUIDs; aggregate reloaded when the cached entry is older than `PUSH_CACHE_SECONDS = 600`; every id must be a device of that package (`error.updates_unknown_device`). In the job: `graph.managed_devices()` once → map id → device (one missing → that package fails with `error.updates_unknown_device`), one `ObjectIds`, `push_all`, `job.result = {"packages": results}` updated through `on_result`. Returns `job.public()`.
  - `GET /api/updates/rules` → `{rules: store.all(), ended: store.ended()}`.
  - `GET /api/updates/rules/{id}` (`identifier()` GUID) → `{rule, results: status_rows(...), waiting_for, portal_url}`; `portal_url` = `https://intune.microsoft.com/#view/Microsoft_Intune_Apps/SettingsMenu/~/0/appId/<app_id>`; 404 → `error.updates_rule_not_found`.
  - `POST /api/updates/rules/{id}/finish` → `finish_update(..., "manual")`; also `allowed(session, "device_groups")` when the rule has a group. `{ok: true}`.
- Session cache key `updates` dropped after a push or finish.

- [ ] **Step 1:** Tests (TestClient + fake, the pattern of `tests/test_updates_web.py`): `test_push_needs_device_groups` (403 locked), `test_push_refuses_unknown_device`, `test_push_refuses_21_packages`, `test_duplicate_package_in_one_push_refused`, `test_push_job_reports_each_package`, `test_list_shows_active_rule_on_package`, `test_rule_page_statuses_and_waiting_for`, `test_finish_moves_to_history`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** Green. **Step 5:** Commit `feat: routes to push winget updates and follow their rules`.

### Task 9: `UpdateSweeper` — automatic end and 30-day expiry

**Files:**
- Create: `src/iafd/updatesweep.py`, `tests/test_update_sweep.py`
- Modify: `src/iafd/web.py` (hook: call `update_sweeper.on_sign_in(session)` next to the removal one, inside its own `try/except` logging)

**Interfaces:**
- Consumes: `DailyCheck` (Task 3, feature `"updates"`, `subject = "update"`), `updaterule.done/expired/pending_count`, `updatepush.finish_update`.
- Produces: `class UpdateSweeper(DailyCheck)` with `__init__(self, store: UpdateStore, make_graph)`; `run(session) -> SweepResult`: for each rule: expired → `finish_update(reason="expired", pending=…)`; `device_statuses` 404 and `get_app` 404 → `finish_update(reason="app_gone")`; `done` → `finish_update(reason="done")`; a rule with a group and no `device_groups` permission → skipped, check not completed; 403 → stop, not completed; `AuthError` → `signed_out`; other errors → logged, next rule. `ended_by` = `session.login`.

- [ ] **Step 1:** Tests: `test_done_rule_ends`, `test_not_done_rule_kept`, `test_expired_rule_ends_with_pending_count` (clock 31 days after `created_at`, 1 of 2 devices pending → history `reason == "expired"`, `pending == 1`), `test_extension_delays_expiry`, `test_app_gone_cleans_rule`, `test_403_stops_check_not_completed`, `test_without_device_groups_not_completed`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement + hook. **Step 4:** Green. **Step 5:** Commit `feat: end update rules once done and expire them after 30 days`.

### Task 10: Interface — selection, push, progress, rules

**Files:**
- Modify: `src/iafd/static/updates.js` (selection, sticky bar, confirmation, progress, rules tables), `src/iafd/static/app.js` (hook lines: route `#/updates/rules/<guid>` → `showUpdateRule(id)`), the stylesheet in `src/iafd/static/` (sticky bar), `src/iafd/locales/en.json`, `fr.json`
- Create: `src/iafd/static/updaterules.js` (`showUpdateRule(id)`, `rulesTables(rules, ended)`)
- Modify: `tests/demo.py` (an active rule, an ended and an expired one in history; devices with each status)

**Interfaces:**
- Consumes: Task 8 routes; `api`, `busy`, `t` helpers already imported in `updates.js`.
- Behaviour: a checkbox per package row and a header select-all (filtered rows only); opening a package's devices shows a checkbox per device with select-all; a package checked with no device picked means **all devices concerned**, picking devices switches it to **picked devices** (label shown in the row). Sticky bar `t("updates.bar", {apps, devices})` + button *Update…*; inline confirmation listing each package with its device count and scope; then `POST /api/updates/push` with explicit `device_ids` (all ids of the package when none picked, fetched via `/api/updates/devices` when not loaded); poll the job as other pages do; one line per package: waiting / running / done (link to its rule) / failed (translated `error.*` + detail) / not attempted. Tables of active rules (name, Id, scope, target, devices, created) and history (reason translated: `updates.reason.manual|done|expired|app_gone`, pending count). Rule page: per-device statuses, *Waiting for*, *End now* (inline confirmation), portal link. Buttons hidden when `can_push` is false, with the locked-sub-part text used elsewhere (`locked.*`).
- Keyboard: checkboxes are real `<input type="checkbox">` with labels; the bar is `role="region"` with `aria-live="polite"` for counts.

- [ ] **Step 1:** Add every new key to `en.json` and `fr.json`; `uv run pytest tests/test_locales.py -q` → pass.
- [ ] **Step 2:** Implement; `uv run python -m tests.demo`, open `http://localhost:8080/#/updates` in the browser pane, pick two packages (one with picked devices), push, watch per-package progress, open a rule, end it. Check console for errors.
- [ ] **Step 3:** Commit `feat: pick winget updates and push them from the Updates page`.

### Task 11: Documentation and screenshots

**Files:**
- Modify: `README.md`, `README.fr.md` (Updates section: pushing, all vs picked devices, rule life, 30-day expiry, permissions: `device_groups` to push; Graph reference list: *Add members*, *Update group*, any new page), `SECURITY.md` (both languages: the update script runs community installers as SYSTEM; restricted PATH; user scope refused as SYSTEM; server-side device check), `CLAUDE.md` (Layout rows for the new modules; `updates.json` in *No tenant data*; under *What only a real tenant can settle* item 8, part 2: user-context Required Win32 app on a device group and where its detection/requirement run, `deviceStatuses` values for Required intent, a PATCH of the rules without new content, how 1618 is retried, batched `members@odata.bind`, winget install run time as SYSTEM), `docs/screenshots/make.js` (new shots: selection + bar, push progress, rule page), regenerated PNGs.
- Playwright is **not** installed in the repo: before `node docs/screenshots/make.js`, ask the maintainer (SendMessage to the parent session) whether to install it; if not approved, leave the screenshots and say so in the PR.

- [ ] **Step 1:** Docs. **Step 2:** Screenshots (if allowed). **Step 3:** Commit `docs: pushing winget updates`.

### Task 12: Whole-branch check and draft PR

- [ ] **Step 1:** `uv run ruff check . && uv run ruff format --check . && uv run pytest -q` → green; `Invoke-Pester tests/windows` → green.
- [ ] **Step 2:** Whole-branch review (fresh reviewer), fix CRITICAL/HIGH.
- [ ] **Step 3:** `git push -u origin feat/winget-updates-push`; `gh pr create --draft --base feat/winget-updates` (or `main` if #48 is merged by then) with: summary, *Tested* (pytest against the fake, Pester on Windows, demo clicked through), *Not verified on a real tenant* (every Graph call added: list them), *Calls made for this plan*. End with the attribution line. Wait for CI green.
