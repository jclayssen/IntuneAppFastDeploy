# Automations: latest versions, automatic updates, winget installs, notifications

Date: 2026-12-03. Status: design approved by the maintainer (plan mode, same day).

## Intent

Every Win32 publication today starts from a link typed by an administrator. The link is forgotten once the installer is analysed, so updating an application means finding and typing a new link. Nothing looks for a newer version, nothing runs while nobody signs in, and nothing tells anyone what happened.

The maintainer wants the tool to manage **automations**:

- **New application:** type a name, and the tool finds the latest release, downloads it, fills in everything it can from the installer, the source and saved defaults (pilot groups, settings), and publishes on its own when nothing is missing. When something is missing, it asks for that and only that.
- **Update:** the tool already knows where the application comes from. It fetches the new version and carries over everything from the previous one.
- **Daily check:** every automated application is checked once a day for a new version. A new version is published and rolled out on its own, and a notification says so. A notification also says when a version cannot go out because something is missing.
- **winget:** search the winget catalog and install a package through Intune without packaging an installer; update winget packages automatically as soon as an update is seen, with a notification; list the applications deployed through winget, and point at inventory software that winget could manage.
- **One page** that lists every automation the tool runs, the three existing daily checks included, with the settings of each.

## Decisions taken with the maintainer

| Question | Choice |
|---|---|
| Should automations act while nobody is signed in? | **Both modes.** *Hybrid* by default: a timer reads public sources without any token, prepares, and notifies; Intune actions run at the next administrator sign-in or from one click. *App-only* as an option: a certificate on a separate Entra app registration lets automations act with nobody signed in. |
| Notification channels | **SMTP** (including Office 365 SMTP with OAuth through an Entra app), **Teams Workflows**, **e-mail via Graph**, **generic webhook**. |
| "The list of applications installed through winget" | **Both:** a page of the applications the tool deployed through winget, and a badge *available on winget* in the inventory. |
| Default rollout of a version published by an automation | **Supersedence → pilot groups → production automatically** after N days without install failures (per automation). |

The first decision overturns a rule the project has kept so far: CLAUDE.md, SECURITY.md, both READMEs and the [auto-end removals design](2026-11-30-auto-end-removals-design.md) (*Approaches*, options 3 and 4) refuse any timer and any stored credential. This design keeps the delegated mode as the default and makes the app-only mode an option with its own registration, its own kill switch and a narrower set of actions (see *Threat model*). Those documents are rewritten openly in the phase that adds it (P3), not by inference.

## Goals

- An **automation store** (`config/automations.json`) and a **scheduler** that runs at a set time every day, plus the existing sign-in trigger and a **Run now** button.
- An **Automations** tab: each automation with its state, last and next run, execution mode, settings and history. The three sign-in checks (end of removal rules, end of update rules, Windows build raise) appear there as automations, unchanged in behaviour.
- **Sources** that turn a name into a release: the winget community repository (index + manifests), GitHub releases, a fixed "latest" link. Each gives a version, an installer URL, its SHA-256 when known, and hints (silent switches, scope, product code, Apps & Features entries).
- **Automated Win32 applications:** new and update flows driven by a source; a completeness check that lists every missing field at once; a review screen that shows only what is missing; automatic supersedence to the pilot, then promotion to production.
- **winget:** catalog search, a permanent Win32 app per package that runs `winget install` (readable back from Intune), automatic updates for those apps and for packages the collectors report, a page of winget apps, an inventory badge.
- **Notifications** on four channels, with events per automation, a test send, and secrets that never leave the environment.
- **App-only mode**, opt-in, certificate only, on a separate registration.

## Non-goals

- Installer types the tool cannot package today: zip, msix, appx, portable, pwa. A source that only offers those is reported as *type not supported*.
- The `msstore` source and the Graph `winGetApp` type (Microsoft Store only).
- Extracting an MSI embedded in a bootstrapper, or guessing an EXE uninstall command the source does not give.
- Reading automations back from Intune when `config/` is lost. Winget apps are readable back (marker), Win32 automations are not: their record lives in `config/automations.json`, which the README already tells people to back up.
- Tenant configuration. The maintainer does not own the tenant: anything to set in Entra or Exchange is written as a recommendation for the tenant owner.

## Anti-goals

These would make the feature a failure even if it works:

- A timer acting with the token of an administrator who is not using the tool (rejected in 2026-11, still rejected).
- A secret, certificate or webhook URL stored in a JSON file of `config/`, returned by the API, written to a log, or shown in the interface.
- Publishing to the whole fleet a version that was never on the pilot, a lower version, a file whose SHA-256 differs from the source's, or a file signed by someone other than the pinned signer.
- An app-only identity able to delete applications, change removal rules, or act on an application that no automation owns.
- A winget Id, a GitHub repository name or a version placed in a URL, a path, a Graph filter or a command line without validation.
- Treating text from a manifest, a release, Intune or a device as trusted: it is escaped in the interface, the Adaptive Card, the e-mail body and the SMTP headers.
- One automation's failure stopping the others; an automation using up the job slots of the administrators.

## Constraints

- Single process (`CMD python -m iafd.web`, uvicorn): a scheduler thread started in the FastAPI `lifespan` is enough. Two containers may share one `config/` folder by mistake: a lock file there keeps a single scheduler active.
- The download path stays `download.download`: http/https, `AddressGuard` against private addresses, no proxy (`trust_env=False`), MSI and EXE only, size limits, disk reservation.
- `RolloutStore.set` rebuilds its record from scratch: automation data must not live in `rollout.json`. `rollout.json` stays the source of truth for an application's groups once it exists; `publish_supersede` already moves it to the new app id.
- The publish workflow lives in closures of `web.py` (`start_analysis`, `load_review`, `job_publish.work`). It moves to a module (`publishflow.py`) before anything can run without an HTTP request.
- Jobs belong to a person (`jobs.create(session.user_id)`, `MAX_JOBS_PER_USER`, `MAX_BUSY_JOBS`). Automation runs use the owner `automation:<id>`, one at a time behind a global lock.
- `appmodel` validation stops at the first error (`FormError`). The completeness check must list every missing field without changing that behaviour for the existing routes.
- Device scripts target Windows PowerShell 5.1, take their settings as base64-encoded JSON, and have a Pester test for every branch.
- Graph calls are checked against the beta reference before being written; nothing here has met a real tenant until the trials listed at the end.
- The Content-Security-Policy is `default-src 'self'`: no web fonts, scripts or images from elsewhere in the interface.

## Approaches considered

**Who acts in Intune**

1. **At sign-in only** (today). Simple and safe, but "every day" means "every day someone signs in".
2. **A timer borrowing the token of whoever is signed in** (rejected again). Acts with the rights of someone who is not using the tool and blurs who did what.
3. **Hybrid (picked, default).** The timer needs no token: it reads public sources, downloads, analyses, checks completeness and the guards, and notifies. What changes Intune runs with the delegated token of the next administrator who signs in (the same trigger as today, logged under their name), or from **Run now**.
4. **App-only with a certificate (picked, opt-in).** A separate Entra registration with *Application* permissions and a certificate mounted as a Docker secret. Automations marked *app-only* act at the scheduled time. Contained as described in *Threat model*.

**Where versions come from**

- **winget community repository (picked, first).** The pre-indexed source gives a searchable catalogue; the manifests give the installer URL, its SHA-256, the switches and the Apps & Features entries. Public, no token, maintained by Microsoft with automated validation.
- **GitHub releases (picked).** For open-source tools not in winget, or published there first.
- **Fixed "latest" link (picked).** For vendors that keep one URL for the current version.
- **Evergreen API** (later, optional, lower trust). MIT, free, but asks not to be abused and refreshes every 8 hours.
- Reusing WinTuner or Komac code (rejected): GPL-3.0, the project is MIT. Ideas only.

**Installing a winget package**

- **A Win32 app wrapping a script that runs `winget install` (picked).** Same mechanism as update rules, works with the community repository, readable back from Intune.
- `winGetApp` (rejected): Microsoft Store only.
- Packaging the installer from the manifest as a normal Win32 app: that is what an *automated Win32 application* with a winget source does; both exist.

## Threat model

**App-only.** Anyone who reads the container's certificate can act as the automation identity with no sign-in and no MFA. With `DeviceManagementApps.ReadWrite.All` (Application), that means publishing code that runs as SYSTEM on every device. Controls:

- **Certificate only**, never a client secret, on a **registration of its own**, so the sign-in registration keeps "no secret, delegated only".
- The certificate is a file mounted read-only (`APP_ONLY_CERT_FILE`, Docker secret), never in `config/`. Its expiry is notified 30 days ahead.
- **Off by default.** Turning it on needs the environment settings *and* an administrator with a proven Intune role, per automation (`execution: app`).
- **Kill switch:** `APP_ONLY_ENABLED=false` wins over everything; a **Suspend** button stops every app-only run until an administrator resumes it.
- **Narrow actions:** supersede inside the automation's own application lineage, assign to the automation's groups, promote, push winget rules for the configured Ids. No deletion (old versions are cleaned at the next sign-in), no removal rules, no application that no automation owns.
- **Traceability:** every action is recorded as `app:<automation id>` in the run history and notified. Intune's audit log shows the registration's name.
- **Recommendations for the tenant owner:** narrowest Application permissions, Conditional Access for workload identities limited to the server's address, access to the host limited to its administrators.

**Supply chain.** An automation turns "a new version appeared somewhere" into "code runs as SYSTEM on the pilot, then everywhere". A compromised vendor, a malicious winget manifest or a hijacked GitHub release would ride along. Guards, always on and not switchable in app-only mode:

- **First publication confirmed by a person.** That click pins the Authenticode signer (subject and public-key hash) and the download host.
- **Signer:** a different signer blocks the version and notifies. A renewed certificate from the same vendor is approved with one click, which pins the new one.
- **Hash:** the downloaded file must match the source's SHA-256 when the source gives one.
- **Host:** a download host other than the pinned one asks for a review.
- **Release age:** a version is adopted only once it is older than `min_release_age_hours` (48 by default), so a pulled release is not shipped.
- **No downgrade**, **pilot before production**, at most `max_publish_per_day` publications per automation per day.
- `publish.refuse_rule_app` still refuses removal and update-rule applications.

**Notifications.** Webhook and Workflows URLs carry their own credential (`sig=`). SMTP and Graph mail need credentials. They come only from the environment (`X` or `X_FILE`), are shown as *configured / not configured*, and are never logged. Webhooks are HTTPS only, without redirects, through the same address guard as downloads, with an explicit `NOTIFY_ALLOWED_NETWORKS` for a target on the local network.

**Parsers.** The winget index (zip + SQLite), manifests (YAML) and GitHub answers (JSON) are untrusted input: size caps, only `Public/index.db` extracted, SQLite opened read-only (`immutable=1`), `yaml.safe_load`, every field validated before use.

## Design

### Execution identity — `actor.py`

`Actor` is what an automation acts as:

- `delegated`: wraps a `Session` (today's behaviour);
- `app`: wraps the app-only token provider.

It exposes `token()`, `login` (the account, or `app:<registration>`), `owner` (for jobs), `kind` and `permissions`. `make_graph(actor)` replaces `make_graph(session)` in automation paths. For `app`, the token's `roles` claim is mapped to features with the existing `config.is_granted`.

### Scheduler — `scheduler.py`

- One daemon thread, started and stopped by the `lifespan` of `web.py`, with an injectable clock and start function (as `DailyCheck`).
- Wakes once a minute, runs the daily pass at `settings.daily_at` in `settings.tz` (default 06:40 Europe/Paris), skips a pass already done that day (persisted).
- Holds an exclusive lock file `config/.scheduler.lock`; a second container finds it held and stays passive.
- The daily pass, for each enabled automation:
  - **no token needed:** read sources, download and analyse, check completeness and guards, record the pending version, notify;
  - **Intune action needed:** run it now if the automation is `app` and app-only is enabled; otherwise mark it *waiting for a sign-in*.
- `/auth/callback` loops over the registry (generalising `DailyCheck.on_sign_in`) and runs what waits, with the new session, logged under that administrator.

### Store — `config/automations.json`

```json
{"version": 1,
 "settings": {"daily_at": "06:40", "tz": "Europe/Paris", "app_only_suspended": false,
              "defaults": {"rollout": {}, "guards": {}, "languages": []}},
 "automations": {"<id>": {
   "kind": "win32_app | winget_app | winget_auto | removal_sweep | update_sweep | windows_build",
   "enabled": true, "name": "", "execution": "delegated | app",
   "source": {"type": "winget | github | url", "package_id": "", "repo": "", "asset": "", "url": "",
              "architecture": "x64", "installer_type": "", "scope": "machine"},
   "app_id": "", "known": {"version": "", "sha256": "", "url_host": ""},
   "signer": {"subject": "", "spki_sha256": "", "pinned_by": "", "pinned_at": ""},
   "overrides": {}, "languages": null,
   "rollout": {"pilot": {}, "prod": {}, "notifications": "showAll",
               "promote_after_days": 3, "min_installed": 1, "max_failed": 0},
   "guards": {"min_release_age_hours": 48, "auto_publish": true, "max_publish_per_day": 1},
   "state": {"status": "ok | waiting | needs_info | blocked | error | disabled",
             "pending": {"version": "", "missing": []}, "pilot_since": "",
             "last_run": "", "last_done": ""},
   "created_by": "", "updated_by": "", "updated_at": ""}},
 "runs": [{"automation": "", "actor": "delegated:<upn> | app:<id> | timer",
           "started": "", "ended": "", "result": "", "detail": "error.…", "version": ""}]}
```

- `AutomationStore` in `store.py`, using `_read_json` / `_write_json`; `runs` capped like the other histories; errors stored as translation keys.
- The three existing checks keep their own stores; their `last_done` moves here, so a restart no longer re-runs them at once.
- `overrides` holds what an administrator typed for a field the sources could not fill (e.g. an EXE uninstall command); it is reused for every later version.

### Sources — `sources/`

Each returns `Release(version, url, sha256, installer_type, released_at, hints)`:

- `wingetindex.py`: `https://cdn.winget.microsoft.com/cache/source2.msix`, cached one day in `WORK_DIR`; search in `packages`, `norm_names2`, `norm_publishers2`, `productcodes2` (V2 schema).
- `wingetmanifest.py`: `raw.githubusercontent.com/microsoft/winget-pkgs/master/manifests/<l>/<Id segments>/<version>/<Id>.installer.yaml` and the locale manifest; root fields inherited by each installer; installer picked by architecture, scope and type.
- `github.py`: `releases/latest` of a strict `owner/name`, asset by pattern, prereleases and drafts skipped, optional `GITHUB_TOKEN`.
- `fixedurl.py`: one URL; `ETag` / `Last-Modified` to skip unchanged files; version read from the file.
- `signature.py`: Authenticode signer of an MSI or EXE (`signify` if it works with OpenSSL 3 in the image, else the signer certificate read with `cryptography`, pinning only).

Type mapping: wix → msi; inno, nullsoft, burn → exe; zip, msix, appx, portable, pwa → not supported.

### Editions and languages

winget publishes some software as one package per channel and per language (checked on the published catalog, 2026-12-04): `Mozilla.Firefox`, `Mozilla.Firefox.ESR` and `Mozilla.Firefox.DeveloperEdition`, each in about a hundred languages (`Mozilla.Firefox.fr`, `Mozilla.Firefox.ESR.fr`), and Thunderbird the same way. Chrome, Edge, VS Code and VLC have channels only (`Google.Chrome.Beta`, `Microsoft.Edge.Dev`). Other packages carry the language on each installer (`InstallerLocale`).

- `WingetIndex.editions(id)` lists the channels of the software and the language packages of the channel of `id`. A last part of an id counts as a language only when the package name ends with the same tag in brackets (`Mozilla Firefox (fr)`), so `Vendor.Tool.cli` stays a channel.
- **Preferred languages** (`clean_languages`: up to five tags, best first, such as `fr-FR, en-US`): a default in `settings.defaults.languages`, which an automation overrides with `languages` (`null`: the default). None: the behaviour without this setting (an installer for every language, or in English).
- They choose the language package (`choose_language`: the exact tag, then the language without a region, then for another region; another script is another language; never a language package behind the channel's version; else the package itself) and, inside one package, the installer (`wingetmanifest.pick`: after architecture and scope, before MSI over EXE). The release gives the installer's language in `hints.language`.
- The channel is the package the automation follows (`source.package_id`): moving from Firefox to Firefox ESR is choosing another package, confirmed by a person like any new source. Before a language package is used (P5b), the publisher of its manifest must be the channel's, and the signer pinned for the automation still applies. A channel offered only as MSIX (`Mozilla.Firefox.Beta.MSIX`) is refused as an unsupported type.
- winget applications (P6): the language package when there is one; otherwise `winget install --locale <tag>`, passed only when the manifest has an installer in that language (to be checked on a device: whether winget then refuses the other installers).

### Automated Win32 application — `automation_win32.py`, `promotion.py`

1. Resolve the release; stop if it is not newer than `known.version` (`winget.compare_versions`).
2. Check release age, host, hash, then download (`download.download`) and analyse (`analyze.analyze`), then check the signer.
3. Build the form: `appmodel.propose_form(analysis, existing)`, then the source hints (silent switches; `Scope` → `run_as`; MSI product code → MSI detection; for an EXE, `AppsAndFeaturesEntries` → registry detection on `DisplayVersion` ≥ version, right hive and view), then `overrides`, then the defaults.
4. `appmodel.missing_fields(form)` runs each validator on its own and returns every missing field (`FormError` unchanged).
5. Nothing missing and `auto_publish`: `publish_supersede` (or `publish_new` for the first version, which a person confirms) to the pilot; `state.pilot_since` set; `known` updated; notify `published`. Something missing: `state.status = needs_info`, `pending.missing` listed, notify `needs_info` with a link to the review.
6. `promotion.py`: once `promote_after_days` have passed, read `deviceStatuses` of the app; at least `min_installed` installed and at most `max_failed` failed → `publish.promote`, notify `promoted`; otherwise `blocked`, notify.

The interactive flows use the same code through `publishflow.py`:

- **New automated application:** search → release card → completeness → publish to the pilot, or a review screen limited to the missing fields.
- **Update** of an application with an automation: no link asked.
- **Find the source** for an existing application: winget search by name and publisher (`sameapp.software_key`).

### winget application — `wingetapp.py`, `scripts/Install-WingetPackage.ps1`

- Device script: `Install` (`winget install --id --exact --source winget --scope`, silent, agreements accepted), `Detect` (installed and version ≥ target; empty target = any version), `Uninstall` (`winget uninstall`). Settings as base64 JSON. Same hardening as `Update-WingetPackage.ps1` (64-bit relaunch, winget from its install folder only, restricted `PATH` as SYSTEM, user scope refused as SYSTEM). That script is not modified.
- A permanent Win32 app per (Id, scope), named `winget - <name> (<Id>)`, marker `[iafd:winget-app]` first in the description, settings in the detection script, so it reads back from Intune. Assigned with the same pilot/production rollout as Win32 apps.
- **Automatic updates** (`winget_auto`, with allowed and excluded Ids):
  - for winget apps of the tool: the timer reads `latest_version` from the index (no token); the action raises the detection target with a PATCH of `rules` and `displayVersion`, as `updatepush._extend` does, pilot first;
  - for packages the collectors report: `updatepush` as today, with today's trust rules (only devices that reported the update).
- **Lists:** a *winget apps* page (apps found by their marker, install state, update setting); an *available on winget* badge in the inventory from matching `detectedApps` name and publisher against the normalised index, shown as approximate (Intune does not say how software was installed), with **Manage with winget**.

### Notifications — `alerts.py`, `alertchannels.py`, `envsecrets.py`, `alertsweb.py`

Built in P2 under the name *alerts* (the locale prefix `notify` and the word *notifications* already name what Intune shows the people on the devices).

- Events: `failed` (an automation run ended in error, keyed by its day) and `cert_expiring` (the certificate of the mail registration, at 30 and 7 days and once ended) in P2; `new_version`, `published`, `needs_info`, `blocked`, `promoted`, `winget_pushed` arrive with the automations that raise them (P5, P6). One message per (channel, event, automation, key), the key being a day, a version or a certificate's end; a channel that fails is tried again the next time. A change to the channels is always announced (`settings_changed`) on the channels that were on before it, whatever their events; `NOTIFY_ALLOWED_DOMAINS` bounds the mail recipients.
- Channels:
  - `smtp`: STARTTLS (default) or TLS, never in clear text; no sign-in (a relay), a password, or XOAUTH2 with the mail registration (`SMTP.SendAsApp`, Exchange service principal, one mailbox);
  - `teams`: Workflows webhook, `message` envelope with an Adaptive Card 1.4 of `RichTextBlock` / `TextRun` (no Markdown from a manifest);
  - `graph_mail`: `sendMail` from one mailbox, with the mail registration and `Mail.Send` granted through Exchange RBAC for Applications. **Changed from this design:** no delegated `Mail.Send` from the signed-in administrator's mailbox. Most alerts are raised while nobody is signed in, and granting `Mail.Send` on the sign-in registration would let the tool send mail as every administrator;
  - `webhook`: JSON, `X-IAFD-Signature` = HMAC-SHA256 of `<X-IAFD-Timestamp>.<body>`.
- `config/alerts.json` holds channels, events, recipients, the language of the messages, fingerprints of what was sent and the last result per channel; never a credential. Credentials are read from `X` or `X_FILE` at each use.
- The *mail registration* (`MAIL_APP_CLIENT_ID`, `MAIL_APP_CERT_FILE`) is a registration of its own with a certificate and no Intune right, shared by SMTP and Graph mail. It is not the app-only identity of P3, which acts in Intune.

### Permissions

- The **Automations** page needs only the base permission (`DeviceManagementApps.ReadWrite.All`, without which nobody signs in), so it adds no entry to `config.FEATURE_PERMISSIONS`. Each automation is gated by the feature of what it does (`device_inventory` for the removal check, `updates` for the update check, `windows_build`…), shown as *Locked* like a section. Changing an automation or the daily settings also needs `intunerole.require_intune_role`.
- No feature `notify_mail`: mail goes through the mail registration, not through the signed-in administrator (see *Notifications*).
- Groups in the rollout editor use the existing `group_picker` feature; winget device groups the existing `device_groups` feature.
- App-only: the same names as *Application* permissions, read from the `roles` claim.

### API

| Route | Purpose |
|---|---|
| `GET /api/automations` | every automation with state, last and next run |
| `GET /api/automations/{id}` · `PUT` · `DELETE` | one automation; settings; forget it (the Intune app stays) |
| `POST /api/automations/{id}/run` | run now with the caller's session |
| `GET /api/automations/runs` | history |
| `PUT /api/automations/settings` | daily time, time zone, defaults, suspend app-only |
| `GET /api/sources/search?q=` | winget catalogue search |
| `POST /api/automations/win32` | create from a source (returns a job) |
| `GET /api/alerts` · `PUT` · `POST /api/alerts/{channel}/test` | channels and events; test send |
| `GET /api/winget/apps` · `POST /api/winget/apps` | winget apps of the tool; deploy a package |

Every route checks the session, the feature, `X-IAFD`, and validates identifiers before they reach Graph or a URL.

### Interface

Guided by the ui-ux-pro-max skill, within the existing design system. Its design-system proposal (dark-only, Fira fonts from Google Fonts) is not taken: the tool has both themes, uses system fonts, and its CSP forbids outside fonts. Its UX rules are:

- **Search as you type** (2 characters, 250 ms pause), a *no results* state that suggests GitHub or a direct link, never a blank list.
- **Empty states with an action** (no automation yet → *New automated application*).
- **Status in words and icon**, never colour alone: *OK*, *Waiting for a sign-in*, *Missing information*, *Blocked*, *Error*, *Off*.
- **Missing fields marked as required, with the error under the field**, an error summary at the top linking to each, `aria-live` for the result of a run.
- **Visible progress** for anything over 300 ms; buttons disabled while busy, then a success or error state.
- **Confirmation** before irreversible or wide actions: first publication, enabling app-only on an automation, **Run now** when it would publish.
- Tables become labelled cards under 640 px, as elsewhere; controls 40 px (44 px on touch).

Screens:

- **Automations** (`#/automations`, sixth tab): daily time and next pass; preferred languages; app-only state (*off*, *on*, *suspended*); groups *Applications*, *winget*, *Maintenance* (the three existing checks); per row: name, kind, status, last and next run, on/off; primary action **New automated application**.
- **Automation** (`#/automations/<id>`): source and pinned signer and host; current and pending versions with what is missing; rollout (`stageEditor`, promotion delay and thresholds); guards; execution mode; events notified; history; **Run now**, **Pause**, **Forget**.
- **New automated application** (`#/work`): search (winget / GitHub / link) → release card (version, publisher, installer type, release date, SHA-256; the channel, and the language chosen from the preferred languages, each changeable when winget has others) → missing fields only, the prefilled ones folded under *n fields filled in* → confirm.
- **Notifications** (`#/automations/alerts`): each channel *configured / not configured* from the environment, events, recipients, **Send a test**.
- **winget catalogue** and **winget apps** (sub-tabs of Updates, `#/updates/catalog`, `#/updates/apps`); badge in the inventory.

## Delivery

One draft pull request per phase, in this order; later phases are planned in detail when they start.

1. **P1 — engine and page:** `actor.py`, `scheduler.py`, `automations.py`, `automationsweb.py`, `AutomationStore`, `static/automations.js`; the three checks as automations, `last_done` persisted.
2. **P2 — notifications** and **P4 — sources** (no interface), in either order.
3. **P5 — automated Win32 applications:** `publishflow.py` extracted first, then `automation_win32.py`, `promotion.py`, `appmodel.missing_fields`, the interface.
4. **P6 — winget:** `Install-WingetPackage.ps1` and its Pester tests, `wingetapp.py`, `winget_auto`, catalogue, apps page, badge.
5. **P3 — app-only mode**, then SECURITY.md, READMEs and CLAUDE.md rewritten.
6. **P7 — interface review** with ui-ux-pro-max on every screen; screenshots redone in both languages.
7. **P8 — security audit** (Cloudflare security-audit skill, run 2, prior run as input; reports kept outside the repository).

Each phase: tests first; `fake_intune.py` extended (per-device `deviceStatuses`, `sendMail`, app-only token path, winget-app marker); a new `tests/fake_sources.py` (CDN with a small SQLite index built in the test, manifest YAML, GitHub JSON); injected clocks; both locale files; both READMEs.

## Facts checked while writing (to be checked again by the builder)

- winget pre-indexed source V2 is `source2.msix`; `Public/index.db` tables `packages` (`id`, `name`, `moniker`, `latest_version`, `arp_min_version`, `arp_max_version`, `hash`); names, publishers, product codes, upgrade codes and package family names in tables of `<value>, package` (`norm_names2`, `norm_publishers2`, `productcodes2`, `upgradecodes2`, `pfns2`), tags and commands through `_map` link tables. Checked on the published catalog on 2026-12-04: schema 2.1, 16 661 packages, a 4 MB package holding a 9 MB database; normalised names and publishers keep letters and digits only, with the architecture added (`7zip(X64)`) — [winget-cli#6433](https://github.com/microsoft/winget-cli/issues/6433), [PackagesTable.h](https://raw.githubusercontent.com/microsoft/winget-cli/master/src/AppInstallerRepositoryCore/Microsoft/Schema/2_0/PackagesTable.h).
- `versionData.mszyml` is MSZIP-compressed (Windows Compression API) — [PackageVersionDataManifest.cpp](https://github.com/microsoft/winget-cli/blob/master/src/AppInstallerCommonCore/PackageVersionDataManifest.cpp); manifests are read from GitHub instead.
- Installer manifest fields and inheritance — [schema 1.10](https://github.com/microsoft/winget-cli/blob/master/schemas/JSON/manifests/v1.10.0/manifest.installer.1.10.0.json); example [7zip.7zip.installer.yaml](https://raw.githubusercontent.com/microsoft/winget-pkgs/master/manifests/7/7zip/7zip/24.09/7zip.7zip.installer.yaml).
- `winGetApp.packageIdentifier` is a Microsoft Store id — [winGetApp (beta)](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-wingetapp?view=graph-rest-beta).
- `mobileAppInstallSummary` is deprecated; `deviceStatuses` lists `installState` per device — [installSummary](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-mobileappinstallsummary?view=graph-rest-beta), [deviceStatuses](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileappinstallstatus-list?view=graph-rest-beta).
- SMTP AUTH with OAuth client credentials (`SMTP.SendAsApp`, Exchange service principal, mailbox permission) — [Exchange docs](https://learn.microsoft.com/en-us/exchange/client-developer/legacy-protocols/how-to-authenticate-an-imap-pop-smtp-application-by-using-oauth); Graph `Mail.Send` scoped with [RBAC for Applications](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac).
- Office 365 connectors in Teams are retired; Workflows webhooks take Adaptive Cards — [announcement](https://devblogs.microsoft.com/microsoft365dev/retirement-of-office-365-connectors-within-microsoft-teams/).
- Licences: [Winget-AutoUpdate](https://github.com/Romanitho/Winget-AutoUpdate) MIT, [Evergreen](https://github.com/EUCPilots/evergreen-module) MIT, [WinTuner](https://github.com/svrooij/WinTuner) GPL-3.0.
- [`signify`](https://pypi.org/project/signify/) (MIT) verifies PE and MSI Authenticode; its `oscrypto` dependency has an OpenSSL 3 detection issue ([oscrypto#78](https://github.com/wbond/oscrypto/issues/78)).

## Left to the builder

- Whether `signify` works in the image; otherwise the `cryptography` fallback.
- ~~The size of `source2.msix` and of its `index.db` today, to set the caps.~~ 4 MB and 9 MB on 2026-12-04; the caps are 64 MB and 256 MB.
- How `deviceStatuses` reads for an app assigned to a group with no device yet (promotion must not count "nothing failed" as success: `min_installed` guards it).
- The Adaptive Card version Workflows accepts.

## What only a real tenant can settle

- **App-only:** publishing, assigning and promoting with Application `DeviceManagementApps.ReadWrite.All` and a certificate; whether scope tags apply to an app-only token; what the Intune audit log shows; Multi Admin Approval with app-only; creating device groups with `Group.Create`.
- **`deviceStatuses`:** how long after an install it shows the device, and how failures read.
- **`Install-WingetPackage.ps1` as SYSTEM under the Intune agent:** a new package, `--scope machine`, the agreements, uninstall, run time.
- **Detection:** a PATCH of the detection target without new content; registry detection built from `AppsAndFeaturesEntries` (WOW6432Node, per-user hive).
- **Mail:** SMTP XOAUTH2 (service principal, mailbox permission, SMTP AUTH allowed on the mailbox); Graph `Mail.Send` scoped by RBAC once the Entra grant is removed.
- **Teams Workflows:** whether it takes the Adaptive Card envelope as sent.
- **Signer pinning:** how often a vendor's renewed certificate blocks a version.
