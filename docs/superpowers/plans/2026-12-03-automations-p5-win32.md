# Automations, P5: automated Win32 applications — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An application whose new versions the tool finds, prepares and publishes by itself, from a source (winget manifests, a GitHub release, a fixed vendor link). The tool fills everything it can and asks only for what is missing. It publishes to the pilot groups, then promotes to production after N days without install failures, and notifies at each step.

**Spec:** `docs/superpowers/specs/2026-12-03-automations-design.md`, sections *Threat model → Supply chain*, *Automated Win32 application*, *Interface*.

**Depends on:**
- P1, the engine and the Automations page (PR #83);
- P2, notifications (PR #85);
- P4, sources (PR #84).

P5a does not depend on any of them and goes first, against `main`.

**Delivery:** three pull requests.

| PR | Content | Base |
|---|---|---|
| P5a | `publishflow.py` extracted from `web.py`, `appmodel.missing_fields`, this plan | `main` |
| P5b | Win32 automation engine: store records, timer check, guards, publication at sign-in / Run now, promotion, events | `main` once #83, #84, #85 and P5a are merged |
| P5c | Interface: new automated application, automation page, **Update** without a link, "find the source" | P5b |

## Global Constraints

- Delegated by default. The timer makes **no Graph call**: it reads public sources, downloads, analyses, checks the guards and notifies. Intune changes run at the next sign-in or from **Run now**, with that administrator's session, and are logged under their name (`delegated:<login>`). App-only (P3) later reuses the same code with another `Actor`.
- Every publication goes through `publishflow.PublishFlow`, the code the review screen uses. There is no second way to build a body or a package.
- Supply-chain guards are always on, and the settings cannot turn them off:
  - the first publication is confirmed by a person;
  - the pinned signer and download host are kept;
  - the SHA-256 must match the source's;
  - a version must reach a minimum age before it is adopted;
  - no downgrade;
  - the pilot always comes before production;
  - publications per automation per day are capped;
  - `publish.refuse_rule_app` applies.
- An automation run never uses the job slots of a person: jobs are owned by `automation:<id>`, one at a time, behind a global lock.
- Texts go under the prefixes `auto` (page) and `alerts` (notifications), in both languages; both READMEs and the screenshots are updated.

## Review Focus

1. P5a changes no behaviour. Every test of `test_web.py`, `test_publish.py` and the review screen passes unchanged.
2. `missing_fields` and the body builders agree: an empty list means `new_app_body` / `clone_app_body` succeed (parametrised test).
3. Nothing reaches Intune for a version that failed a guard (P5b). Each guard has a test that ends with no Graph call and with `blocked` plus a notification.
4. A version prepared by the timer and published at sign-in is the same file: the download is repeated and its SHA-256 must equal the prepared one (P5b).
5. Promotion never takes "no device reported" for success: `min_installed` holds it back (P5b).

---

### P5a — Task 1: `appmodel.missing_fields` (done)

**Files:** `src/iafd/appmodel.py`, `tests/test_appmodel.py`.

- `missing_fields(form, analysis, existing=None) -> list[{"field", "code", "detail"}]` runs each check of the body builders separately: name, publisher (new application only), install and uninstall commands, detection, install context, advanced settings, the "remove the older version first" settings.
- `FormError` and the builders are untouched; the routes still stop at the first error.

### P5a — Task 2: `publishflow.py` (done)

**Files:** Create `src/iafd/publishflow.py`, `tests/test_publishflow.py`; Modify `src/iafd/web.py`.

- `PublishFlow(settings, rollout_store, removals, updates)`:
  - `analyze(job, result, graph, app_id)` reads the installer and prepares the review: of `app_id`, of the matching application (`sameapp`), or of a new one;
  - `review(graph, job, app_id)`;
  - `check(job, form) -> mode` validates everything before the upload;
  - `package(job, form)`, `ensure_package(job)` and `replacement(form)`;
  - `publish(job, form, mode, graph, saved_by) -> outcome`.
- `web.py` keeps the session, the job claims and the threads, and calls the flow.

### P5b — Task 3: the automation record

**Files:** Modify `src/iafd/automationstore.py`; Create `tests/test_win32_store.py`.

Shape: `automations[<id>]` gains `kind: "win32"` and the fields below. The id is a slug plus 8 hex characters; it is never derived from a source string.

```text
source:   {type: winget, package_id} | {type: github, repo, pattern} | {type: url, url}
app_id:   the current Intune application of the lineage
lineage:  [app ids, oldest first]   (supersedence keeps two, as today)
known:    {version, sha256, host}
pinned:   {signer: {subject, spki_sha256} | null, host}   (set by the person's first confirmation)
overrides: the form fields the person set (install/uninstall, detection, run_as, …)
languages: null (the default of the settings) | [preferred language tags, best first]
rollout:  {promote_after_days: 3, min_installed: 1, max_failed: 0}
guards:   {min_release_age_hours: 48, max_publish_per_day: 1}
state:    {status: ok|waiting_age|ready|needs_info|blocked|pilot|error,
           pending: {version, sha256, url, released_at, missing: [...], reason},
           pilot_since, published_today: [dates], last_error}
```

Every field is validated on write, the way `AutomationStore.update_settings` is, and a record that is not valid on read is backed up.

### P5b — Task 4: `automation_win32.py`, the check (timer, no token)

1. `release = source.latest()`, using P4 (`sources.wingetmanifest`, `github`, `fixedurl`), with the preferred languages (the automation's, else `settings.defaults.languages`). An unsupported type sets `blocked` with `error.source_unsupported_type`.
2. Not newer than `known.version` (`winget.compare_versions`): nothing to do. Older: `blocked` (no downgrade).
3. `released_at` younger than `min_release_age_hours`: `waiting_age`. A fixed link counts from the first time it was seen.
4. Download through `download.download` (the address guard) into a job owned by `automation:<id>`.
   - When the source gives a SHA-256 and the file differs: `blocked`.
   - When the source gives none (`Release.hash_known` false): the version needs a person's confirmation, the same as a first publication.
5. A download host other than `pinned.host`: `needs_info` with reason `host_changed`, to be confirmed by a person.
6. Signer: `signature.signer()` reads it, but **verifies nothing** (see `signature.py`). A real Authenticode check (`signify` or `osslsigncode` in the image) is evaluated first. Without one, a different subject or key sets `blocked`; the same one is recorded but trusted only as far as the hash and host checks go. A renewed certificate is approved with one click, which pins the new one.
7. Build the form from these, in order:
   1. `propose_form(analysis, last published app snapshot)`;
   2. the release hints: switches, scope → `run_as`, MSI product code → MSI detection, `AppsAndFeaturesEntries` → registry `DisplayVersion` detection in the right hive and view;
   3. `overrides`.

   Then `missing_fields`.
8. Set the state to `ready` or `needs_info`, delete the download, and notify `new_version`, `needs_info` or `blocked`, once per version.

### P5b — Task 5: publication at sign-in and on Run now

- A `Registry` kind `win32:<id>` per record, gated by the base permission and proved with the `apps` read.
- `ready` and enabled, and `published_today` under the cap:
  1. download again and compare the SHA-256 with `pending.sha256`;
  2. `flow.analyze(job, result, graph, app_id)`;
  3. rebuild the form against the application as it is now, then `missing_fields` again;
  4. `flow.check`, then `flow.publish(mode="supersede", rollout="pilot")`.
- Then: lineage and known version updated, `pilot_since` set, notification `published`.
- A new application (no `app_id`) is created only from the interface, by a person (P5c).

### P5b — Task 6: `promotion.py`

- At sign-in, for each automation in `pilot` for at least `promote_after_days`, read `graph.device_statuses(app_id)`.
  - `installed >= min_installed` and `failed <= max_failed`: `publish.promote`, notification `promoted`.
  - Otherwise: stay in pilot, notification `blocked` with the counts, once per version.
- `deviceStatuses` values come from the beta reference. The fake gains per-device statuses.

### P5c — Tasks 7 to 9: interface

- **New automated application** (`#/work`):
  1. search the winget index, a GitHub repository or a link;
  2. a release card, with the channel (`WingetIndex.editions`: Firefox, ESR, Developer Edition) and the language package chosen from the preferred languages (`choose_language`), each changeable;
  3. only the missing fields, the others folded under *n fields filled in*;
  4. confirm, which pins the signer and the host and publishes to the pilot.
- **Automations page**: the preferred languages (`clean_languages`), saved in `settings.defaults.languages`.
- **Automation page** (`#/automations/<id>`): source, languages (or the default), pins, current and pending versions with what is missing, rollout, guards, history, **Run now**, **Pause**, **Forget**.
- **Update** on an application page: with an automation, no link is asked. Without one, **Find the source** looks in winget by name and publisher (`sameapp.software_key`).
- Screenshots in both languages; both READMEs.

## Not settled here

- Whether `signify` works in the image (OpenSSL 3), or `osslsigncode`.
- How `deviceStatuses` reads on a real tenant (delay, failure states).
- ~~The real `source2.msix` schema.~~ Checked on 2026-12-04 (schema 2.1, 16 661 packages, 4 MB); the search of P4 was adjusted to it: winget's normalisation, every word of the query, shortest id first.
