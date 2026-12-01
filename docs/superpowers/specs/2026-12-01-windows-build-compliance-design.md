# Following Windows updates on the fleet: build compliance and update status

Date: 2026-12-01. Status: design approved by the maintainer (in conversation, same day).

## Intent

With WSUS, the maintainer saw at a glance which devices were behind on Windows updates. With Intune there is no such console. The maintainer asked how to follow the patch level of the fleet and approved a three-part answer:

1. **Intune's Windows Update reports**, switched on once in the tenant (Windows data, diagnostic data).
2. **A compliance rule on the Windows 11 build**, raised every month after Patch Tuesday, so devices left behind show as non-compliant. The tool manages this rule, with a setting that chooses **manual** (the page proposes the new threshold, the administrator applies it) or **automatic** (the tool applies it once a day).
3. **A detection script** giving the detailed per-device view (build, last update, pending restart, Windows Update errors), as one more ready-made model of the Scripts tab.

The fleet runs **Windows 11 only**.

## Goals

- A README procedure for part 1: what to switch on in the Intune portal, and where the reports are.
- In the tool, a **Windows** sub-tab of the **Updates** section (next to the winget list) that:
  - creates one dedicated compliance policy, *IntuneAppFastDeploy - Windows 11 minimum build*, holding only valid build ranges, assigned to the groups the administrator picks;
  - for each Windows 11 version the administrator allows, computes the **proposed minimum build**: the build of the latest **monthly security** update released at least **N days** ago (N is a setting, default 14);
  - shows, per version, the current threshold of the policy, the proposed one, the release it comes from, and the number of devices of the fleet below the proposed threshold (with their list);
  - **manual mode**: a button applies the proposed thresholds (one PATCH of the policy), after an inline confirmation;
  - **automatic mode**: once a day, at the first sign-in of an administrator who has the permission, the tool applies the proposed thresholds when they are higher than the current ones;
  - keeps a **history** of every change (when, by whom, automatic or not, thresholds before and after), shown on the page.
- A Scripts-tab model **Windows Update status** (part 3), read-only.

## Non-goals

- Changing any policy the tool did not create, or any setting of its own policy other than the build ranges and the assignment.
- Windows 10, feature-update or driver policies, expedited updates, update rings.
- Application permissions or a scheduler: nothing runs while nobody signs in (same model as the removal and update sweeps).
- Lowering a threshold automatically.

## Anti-goals

- Blocking users by surprise. The page says that a device below the threshold is non-compliant and that a conditional-access policy requiring compliance would then block it; the policy is created **without assignment**, and the page suggests a pilot group first.
- A threshold taken from anything else than Microsoft's catalog of released updates (not the fleet's own builds: an Insider device or an early device would set it).
- A version left out of the ranges by accident: the allowed versions are an explicit setting, shown on the page.

## Constraints

- Delegated access only; Graph beta; every call checked against the beta reference before being written; nothing verified on a real tenant until a trial (say so in every PR).
- One new permission: `DeviceManagementConfiguration.ReadWrite.All` (it reads the catalog and writes the policy; the read variant alone would not allow applying). New optional section `windows_build`, which also needs `device_inventory` (fleet counts).
- Every shown string in `locales/en.json` and `fr.json`; errors as `error.…` keys.
- `web.py`, `app.js` and `updates.js` are already long: new code in new modules (`windowsbuild.py`, `windowsbuildweb.py`, `windowsbuildcheck.py`, `static/windowsbuild.js`), hook lines only elsewhere.
- Device script (part 3): Windows PowerShell 5.1, base64 JSON settings, one line of JSON under 2000 characters, `exit 0`, Pester for every branch.

## Facts from the Graph beta reference (checked 2026-12-01)

- `GET /deviceManagement/windowsUpdateCatalogItems` lists `windowsQualityUpdateCatalogItem` entries: `releaseDateTime`, `kbArticleId`, `classification` (`security`, `nonSecurity`, …), `qualityUpdateCadence` (`monthly`, `outOfBand`), `productRevisions` — each with `productName` (*Windows 11*), `versionName` (*24H2*), `releaseDateTime`, `osBuild` (`majorVersionNumber`, `minorVersionNumber`, `buildNumber`, `updateBuildRevision`) and its knowledge-base article. Least privileged delegated permission: `DeviceManagementConfiguration.Read.All`.
- `windows10CompliancePolicy.validOperatingSystemBuildRanges` is a collection of `operatingSystemVersionRange` (`description`, `lowestVersion`, `highestVersion`, both inclusive). `PATCH /deviceManagement/deviceCompliancePolicies/{id}` needs `DeviceManagementConfiguration.ReadWrite.All`.

## Approaches

- **Source of the threshold.** (picked) Intune's quality-update catalog: official, same permission family as the policy. Rejected: the Windows Update for Business deployment-service catalog (needs the broader `WindowsUpdates.ReadWrite.All`); the highest build seen on the fleet (unreliable: depends on which device updated first).
- **Which policy.** (picked) A dedicated policy the tool creates and owns. Rejected: editing an existing policy chosen by the administrator (risk of overwriting its other settings).
- **Where in the interface.** (picked) A **Windows** sub-tab inside **Updates**. Rejected: a sixth header tab (the header was just reorganised for five).
- **Manual or automatic.** Both, as a setting (the maintainer's choice).

## Design

### The threshold

- For each allowed version (for example `24H2` → build `26100`, `25H2` → `26200`), take the catalog entries with `classification == "security"` and `qualityUpdateCadence == "monthly"` whose product revision is *Windows 11* of that version, released at least `lag_days` ago (on the revision's `releaseDateTime`), and keep the newest. Proposed range: `lowestVersion = 10.0.<build>.<revision>`, `highestVersion = 10.0.<build>.<HIGH>` (the highest revision value Intune accepts is a real-tenant question; the code keeps it in one constant).
- A version allowed but absent from the catalog keeps its current range (or none) and is flagged on the page.
- The allowed versions default to the Windows 11 versions present both in the catalog (a release in the last 90 days) and in the fleet inventory; the administrator can tick or untick versions.

### The policy

- Created from the page: `#microsoft.graph.windows10CompliancePolicy`, display name *IntuneAppFastDeploy - Windows 11 minimum build*, description saying the tool manages it, `validOperatingSystemBuildRanges` set to the proposed ranges, the required non-compliance action (block — i.e. *mark non-compliant* — after a grace period; grace period in days is a setting, default 0), **no assignment**. Its id is kept in the settings.
- Assignment: from the page, with the existing group/all-devices target editor (`stageEditor`), through `POST …/deviceCompliancePolicies/{id}/assign`.
- The tool reads the policy before every write and only PATCHes `validOperatingSystemBuildRanges`. If the policy was deleted in the portal, the page says so and offers to create it again.

### Settings and history

`config/windowsbuild.json`: `{"settings": {"mode": "manual" | "automatic", "lag_days": 14, "grace_days": 0, "versions": ["24H2", "25H2"], "policy_id": "…"}, "history": [ … ]}`. History entries (newest first, 200 at most): `at`, `by` (account), `automatic`, `ranges_before`, `ranges_after`, `releases` (KB per version). Settings changes are recorded too.

### Automatic mode

A `DailyCheck` subclass (`dailycheck.py`), started at sign-in like the removal and update sweeps, for sessions that hold the section's permissions. It reads the catalog, computes the proposal, reads the policy, and PATCHes when a proposed lowest version is higher than the current one for at least one allowed version (never lower). A failure is logged and the check does not count as done (the next sign-in retries). Every change writes a history entry naming the account whose sign-in started it.

### Fleet view

From the inventory (`graph.managed_devices()`: `osVersion`), per allowed version: devices on it, devices below the proposed threshold, devices below the current one; devices on a Windows 11 version that is not allowed; the list of devices below, on demand.

### API (new module `windowsbuildweb.py`)

| Route | Needs | Answer |
|---|---|---|
| `GET /api/windows-build` | `windows_build` | settings, policy (exists, name, assigned), per-version rows (current, proposed, release, counts), history |
| `PUT /api/windows-build/settings` | `windows_build` | settings |
| `POST /api/windows-build/policy` | `windows_build` | creates the policy (refused when one exists) |
| `PUT /api/windows-build/policy/assignments` | `windows_build` | assigns it |
| `POST /api/windows-build/apply` | `windows_build` | applies the proposal (manual), returns the history entry |
| `GET /api/windows-build/devices?version=` | `windows_build` | devices below the threshold for a version |

### Part 3 — the Scripts-tab model

`scripts/detections/Get-WindowsUpdateStatus.ps1`, template `windows_update`: one flat JSON object with `DisplayVersion`, `Build` (`CurrentBuild.UBR`), the date and KB of the last installed update (read-only, from the update history; never searching or installing), `RebootPending`, `WuauservStartType` / `WuauservStatus`, and the result of the last update attempt. The Scripts tab already turns it into sortable columns.

### Part 1 — the README procedure

In README / README.fr, section *Following Windows updates*: switch on *Tenant administration > Connectors and tokens > Windows data*; a Settings-catalog policy for diagnostic data (*Allow Telemetry* at least *Required*, *Allow device name to be sent in Windows diagnostic data*); where the reports are (*Reports > Windows updates*, Windows Autopatch reports); the optional Windows Update for Business reports in Azure Monitor (Log Analytics). Then the tool's **Windows** sub-tab and the Scripts model.

## Calls made while writing, not discussed with the maintainer

(From a builder's read of this document; each is the safer choice, to check while reading.)

- **Read back from Intune.** The policy carries a marker in its description (`[iafd:windows-build]`). A new instance with an empty `config` folder finds it by that marker (`GET /deviceManagement/deviceCompliancePolicies`, filtered on the Windows type) and adopts it; creating is refused while a marked policy exists. Settings other than the policy id fall back to their defaults; the history starts empty.
- **No range means non-compliant.** Before an apply, the page lists the devices that would be left without a range (on an unticked version, or on a version missing from the catalog) and asks to confirm. An apply or a creation that would leave the policy with **no range at all** is refused (`error.windows_build_no_range`).
- **The tool owns the ranges.** An apply writes exactly one range per allowed version; ranges added by hand in the portal are replaced (the history keeps the ranges before). **Manual** apply may lower a threshold — the confirmation shows it as a decrease; **automatic** never lowers.
- **Automatic mode only raises existing ranges.** With no policy, or for a version without a range yet, it does nothing (logged); a first range needs a manual apply.
- **Section gate.** The **Windows** sub-tab depends on `windows_build` only (`DeviceManagementConfiguration.ReadWrite.All` + `device_inventory`), not on `updates`: the **Updates** tab opens when either is available, on the sub-tab the person may use; the other sub-tab shows as locked.
- **Assignment.** Any target the target editor offers is accepted, *all devices* included; the page shows the policy's current assignments (read with `GET …/assignments`) and repeats the pilot-group advice.
- **Inventory versions.** `osVersion` with a build at or above 22000 is Windows 11. Without a revision, a device is compared on the build only and counted apart as *revision unknown*; without `osVersion`, as *not reported*.
- **Store.** `config/windowsbuild.json` through the store pattern (lock, read-modify-write, atomic replace), shared by the routes and the daily check.

## Delivery

1. **PR 1** — the Scripts-tab model (part 3) and the README procedure (part 1).
2. **PR 2** — the **Windows** sub-tab: section and permission, catalog reading and threshold, the policy (create, assign, apply by hand), fleet view, settings, history.
3. **PR 3** — automatic mode (daily check at sign-in).

## Only a real tenant can settle

What the catalog really returns for Windows 11 (versions, revisions, classification of each month's release, how far back it goes); the highest revision value `highestVersion` accepts and how Intune compares versions; whether creating a compliance policy with only build ranges (and the required block action) is accepted; how fast devices re-evaluate after a PATCH; what `osVersion` the inventory reports (with or without the revision).
