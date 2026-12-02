# Windows versions of the fleet: who is behind

Date: 2026-12-01. Status: for the maintainer's approval (questions of the builder check answered the same day).

## Intent

The maintainer does not know which PCs are behind on Windows: which version they run, which monthly patch they have, and why they have not taken the newer ones. They want **the list of the PCs by Windows version, with as much information as possible on who is behind**.

What they do with it, in their words: **contact the users by hand and force the update by hand**. Forcing means opening the device in the Intune portal and using **Sync** or **Restart** there. The tool gives a link to that page; it does not act on the device itself.

This builds on two pull requests not merged yet: #53 (the **Windows Update status** model of the Scripts tab, which reports per device the last update installed, a pending restart, the state of the Windows Update service and the last result) and #54 (the **Windows** sub-tab of **Updates**, which reads Intune's quality-update catalog and keeps the minimum-build compliance policy).

## Goals

A new read-only sub-tab **Windows versions** in **Updates**, next to **winget** and **Windows** (`#/updates/versions`), showing:

1. **A summary per version**: for each Windows version found in the inventory (Windows 11 25H2, 24H2, 23H2, older Windows 11, Windows 10, not reported), the number of PCs, how many are up to date, how many are behind, how many cannot be told, and the end-of-support date of the version when the catalog gives one.
2. **The list of every Windows PC Intune manages**, most behind first, with per PC:
   - device name, and a link to its page in the Intune portal;
   - primary user: display name and email address (what to contact);
   - Windows version (23H2, 24H2, …) and build (`osVersion`);
   - **patch level**: the newest monthly security release of the catalog that the device's build has reached, shown as its month and KB ("November 2026, KB…");
   - **how far behind**: the number of monthly security releases published since that one and older than the delay (below), and the month of the oldest one missing;
   - **severity of what is missing**: whether one of the missing releases fixes a vulnerability Microsoft marks as exploited, and the highest severity among them, from the catalog;
   - last Intune sync, as an age in days (a PC that no longer syncs cannot be updated: it is off, lost or out of the network);
   - **from the Windows Update status script, when it is deployed**: pending restart, Windows Update service start type and state, result of the last cumulative update attempt, last KB installed and the days since, and the date of that report;
   - Windows edition, when Graph gives it (an LTSC device is not serviced like the others).
3. **Filters**: version, state (behind / up to date / cannot tell / not syncing), exploited vulnerability missing, pending restart, and a text search on device and user.
4. **For the follow-up by hand**: a button that copies the email addresses of the PCs shown (after filters), and a CSV export of the rows shown with every column above.

**Behind** means: a monthly security release for the device's version was published at least **N days** ago and the device's build is below it. N is the delay of the **Windows** sub-tab (setting `lag_days`, 14 by default), so both sub-tabs call the same devices late.

**States of a PC**, in the order the list sorts them (worst first):

1. **Version out of support**: its version's end of support is past. Sync or Restart will not fix it; it needs a feature update. It ranks above every other state whatever its patch level.
2. **Behind**: as above; among them, the most releases missing first. A build older than the oldest release the catalog holds misses every release it lists: behind by **at least** that many (decided by the maintainer after the final review), ranked before a PC missing exactly as many.
3. **Cannot tell**: no revision, a version or build the catalog does not list, a build older than every release the catalog holds while none of them is older than the delay yet, an unreadable catalog. The reason is shown.
4. **Up to date**.

Independently of the state, two flags: **not syncing** (last sync older than a few days) and **exploited vulnerability missing**. That flag, and the highest severity, look at **every** security release the device lacks, out-of-band ones and those younger than the delay included: a PC missing a fix for an exploited vulnerability published three days ago is flagged, though not yet counted as behind.

## Non-goals

- Acting on devices: no sync, restart, expedited update or policy from this sub-tab (the maintainer chose the portal link).
- Sending messages to users.
- Reading licences.
- Windows Update for Business reports (Log Analytics) or Intune report exports.
- Changing the compliance policy of #54: this sub-tab only reads.

## Anti-goals

- **Calling a PC up to date when the tool cannot know**: a build without revision, a version the catalog does not list, an unreadable catalog. Such a PC is shown as "cannot tell", with the reason, never as up to date.
- **Needing write permissions to see the list**: an administrator with read rights only must be able to open it.
- Hiding a PC: every Windows device of the inventory appears, in its version group or under "not reported".

## Constraints

- Delegated Microsoft Graph beta only, as the rest of the tool. Every new Graph call or field is checked against the beta reference before being written and listed in the README.
- **Permissions**: a new optional section `windows_versions` in `config.FEATURE_PERMISSIONS` with `DeviceManagementConfiguration.Read.All` (the catalog; the ReadWrite permission already counts, `config.is_granted`), needing `device_inventory` (`FEATURE_NEEDS`). The script columns need the `scripts` section; without it they are left out and the page says what to grant. The maintainer's tenant already grants all of these.
- **Recognising the Windows Update status script** among the deployed detection scripts: by its embedded settings, as the winget collectors are (`winget.embedded_config`). PR #53 gives that model empty settings today; before #53 is merged, its settings become `{"collector": "windows_update", "v": 1}` so a deployed copy can be found by its content, whatever it was renamed to. That change is a commit on the #53 branch (`feat/windows-update-status`), part of this work. No copy of the model has been deployed through Intune yet (#53 is not in any running instance), so no fallback for copies without the marker is needed. Several deployed copies: their device states are merged, the newest report per device wins. Reports older than a few days are shown with their age.
- **Joining** script reports to devices by the Intune managed-device id (`deviceRunStates` with `managedDevice` expanded, as the winget list does).
- **Version of a device**: from `osVersion` (`10.0.<build>.<revision>`) and the catalog's product revisions (`productName`, `versionName`, `osBuild`), as `windowsbuild.releases` does for Windows 11. Windows 10 devices are grouped as Windows 10; their patch level is computed the same way if the catalog lists Windows 10 revisions, otherwise "cannot tell".
- **Patch level**: the newest monthly security release (classification `security`, cadence `monthly`) of the device's build whose revision is at or below the device's revision. A device on a later non-security or out-of-band revision keeps the patch level of the security release below it. This holds when the device's revision is one the catalog lists (any classification or cadence: the non-security "D" and out-of-band releases are in the catalog too).
- **Hotpatch, with and without** (decided by the maintainer: the tool handles both). Intune turns hotpatch on by default for eligible devices (Windows 11 Enterprise 24H2 or later, VBS running): in eight months of twelve they install a security update without restart, whose revision may not be the one of the month's cumulative update in the catalog. So:
  - a revision the catalog lists is read as above, whether it comes from a hotpatch or a cumulative update;
  - a revision the catalog does not list is **never called behind on its build alone**. The Windows Update status report decides when there is one (hotpatch enrolled, last update installed with its build and date); without it the PC is **cannot tell**, with the reason "revision not in the catalog: probably a hotpatch";
  - the #53 model reports two more fields, `HotpatchEnrolled` (the device has the hotpatch policy) and `VbsRunning` (virtualization-based security running, required for hotpatch); the builder checks on Microsoft's documentation where Windows exposes both;
  - the list shows per PC whether it is on hotpatch when known, and the page says where to check the setting in the Intune admin center: **Tenant administration > Windows Autopatch > Tenant management > Tenant settings** (the tenant default) and **Devices > Windows updates > Quality updates** (the policies, which win over the default); on a device, **Settings > Windows Update > Advanced options > Configured update policies**, "Enable hotpatching when available".
- **End of support**: only the catalog's date (decided by the maintainer), one per version. Microsoft's dates differ by edition (Windows 11 24H2 Home and Pro ended in October 2026, Enterprise and Education end in October 2027); the page says so next to the date, and the edition column lets the administrator tell them apart.
- **Windows Server**: Windows Server 2025 shares build 26100 with Windows 11 24H2. A device whose edition says it is a server is listed in its own group, **Windows Server**, outside the PC counts, and is never given a user to contact.
- **Device fields** read from `managedDevices`: the ones read today, plus the primary user's display name and email address, and the edition, under the names the beta reference gives for `managedDevice` (expected `userDisplayName`, `emailAddress`, `skuFamily`).
- **Catalog fields**: `cveSeverityInformation` (`maxSeverityLevel`, `exploitedCves`) of quality items; the end of support of a version from the feature-update items of the same catalog (`windowsFeatureUpdateCatalogItem`: `version`, `endOfSupportDate`). No lifecycle table in the tool: if the catalog does not give a date, none is shown.
- **Portal link** of a device: `https://intune.microsoft.com/#view/Microsoft_Intune_Devices/DeviceSettingsMenuBlade/~/overview/mdmDeviceId/<id>`, the id validated as a GUID.
- Texts in `locales/en.json` and `fr.json`; README and README.fr kept in step; screenshots of the new sub-tab in both languages; demo data in `tests/demo.py` and the fake tenant.
- The CSV export guards against formula injection (a cell starting with `=`, `+`, `-`, `@` is prefixed) since device and user names come from devices.
- **Order of work**: from `main` once #53 and #54 are merged, so this pull request does not stack on open ones.

## Approaches

1. **A new read-only sub-tab in Updates** (chosen). It needs only read permissions, keeps the Windows sub-tab about the policy, and reuses the catalog reading of #54 and the script reading of the winget list.
2. **A list at the bottom of the Windows sub-tab of #54.** Less code, but locked without the write permission, and that page already holds the threshold, the policy, its settings and its history.
3. **Columns in the Devices tab.** The table exists, but that tab is about software; no grouping by version nor priority, and `app.js` is already too long.

The maintainer has every permission granted, so 1 and 2 differ only in where the list is; 1 was proposed for the reasons above and kept.

## Decided by the maintainer

- The purpose: follow up users by hand and force the update by hand from the Intune portal (Sync, Restart), from a link per PC. No expedited updates, no buttons acting on devices.
- As much information as possible per PC.
- End of support: the catalog's date only, no table of dates per edition in the tool.
- Hotpatch: handled with and without, and the page says where to find the setting.

## Calls made while writing (to be checked)

- "Behind" uses the delay of the Windows sub-tab (14 days by default) rather than a delay of its own.
- Every Windows device appears, Windows 10 included, though the fleet is meant to be Windows 11 only: a Windows 10 PC is exactly the kind of PC to find.
- The script columns come from the Windows Update status model only; no new script.
- Copy of emails and CSV export rather than any message sent by the tool.
- The settings of the #53 model change before #53 is merged (marker), rather than recognising the script by its name.
- A version out of support ranks above "behind"; the exploited-vulnerability flag ignores the delay and counts out-of-band releases.
- Windows Server devices are listed apart, outside the PC counts.
- A revision the catalog does not list is "cannot tell" unless the Windows Update status report settles it; the #53 model gains `HotpatchEnrolled` and `VbsRunning`.

## Left to the builder

- Module split (a pure module for versions, patch level and summary; routes; a JS module), names, and the per-session cache of the catalog and the inventory (the Windows sub-tab keeps them a few minutes).
- Column order, default sort beyond "most behind first", and how long a script report stays "recent".
- Paging or virtualisation if the list is long.
- Demo data: a few PCs per version, one Windows 10, one not syncing, one with a pending restart, one missing a release with an exploited vulnerability, one without revision.

## What only a real tenant can settle

To add to CLAUDE.md, *What only a real tenant can settle*:

- whether `GET /deviceManagement/windowsUpdateCatalogItems` returns the feature-update items with `version` and `endOfSupportDate`, and Windows 10 product revisions;
- whether `cveSeverityInformation` is filled on the quality items;
- how far back the catalog goes (a build older than its oldest release is "cannot tell");
- whether the catalog lists the hotpatch revisions, and the revision a hotpatched device reports in `osVersion` (if the catalog lists them, hotpatched PCs are read from their build alone);
- what `skuFamily` (or the edition field) holds for Windows 11 Pro, Enterprise and Windows Server;
- whether `managedDevices` returns the user's display name, email address and edition with delegated `DeviceManagementManagedDevices.Read.All`;
- the portal URL of a device.
