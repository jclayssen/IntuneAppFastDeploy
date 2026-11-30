# A new version supersedes the app already in Intune

Date: 2026-11-30. Status: design approved by the maintainer (same day). Size: small change.

## Intent

Publishing a newer version of a software through **New application**, or through **Replace with a newer version** in the inventory, always creates a separate app. When Intune already holds an app of the same software (7-Zip 26.00), the new one (7-Zip 26.06) is not linked to it: two apps live side by side and the older one is never superseded. Supersedence only happens when the person starts from **Update** on that exact app. The maintainer wants the tool to find that app by itself and supersede it.

## Goals

- After the analysis of a new app, look in Intune for an app of the same software, newest of its chain, older than the installer.
- One match: the review screen opens as an update of that app (supersedence by default), with a banner saying so and a way back to a separate new app.
- Several matches: the person picks one, or keeps a separate new app.
- An app of the same software that is already at this version or newer: a warning only, no switch.
- The "install only where an older version is found" block keeps working on the update screen, for devices where the old version was installed by hand.

## Non-goals

- Any automatic publication: nothing changes in Intune before the person clicks **Publish**.
- Merging or cleaning duplicate apps already in Intune.
- Matching on anything the installer cannot tell (file name, description).

## Anti-goals

- Superseding a different software because names look alike (7-Zip x64 vs x86, "Zip" vs "7-Zip").
- Superseding an app that is already superseded, or a newer one with an older installer.
- A failing lookup (403, 503) blocking the publication of a new app.

## Approaches

| Approach | Trade-off | Decision |
|---|---|---|
| **Automatic switch on the review screen** (server proposes the match, the screen opens as an update, link back to a separate app) | What the maintainer asked for; reuses the existing supersede workflow untouched | **Picked** |
| Suggestion only (a notice with a button "Update 7-Zip 26.00 instead") | One more click; the person can miss it, which is the bug today | Rejected |
| Match on the server at publish time, without showing it | Invisible change of behaviour, no way to say no | Rejected |

## Design

- **Matching** (pure functions in `appmodel`, unit tested):
  - MSI installer with an upgrade code: an app whose `msiInformation.upgradeCode` is the same (case-insensitive, braces ignored).
  - Otherwise: same name once version numbers and surrounding spaces are removed, casefolded (`7-Zip 24.08 (x64 edition)` → `7-zip (x64 edition)`), and same publisher when both have one.
  - Only the newest of a chain: an app that no supersedence of another app points at.
  - Version of the app lower than the installer's: a candidate. Equal or higher: listed as "already there" for the warning. Versions that cannot be compared: a candidate, without preselection.
- **Server**: `start_analysis` without `app_id` lists the Win32 apps (`graph.list_apps`, already used by `removalsync`) and, for the few candidates, reads their relationships to drop those superseded by another app. The job result gets `candidates[]` (summaries) and `already[]`. A Graph error during the lookup is logged and leaves both lists empty.
- **Switching**: choosing a candidate on the review screen loads that app as `existing` for the job (new route `POST /api/jobs/{id}/existing {app_id}`, the id checked against the job's candidates), and returns the update form (`propose_form(analysis, existing)`), the current app's rollout and its older versions. Choosing "separate app" clears it (`app_id: null`) and returns the new-app form. Publishing then goes through the existing `supersede` / `inplace` / `new` modes.
- **Interface**: on the review screen of a new app, a banner above the form: "7-Zip 26.00 is already in Intune: this version will supersede it. [Publish as a separate app]"; with several, a select; with `already[]`, a warning. Texts in `en.json` and `fr.json`.
- **Docs**: README.md and README.fr.md (publishing, inventory replacement), screenshots if the review screen changes visibly.

## Constraints

- Nothing tried on a real tenant: whether the list of `mobileApps` filtered on Win32 returns `msiInformation` with `upgradeCode` is to be checked against the Graph beta reference and stated in the pull request.
- `web.py` and `app.js` are over 800 lines: matching logic goes in `appmodel` (or a small new module), only hook lines in the big files.

## Left to the builder

- Exact version comparison (dotted numbers, numeric parts compared as integers).
- Whether the select also offers "separate app" as an option, or the link alone.
