# IntuneAppFastDeploy — notes for Claude

A small Docker web tool that publishes and updates Win32 applications (MSI/EXE) in Microsoft Intune from a download link, shows the software found on the devices, and removes or replaces software through Intune. Public repository, MIT. The maintainer works alone on it and writes in French: answer in French, keep code, comments and commit messages in English.

**Status:** used on a production tenant. What has been run against a real tenant, and what is still to try, is listed in [What only a real tenant can settle](#what-only-a-real-tenant-can-settle) at the end of this file, and nowhere else: the READMEs describe what the tool does and carry no note about what is left to test. Behaviour exercised only by the in-memory fake (`tests/fake_intune.py`), or by the Pester tests on real Windows in CI, is not verified against Intune: say so plainly in the pull request whenever a change touches a Graph call; never present such a change as verified.

## Commands

```bash
uv sync                                          # install the locked dependencies (on the Python of .python-version, the image's)
uv run pytest                                    # all Python tests
uv run ruff check . && uv run ruff format .      # lint and format (CI checks both)
uv run python -m tests.demo                      # the interface on http://localhost:8080, fake Intune, no sign-in
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build   # run the image built from this checkout
```

Screenshots of the README (needs Node.js and Playwright; restart the demo before each language so it starts from the same data):

```bash
node docs/screenshots/make.js en
node docs/screenshots/make.js fr
```

The PowerShell tests (`tests/windows/`, Pester) only run on Windows; in CI they run in the `windows-scripts` job.

## Layout

| Path | Role |
|---|---|
| `src/iafd/download.py`, `msi.py`, `exe.py`, `analyze.py` | Fetch an installer, read its metadata without Windows |
| `src/iafd/intunewin.py` | Build `.intunewin` packages (zip, AES-256-CBC, HMAC) |
| `src/iafd/appmodel.py` | Pure functions building the Graph payloads for Win32 apps |
| `src/iafd/graph.py` | Every Microsoft Graph call (beta endpoint) |
| `src/iafd/publish.py` | Workflows: new app, supersedence, in-place update, promotion, deletion, removals |
| `src/iafd/inventory.py` | Grouping, search and paging of the device inventory |
| `src/iafd/removal.py`, `protected.py` | Removal settings, script rendering, protected software |
| `src/iafd/removalsweep.py`, `removalsync.py` | Daily end of finished one-off rules; rules read back from Intune by an instance that does not have them |
| `src/iafd/scripts/*.ps1` | Scripts run on the devices by Intune |
| `src/iafd/scriptoutput.py`, `healthscripts.py`, `scripttemplates.py`, `scriptsweb.py`, `csvexport.py`, `static/scripts.js`, `scripts/detections/*.ps1` | Scripts tab: detection / remediation scripts (deviceHealthScripts), their outputs in columns, ready-made models; CSV files (formula guard, separator, row limit), shared with the Windows versions export |
| `src/iafd/winget.py`, `updatesweb.py`, `sessioncache.py`, `static/updates.js` | Updates tab: winget Id and version checks, recognising the collectors and aggregating what devices report, the `/api/updates` routes, the per-session cache, the page |
| `src/iafd/scripts/winget/`, `scripts/detections/Get-WingetUpdates.ps1` | Shared winget functions (`Winget-Common.ps1`, pasted into the collector when its template is rendered) and the detection script that reports pending updates |
| `src/iafd/updaterule.py`, `updatepush.py`, `updatesweep.py`, `updaterulesweb.py`, `static/updaterules.js` | Pushing winget updates: settings and Intune payloads of an update rule, the push job (create or extend a rule per package), the daily end and 30-day expiry, the `/api/updates/push` and `/api/updates/rules` routes, the rule tables and the rule page |
| `src/iafd/scripts/Update-WingetPackage.ps1` | Win32 app script of an update rule (Install / Detect / Requirement), with `Winget-Common.ps1` pasted in |
| `src/iafd/devicegroups.py`, `dailycheck.py` | Entra device groups of removal and update rules (create, add members one by one or in batches of 20, delete); the once-a-day check at sign-in shared by both sweeps |
| `tests/windows/WingetFake.ps1`, `tests/windows/fixtures/winget/`, `tests/fixtures/winget_versions.json` | Fake `winget.exe` with recorded outputs for the Pester tests; the version-comparison cases shared by the Python and PowerShell tests |
| `src/iafd/windowsbuild.py`, `windowsbuildflow.py`, `windowsbuildweb.py`, `windowsbuildcheck.py`, `static/windowsbuild.js`, `static/windowsbuildparts.js` | Windows sub-tab: the thresholds from the catalog, the policy workflows (create, assign, apply), the routes, the daily automatic raise at sign-in, the page |
| `src/iafd/windowsversions.py`, `windowsversionsweb.py`, `static/windowsversions.js`, `static/windowsversionsparts.js` | Windows versions sub-tab: the catalog and the devices read for every Windows version, patch level, state and flags (hotpatch, servers apart), the Windows Update status reports, the routes and the CSV export with its formula guard, the page |
| `src/iafd/auth.py`, `web.py`, `jobs.py`, `store.py`, `config.py` | Sign-in, HTTP API, background jobs, local JSON stores, settings |
| `src/iafd/sources/` (`fetch.py`, `wingetindex.py`, `wingetmanifest.py`, `github.py`, `fixedurl.py`), `src/iafd/signature.py`, `tests/fake_sources.py` | Where the latest version of an application comes from (used by the automations): small capped reads over the download guard, the winget catalog (`source2.msix`, SQLite, read only), winget-pkgs manifests (YAML, safe loader without aliases), GitHub releases, a fixed vendor link; the Authenticode signer of an installer (read, not verified), to pin it |
| `src/iafd/automations.py`, `automationstore.py`, `scheduler.py`, `actor.py`, `automationsweb.py`, `static/automations.js` | Automations tab: the registry of automations (today the three daily checks, attached to the store through `DailyCheck.attach`), `config/automations.json` (switches, daily time, last completed check, run history), the daily timer (one per `config` folder, lock file; it acts on nothing in Intune yet), who acted (`Actor`), the `/api/automations` routes, the page |
| `src/iafd/intunerole.py` | Proof, by a small Graph read with the person's token, that they hold an Intune role before a route works without Graph (analysis, upload, local settings) |
| `src/iafd/static/`, `src/iafd/locales/` | Single-page interface (vanilla JS, no build step) and its texts |
| `tests/test_updaterule.py`, `test_updatepush.py`, `test_update_sweep.py`, `test_updaterules_web.py`, `test_update_store.py`, `test_devicegroups.py`, `test_dailycheck.py`, `tests/windows/Update-WingetPackage.Tests.ps1` | Tests of the update rules, the push, the sweep, their routes and store, the group helpers, the daily check, and the update script (Pester) |
| `tests/test_windowsbuild*.py`, `tests/windowsbuild_data.py` | Tests of the Windows build thresholds, policy workflows, store, routes and daily check, and their shared data |
| `tests/test_windowsversions*.py` | Tests of the Windows versions classification, routes and CSV export |
| `tests/demo.py`, `tests/fake_intune.py` | Demo server and the fake tenant used by tests and screenshots |

## Rules this project keeps

- **Texts**: every string shown to a person lives in `src/iafd/locales/en.json` and `fr.json`, same keys in both. `tests/test_locales.py` fails when a key is missing. Errors raised by the server carry a translation key (`error.…`), not a sentence.
- **Documentation**: `README.md` (English) and `README.fr.md` (French) are kept in step, as detailed as possible. `SECURITY.md` is bilingual in one file. Update the screenshots when a screen changes.
- **No tenant data in the repository.** Settings go in the `environment:` block of `docker-compose.yml`; local state goes in `./config` (a bind-mounted folder, not a Docker volume): `rollout.json`, `removals.json`, `updates.json` (winget update rules and their history), `windowsbuild.json` (settings and history of the Windows build policy), `automations.json` (switches, daily time, last completed check and run history of the automations), `preferences.json` (theme per Entra account), `protected.txt`. Nothing is written in the Notes field of Intune applications. A removal rule must stay readable from Intune alone (`removalsync`): its settings live in the detection script, its duration in the first words of the description (`removal.DURATIONS`), its device group is found by its mail nickname, name, description and kind of group (`removal.is_device_group`, checked again before the group is deleted). An update rule follows the same conventions so it can be read back later (not done yet): its settings in the detection script (`updaterule.detection_rule`), its marker first in the description (`updaterule.MARKER`), its device group found by its mail nickname (`iafd-update-<slug>-<app id[:8]>`, `updaterule.NICKNAME`). Do not change those without changing how they are read back. The Windows build policy is found again from Intune by the marker `[iafd:windows-build]` in its description (`windowsbuild.MARKER`); do not change it without changing how it is read back.
- **The Entra app registration decides what is optional.** Sign-in asks for `.default`, never for a permission by name, so a permission that was not granted cannot break sign-in. Each optional section names its delegated permissions in `config.FEATURE_PERMISSIONS`; the permissions a token carries are read from the answer of Entra, and a section that lacks one is shown as **Locked** with what to grant. There is no `ENABLE_*` setting any more. A new optional section adds its permissions there and its checks with `allowed(session, feature)`.
- **Delegated access only**: the tool acts as the signed-in administrator, stores no secret, keeps tokens in memory.
- **Scripts for the devices** target Windows PowerShell 5.1 (no `??`, `?.`, ternary, `&&`). Settings are embedded as base64-encoded JSON: nothing typed by a person is ever assembled into code. Every branch has a Pester test.
- **Removals are guarded on the server**, not only in the interface: protected list, exact names only, typed confirmation. The script never tries a silent switch at random: it uses the product code (MSI), the command the program declares, a switch already in its uninstall string, or the switches documented by an installer it recognised from evidence left on the device (NSIS marker, Inno Setup value, WiX Burn cache, Squirrel).
- **Identifiers placed in a Graph URL or filter are validated** (`inventory.safe_id`, GUID checks).
- **Dependencies**: version ranges in `pyproject.toml`, exact versions in `uv.lock`. Renovate opens pull requests and never merges; the maintainer merges them.
- **Graph calls** are checked against the Microsoft Graph beta reference before being written; the pages used are listed in the README (Development → Microsoft Graph reference).

## Git and GitHub

- `main` is protected (`.github/rulesets/protect-main.json`, applied by hand to the repository): changes go through a pull request, up to date with `main`, with the `test`, `image`, `windows-scripts` and `https` checks green and no high-severity CodeQL alert. The image is published from `main` only.
- Open pull requests as drafts. Do not merge without the maintainer asking for it.
- A pull request says what was tested and, separately, what was not verified.

## What only a real tenant can settle

Done on a real tenant:

- Sign-in with a real Microsoft account (first trial, end of November 2026, trial tenant).
- Publishing one new MSI application without assignment; it shows in the Intune portal. That publication sends the value `1607` for `minimumSupportedWindowsRelease` and creates the content version with an empty body, so Intune accepted both.
- Changing **Install as** with *Modify the existing application* (a PATCH of `installExperience.runAsAccount`).
- Changing the advanced settings of an existing application from its page (**Edit** under **Advanced settings**).
- Removals.
- The Scripts tab.
- Deleting applications (end of November 2026): Intune deletes an app that has assignments; it refuses to delete an app linked by supersedence or dependency, on either side, and deletes it once those links are removed. The tool removes them first (deletion from the page, cleanup of the oldest version); `tests/fake_intune.py` refuses the same way.
- Scope tags and exclusions (December 2026, Graph Explorer and the tool, trial tenant):
  - **Sending assignments replaces all of them.** `POST mobileApps/{id}/assign` drops the
    exclusions added in the portal. That is why `retarget_removal` and the update rules
    read the current assignments and send the exclusions back with `appmodel.keeping_exclusions`.
  - **A 404 is not proof that an app is deleted.** An app outside the scope tags of the
    administrator's role answers 404 `ResourceNotFound`, both on `GET mobileApp` and on its
    `deviceStatuses`, with "Resource does not contain a tag allowed by the current role". A
    deleted app answers "App with id '…' not found". Only that second wording counts as gone
    (`graph.app_not_found`, `Graph.app_gone`).
  - **The inventory is not filtered.** A Read Only Operator, with a scope tag and an empty
    scope group, still read every `detectedApps` and `managedDevices` entry.
- Updating by supersedence (December 2026): Intune puts `supersededAppCount` (the apps it replaces) on the newer app and `supersedingAppCount` (the apps that replace it) on the older one. The **Superseded** badge of the application list reads `supersedingAppCount`; `tests/fake_intune.py` computes both counts from the relationships the same way.

Suggested order for the next trials, each on something unimportant:

1. Assigning an application: pilot groups, then **Go to production**.
2. Updating an application, with each of the two methods (new application that supersedes the current one, then in place), and a new application from an EXE installer.
   Then deleting one from its page (**Delete**), with the tool itself: an old version superseded by a newer one, the newest one, an app that depends on another; and whether the devices keep the software.
   A new version published with **New application** (or **Replace with a newer version** from the inventory) while an older one is in Intune: whether `GET mobileApps?$filter=isof('microsoft.graph.win32LobApp')` returns `msiInformation.upgradeCode` and `applicableArchitectures` for each application, whether `relationships` of a superseded application lists the newer one with `targetType: parent`, and that the review screen opens as an update of the right application.
3. The device inventory alone: are the names what the registry of the devices shows?
4. Removals, what is still open. For one-off rules ending themselves: whether `deviceStatuses` lists a targeted device before its first check-in (such a device is not waited for), whether it returns `deviceId`, whether it can answer 404 while the application exists (unknown; the tool double-checks with a read of the application), whether `mobileAppInstallStatus.deviceId` is the Intune managed-device id used by the inventory (if not, the inventory check never matches), and an automatic end at the next day's sign-in (the audit log should name the administrator who signed in).
   Rules read back by a new instance (empty `config` folder): whether `GET mobileApp` returns `rules[].scriptContent` and `createdDateTime`, whether `GET /groups/{id}/members?$select=id,deviceId,displayName` returns the devices with their `@odata.type` and `deviceId`, whether `GET /groups/{id}?$select=…,mailNickname,description,securityEnabled,mailEnabled,groupTypes` answers with the delegated group permissions, and gives the groups the tool creates their description as written and an empty `groupTypes` (otherwise a rule read back has no device group, and ending a rule leaves its group in Entra ID), and whether `managedDevices?$select=…,azureADDeviceId` returns that id.
5. The device groups (devices picked one by one), which need more permissions.
   Exclusions sent back (`appmodel.keeping_exclusions`):
   - whether Intune accepts an exclusion read back from `assignments` (its `intent` as read, `settings: null`), sent beside `uninstall` or `required` includes and beside an **All devices** include;
   - whether a deleted app answers "App with id … not found" on every request. The tool counts only that wording as gone; any other wording keeps the rule, and ending it by hand fails until the wording is known.
6. Multi Admin Approval (Intune, **Tenant administration**) turned on: whether a publication made from the tool waits for the second administrator, and what Graph answers meanwhile.
7. National clouds (`AUTHORITY_HOST`, `GRAPH_URL`): never tried.
8. The Updates section (collection of pending winget updates; nothing here has met a real tenant): winget as SYSTEM under the Intune agent (its dependency VCLibs, before the first sign-in, Windows 10 and 11) and its run time; whether winget runs as SYSTEM when started in its own folder with the controlled `PATH` (VCLibs `Microsoft.VCLibs.140.00.UWPDesktop_*` folder, winget's folder, `System32`, `Windows`), and what it answers when no VCLibs folder is found; whether the `deviceHealthScripts` list returns `detectionScriptContent` (the tool reads each script on its own when the content is missing, null or empty); whether winget's table is cut when its output is redirected; the real length and encoding of the output Intune keeps; `deviceRunStates` of a user-context script on a device with several users and with nobody signed in; whether creating a detection script fails without the Remediations licence; the real French output of winget.
   Pushing updates (part 2): a user-context Required Win32 app assigned to a device group — for which user it installs, and in which context its detection and requirement scripts run (the requirement rule carries `runAsAccount`, the detection rule has none); the `deviceStatuses` values Intune gives for Required intent (`installed`, `notApplicable`, `failed`, `pendingInstall`, `notInstalled`, others) and whether a device listed before its first check-in appears; whether a PATCH of `rules` and `description` without a new content version is taken into account by the devices (extending a rule to a higher target); how Intune retries return code 1618; batched adds with `members@odata.bind` (up to 20 in one PATCH of the group) in beta, and what it answers when one is already a member; the run time of `winget upgrade` as SYSTEM under the Intune agent; whether Intune time-limits Win32 requirement and detection scripts (each winget query here may take up to 120 s, and Requirement and Detect each start winget twice: `--version`, then `list`); whether `winget list` cuts long Ids in redirected output (the script accepts an Id cut with `…`).
9. The Windows sub-tab (nothing here has met a real tenant): what `GET /deviceManagement/windowsUpdateCatalogItems` really returns for Windows 11 (versions, `productRevisions`, `classification` / `qualityUpdateCadence` of each month's release, how far back it goes); the highest revision `highestVersion` accepts (`windowsbuild.HIGH_REVISION` = 65535) and how Intune compares versions; whether creating a `windows10CompliancePolicy` with only build ranges and the inline `scheduledActionsForRule` (ruleName `PasswordRequired`, block action, `gracePeriodHours`) is accepted; the answer of `POST …/assign`; how fast devices re-evaluate after a PATCH of the ranges; the `osVersion` format of the inventory (with or without the revision); Windows Server 2025 shares build 26100, and this sub-tab still counts a server that reports `Windows` with its build, as Windows 11 24H2 (`managed_devices()` now selects `skuFamily`, which the Windows versions sub-tab reads to set servers apart; leaving them out here is a later change); a stored policy id answering 404 for an administrator whose scope tags do not cover the policy, or during replication, is shown as deleted and a second marked policy could be created; the automatic raise at the next day's sign-in (the history should name the administrator who signed in); whether a PATCH carrying only `@odata.type` and `validOperatingSystemBuildRanges` (what `graph.patch_compliance_policy` sends, each range with its own `@odata.type` written `#microsoft.graph.operatingSystemVersionRange`, the reference example writing it without the `#` and sending the whole object) is accepted and replaces the whole collection of ranges; hotpatch-enrolled devices (Windows 11 Enterprise 24H2): in hotpatch months they may run a revision other than the month's cumulative update, so whether the catalog lists those releases and whether such devices fall below the proposal; `roleScopeTagIds: ["0"]` sent on create, for an administrator limited by scope tags: the creation may be refused, or the policy may not be readable back, leading to the "deleted" state and a second policy; devices not on Windows 11 in a targeted group are non-compliant (the page now counts them).
10. The Windows versions sub-tab (nothing here has met a real tenant): whether `GET /deviceManagement/windowsUpdateCatalogItems` returns the feature-update items with `version` and `endOfSupportDate`, and Windows 10 product revisions; whether `cveSeverityInformation` (`maxSeverityLevel`, `exploitedCves`) is filled on the quality items; how far back the catalog goes (a build older than its oldest release is "cannot tell"); whether the catalog lists the hotpatch revisions, and the revision a hotpatched device reports in `osVersion` (if the catalog lists them, hotpatched PCs are read from their build alone); whether the titles of hotpatch and cumulative updates always start with YYYY-MM on the devices (the Windows Update status script reads `LastUpdateMonth` from it, and a revision the catalog does not list is settled only by that month); what `skuFamily` holds for Windows 11 Pro, Enterprise and Windows Server (a value containing "server" puts a device in the Windows Server group); whether `managedDevices` returns `userDisplayName`, `emailAddress` and `skuFamily` with delegated `DeviceManagementManagedDevices.Read.All`; the portal URL of a device; where Windows keeps `AllowRebootlessUpdates` (the Windows Update status script reads `HKLM\SOFTWARE\Microsoft\PolicyManager\current\device\Update`, which Microsoft does not document: `HotpatchEnrolled` stays `null` when it is not there, and a device on hotpatch could then be left as "cannot tell"); the French portal names of the hotpatch note, taken from a machine-translated Learn page and not from a French portal (`Administration du locataire`, `Gestion du locataire`, `Paramètres du locataire`, `Mises à jour Windows`, `Mises à jour qualité`, `Rapport de mises à jour qualité Hotpatch`, the settings named "patch à chaud", `Stratégies de mise à jour configurées` on the device); and the value Intune gives `lastSyncDateTime` for a device that never synced (the tool counts a missing or unreadable date, one before the year 2000 such as `0001-01-01T00:00:00Z`, or one older than 7 days, as "not syncing").

Known open point: the portal URL built for a removal rule.
