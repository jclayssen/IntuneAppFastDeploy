# Pending winget updates: see them, push them

Date: 2026-11-30. Status: design approved by the maintainer (plan mode, same day).

## Intent

The tool publishes, inventories and removes software, but cannot tell which devices have a **winget update waiting**, nor push one. The maintainer wants a section that lists, per application, the winget updates the devices report, and lets an administrator update one or several applications either **on every device where that update was detected** or **on devices picked** among them. When several applications are picked, each one is handled **on its own**: one Intune object and one operation per application, one after the other, never one combined command.

## Decisions taken with the maintainer

| Question | Choice |
|---|---|
| Where the list of pending updates comes from | An Intune **detection script** (Remediations; the tenant has Windows Enterprise E3/E5) that runs `winget upgrade` once a day on each device and prints a compact list. The tool reads it through `deviceRunStates`. |
| How an update is pushed | A **Win32 app + device group**, like removals: one app per (winget Id, scope), assigned **Required** to an Entra device group holding the chosen devices. No on-demand remediation (dropped in #30: extra permission `DeviceManagementManagedDevices.PrivilegedOperations.All`). |
| Installs in a user profile | **Covered**: a second collector runs in the user's context, and a user-scope update is a Win32 app running as the user. |
| A rule whose devices never all finish | **Expires after 30 days**: the app and the group are deleted, the history says *expired, N devices pending*. |

## Goals

- Collect, every day, the pending winget updates of every device, machine scope (as SYSTEM) and user scope (as the signed-in user).
- Show them aggregated per (winget Id, scope): name, highest available version, devices concerned with their installed version, and how healthy the collection is (devices reporting, errors, winget missing or too old, truncated outputs, stale results, collector missing or misconfigured).
- Set up the two collector scripts from the section (needs `scripts_write`).
- Push the update of the picked applications, each on all its devices or on picked devices; per-application progress and result.
- Follow each update rule (per-device status), end it by hand, end it automatically once done, expire it after 30 days; keep a history.

## Non-goals

- Updates from the `msstore` source, a version other than the latest, pinned packages, packages winget flags as needing explicit targeting (they update themselves).
- Any application permission or secret; nothing runs while nobody signs in (same model as the removal sweep).
- Reading rules back from Intune when `config/` is lost (a later step; the conventions below keep it possible).

## Anti-goals

- winget found through `PATH` or a user-writable folder when running as SYSTEM (privilege escalation).
- Trusting the scope, the device or the user claimed by a script's output: the user collector's output is controlled by the user.
- A winget Id placed in a Graph URL, a filter, a command line built by string concatenation, or the display name without validation.
- Pushing to a device that did not report the update.
- One failed application stopping the others, or one combined command for several applications.

## Constraints

- Delegated access only; Graph beta; every Graph call checked against the beta reference first; nothing verified on a real tenant (tests run against `tests/fake_intune.py`, scripts on Windows in CI).
- Device scripts: Windows PowerShell 5.1, settings as base64 JSON through a `'@@CONFIG@@'` marker, one Pester test per branch.
- Intune keeps about 2048 characters of a script's output.
- Every shown string in `locales/en.json` and `fr.json`; server errors carry `error.…` keys.
- `web.py` and `app.js` are already over 800 lines: new code goes in new modules, existing files get only hook lines.

## Approaches considered

- **Collection.** (picked) Detection script running winget on the device: winget's own matching decides. Rejected: matching the Intune inventory (`detectedApps`) against the winget catalogue on the server — no licence needed, but name matching gives false positives and misses.
- **Push.** (picked) Win32 app + device group: no extra permission or licence, per-device status, retries by Intune, applied at the next agent check (up to about an hour). Rejected: on-demand remediation — minutes instead of an hour, but a privileged permission, a preview API with reported silent failures, and the mechanism #30 removed.
- **Rule end.** (picked) Automatic end + 30-day expiry. Rejected: 14 days (too short for rarely used devices), no expiry (apps pile up in the portal).

## Design

### Collector — `scripts/detections/Get-WingetUpdates.ps1`

- Settings: `{"collector":"winget_updates","v":1,"scope":"machine"|"user"}`.
- Finding winget: as SYSTEM, only `%ProgramFiles%\WindowsApps\Microsoft.DesktopAppInstaller_*_<arch>__8wekyb3d8bbwe\winget.exe` (highest version, matching architecture, reparse points refused). As the user, `%LOCALAPPDATA%\Microsoft\WindowsApps\winget.exe`. Never `PATH`. Minimum winget version checked with `--version`.
- Command: `upgrade --source winget --scope <scope> --accept-source-agreements --disable-interactivity`, 300-second timeout, process tree killed past it.
- Parsing, whatever the display language: the header only locates the table (the line above the first line of dashes). Each row is read **as tokens from the right**: Source (`winget`, when every row carries it), Available, Version (row skipped when it starts with `<` or `>`), Id (no spaces, by schema), the rest is the Name. The table ends at the first line that does not parse, which leaves out the second table (explicit targeting) and the footnotes.
- An Id cut with `…`: only then, `winget export --source winget --include-versions` into a random folder; a unique case-insensitive prefix match recovers it, otherwise the row is skipped and counted.
- Output: one line of **ASCII-only** JSON (characters above 0x7E as `\uXXXX`), at most 2000 characters measured after escaping; over budget, names are dropped first, then entries from the end (sorted by Id). Always `exit 0`.
  - Success: `{"v":1,"w":"<winget version>","u":[["<id>","<installed>","<available>","<name>"],...],"n":<rows found>,"x":<rows skipped>,"t":<entries dropped>}`, plus `"us":"<user>"` in user mode. An entry without name has 3 elements.
  - Error: `{"v":1,"e":"no_winget"|"winget_too_old"|"winget_failed"|"timeout"|"parse_failed","d":"<0x… code or empty>"}`.
- The server recognises its collectors by **content** — the embedded settings say `collector == winget_updates` — not by name. The scope comes from the script's `runAsAccount` (system ↔ machine, user ↔ user), never from the output; a mismatch is reported as misconfigured. Several collectors for one scope are merged, newest state per device winning.

### Server side — collection

- `winget.package_id(value)`: printable ASCII, at most 128 characters, the winget manifest `PackageIdentifier` pattern (accepts `Notepad++.Notepad++`, refuses spaces, `..`, msstore ids). An Id travels in JSON bodies or an encoded query parameter of the tool's API, never in a path segment.
- `winget.compare_versions`: winget's ordering (parts split on `.`, trailing zero parts ignored, numeric prefix compared as an integer, a part with a suffix ranks below the same part without one). One shared fixture drives the Python and the PowerShell implementations.
- Aggregate per (scope, Id casefolded): name (most common), available (highest), installed versions with counts, devices `[{device_id, device, users, installed, available, reported_at, stale}]` (stale: older than 3 days), and the rule of that package when one is active.
- Health: per scope, the collector(s) found, whether assigned, last run, outdated (`v` below current); device counts (reporting, with updates, pending, stale); error counts by code; truncated outputs; skipped rows; misconfigured scripts.

### Server side — pushing

- `Update-WingetPackage.ps1`, modes Install / Detect / Requirement / Library, settings `{package_id, scope, target, slug, timeout_seconds}`. Relaunches in 64-bit like `Remove-Software.ps1`; logs like it.
  - Install: `upgrade --id <id> --exact --scope <scope> --source winget --silent --accept-package-agreements --accept-source-agreements --disable-interactivity`, arguments through `ProcessStartInfo` without `cmd`. Exit codes: up to date / not applicable → 0; reboot required → 3010; reboot started → 1641; application in use / install in progress → 1618 (Intune retries); anything else → 1, hex code logged. Each value checked against winget's `returnCodes.md`.
  - Detect: installed version (`list --id <id> --exact --scope <scope>`) at least the target → prints `Up to date: <version>`.
  - Requirement: `present` / `absent`, so a device without the package is not applicable.
- The Win32 app: `Update - <Id> (<scope>)`, publisher `IntuneAppFastDeploy`, run as system or user by scope, uninstall `cmd.exe /c exit 0`, return codes 0 / 3010 / 1641 / 1618, assignment Required to the rule's device group with notifications hidden. The name the devices report only goes in the description, cleaned. Same conventions as removals (settings in the detection script, duration marker in the description, mail nickname `iafd-update-<slug>-<app id[:8]>`) so rules can be read back later.
- The client always sends explicit `device_ids`, even for "all devices"; the server reloads the aggregate when its cache is old and refuses any id that is not a GUID among the devices that reported this update. Limits: 20 packages per push, 2000 devices per package.
- One job per push; packages processed one after the other: under a per-package lock, an active rule for the same (Id, scope) is extended (devices added; detection rule and description patched when the new target is higher, no new upload), otherwise a rule is created (package, app, upload, commit, rule saved, group, assignment). Per-package result in `job.result`; a failure goes on with the next package (an expired session marks the rest *not attempted*). A failure after the app was created deletes the app and the group. Entra object ids are resolved once per job; members are added in batches of 20.
- `UpdateSweeper`, at sign-in, at most once a day, sibling of the removal sweep: a rule ends when every listed device is `installed` or `notApplicable`; expires after 30 days with its pending count; a 404 on the app cleans it up; a 403 stops the check without counting it. History in `config/updates.json`, 200 entries at most.

### Permissions

- New section `updates` with no permission of its own; it needs `scripts` and `device_inventory` (`FEATURE_NEEDS` takes several parents, resolved transitively).
- Pushing also needs `device_groups`; setting up the collectors needs `scripts_write`; checked on the server with `allowed()`.

### API

| Route | Needs | Answer |
|---|---|---|
| `GET /api/updates?refresh=` | `updates` | `{fetched_at, health, packages[], can_push, can_setup}` |
| `GET /api/updates/devices?scope=&id=` | `updates` | `{devices[]}` |
| `POST /api/updates/collectors` `{targets, time}` | `scripts_write` | `{created[], existing[]}` |
| `POST /api/updates/push` `{packages:[{id, scope, device_ids[]}]}` | `updates` + `device_groups` | a job |
| `GET /api/updates/rules` | `updates` | `{rules, ended}` |
| `GET /api/updates/rules/{id}` | `updates` | `{rule, results, waiting_for[], portal_url}` |
| `POST /api/updates/rules/{id}/finish` | `updates` (+ `device_groups`) | `{ok}` |

### Interface

Route `#/updates` (tab after Removals), `#/updates/rules/<guid>`. Collection panel (per scope: devices reporting, errors, last run, *Set up collection*), filter, table of packages (Application, winget Id, Scope, Available, Devices, Rule) with a row that opens its devices; checkboxes on packages and devices with a select-all header; a sticky bar *N applications · M devices — Update…*; inline confirmation, then per-application progress; tables of active rules and history; a rule page with per-device statuses, the devices still awaited, *End now*, a link to the portal. Locked section and locked sub-parts follow the existing pattern.

## Delivery

- **Part 1 — collection and read-only view**: version comparator, parsing and aggregation, the collector and its template, the `updates` section with its health panel and collector set-up, demo data, documentation. Independent of the pending removal read-back work (PR #44).
- **Part 2 — pushing**, after PR #44 is merged: shared rule store, daily-check base and device-group helpers taken out of the removal code (no behaviour change), `Update-WingetPackage.ps1`, the push job, rule pages, the sweep with expiry, selection in the interface.
  Carried over from the part-1 reviews:
  - `Invoke-Winget` picks the restricted `PATH` from the scope setting, not from who runs it. `Update-WingetPackage.ps1` runs community installers as SYSTEM: decide the `PATH` from `[Security.Principal.WindowsIdentity]::GetCurrent().IsSystem` and refuse the user scope when running as SYSTEM.
  - If `taskkill` fails, nothing falls back to `Process.Kill()`; and when the output wait gives up, all output is dropped. Both matter for install runs.
  - A `GraphError` on one per-script read fails the whole Updates list; skip that script instead.

## Only a real tenant can settle

winget as SYSTEM under the Intune agent (VCLibs dependency, before the first sign-in, Windows 10 and 11) and its run time; whether the table is cut when the output is redirected; the real length and encoding of the output Intune keeps; `deviceRunStates` of a user-context script on a device with several users, and with nobody signed in; a user-context Required Win32 app on a device group (for whom, in which context its detection and requirement scripts run); `deviceStatuses` values for Required intent; a PATCH of the detection rule without new content; how 1618 is retried; detection script time-outs when winget refreshes its source; batched member adds in beta; whether creating a detection script fails without the licence.
