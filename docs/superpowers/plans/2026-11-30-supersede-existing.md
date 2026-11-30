# Supersede the app already in Intune — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When a new app is analysed, find the Intune app of the same software (newest of its chain, older version) and open the review screen as an update that supersedes it, with a way back to a separate app.

**Architecture:** A new pure module `sameapp.py` decides whether an Intune app is the same software and sorts the matches; one function there reads Intune (`Graph.win32_apps`, `Graph.relationships`). `web.py` calls it at the end of an analysis started without `app_id`, switches the job to the chosen app, and exposes `POST /api/jobs/{id}/existing` to change that choice. The review screen in `app.js` shows a banner / select and re-renders from the job returned. Publishing is unchanged (`new` / `supersede` / `inplace`).

**Tech Stack:** Python 3 / FastAPI, httpx, pytest; vanilla JS; `tests/fake_intune.py`.

**Spec:** `docs/superpowers/specs/2026-11-30-supersede-existing-design.md`

## Global Constraints

- Every string shown to a person lives in `src/iafd/locales/en.json` and `fr.json`, same keys; server errors carry `error.…` keys.
- `appmodel.py`, `web.py`, `app.js` are over 800 lines: logic goes in `src/iafd/sameapp.py`; the big files get helpers/hooks only.
- Nothing changes in Intune before **Publish**. A failing lookup never blocks a new app.
- Graph calls checked against the Microsoft Graph beta reference; nothing here is verified on a real tenant — say so in the pull request.
- Code, comments and commits in English; `uv run ruff check . && uv run ruff format .` clean.

## Review Focus

- An EXE named `7-Zip` and an MSI named `7-Zip 24.08 (x64 edition)` are *not* matched (names differ once versions are removed): no false switch between x64/x86 or EXE/MSI apps.
- The digit inside a name (`7-Zip`, `Notepad++ 8`) is never stripped: only dotted versions are.
- Two clicks on "separate app" and "Publish" racing: the switch route refuses while the job is publishing (409), and publish refuses while a switch runs.
- A job started from **Update** (with `app_id`) has no match data: the switch route refuses it.
- An Intune app that is newer than the installer, or equal, is never preselected.

---

### Task 1: Matching rules (pure)

**Files:**
- Create: `src/iafd/sameapp.py`
- Modify: `src/iafd/appmodel.py` (extract `default_name`, used by `propose_form`)
- Test: `tests/test_sameapp.py`

**Interfaces:**
- Produces:
  - `appmodel.default_name(analysis: dict) -> str` — product name, else file name without extension (what `propose_form` already proposes for a new app).
  - `sameapp.software_key(name: str) -> str` — casefolded name without dotted version numbers (optional `v` prefix), spaces collapsed.
  - `sameapp.compare_versions(a: str, b: str) -> int | None` — `-1/0/1`; parts split on `.`, each must be all digits (compared as integers), trailing zero parts ignored; `None` when either side is empty or has a non-digit part.
  - `sameapp.same_software(app: dict, analysis: dict) -> bool`

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("name, key", [
    ("7-Zip 24.08 (x64 edition)", "7-zip (x64 edition)"),
    ("7-Zip", "7-zip"),
    ("VLC media player 3.0.20", "vlc media player"),
    ("App v2.1", "app"),
    ("Notepad++", "notepad++"),
])
def test_software_key_drops_dotted_versions_only(name, key): ...

@pytest.mark.parametrize("a, b, result", [
    ("24.08.00.0", "23.01.00.0", 1), ("24.08", "24.08.00.0", 0), ("26.06", "26.10", -1),
    ("1.10", "1.9", 1), ("", "1.0", None), ("8.7.0-beta", "8.7.0", None),
])
def test_compare_versions(a, b, result): ...

def test_same_upgrade_code_matches_whatever_the_name():
    # analysis msi upgrade_code "{23170F69-40C1-2702-0000-000004000000}",
    # app msiInformation.upgradeCode "23170f69-40c1-2702-0000-000004000000", other name -> True
def test_different_upgrade_codes_never_match(): ...   # same names, both codes set, differ -> False
def test_same_name_and_publisher_match(): ...         # "7-Zip 23.01 (x64 edition)" / "Igor Pavlov" vs product_name "7-Zip 24.08 (x64 edition)" -> True
def test_same_name_other_publisher_does_not_match(): ...
def test_a_missing_publisher_is_not_a_difference(): ...
def test_exe_and_msi_names_of_7zip_do_not_match(): ... # product_name "7-Zip" vs "7-Zip 24.08 (x64 edition)" -> False
def test_an_empty_name_matches_nothing(): ...
```

- [ ] **Step 2: Run them** — `uv run pytest tests/test_sameapp.py -v` → FAIL (`ModuleNotFoundError: iafd.sameapp`).

- [ ] **Step 3: Implement** `default_name`, then `software_key`, `compare_versions`, `same_software` in `sameapp.py`. Upgrade codes compared casefolded without braces. Rule: both codes present → equal codes decide alone; otherwise `software_key(app["displayName"]) == software_key(default_name(analysis))` (non-empty) and publishers equal casefolded/stripped when both are non-empty. Version regex: `(?<![\w.])v?\d+(?:\.\d+)+(?![\w.])`.

- [ ] **Step 4: Run** `uv run pytest tests/test_sameapp.py tests/test_appmodel.py -v` → PASS.

- [ ] **Step 5: Commit** — `feat: tell whether an Intune app is the same software as an installer`.

### Task 2: Lookup in Intune

**Files:**
- Modify: `src/iafd/graph.py` (`win32_apps`, `list_apps` built on it)
- Modify: `src/iafd/sameapp.py`
- Test: `tests/test_sameapp.py`

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - `Graph.win32_apps() -> list[dict]` — raw Win32 apps (same request as `list_apps` today).
  - `sameapp.find(graph: Graph, analysis: dict) -> dict` → `{"candidates": [summary], "already": [summary], "chosen": str | None}` (summaries from `appmodel.summarize`).
  - `sameapp.MAX_MATCHES = 10` (matches whose relationships are read; extras ignored).

- [ ] **Step 1: Write the failing tests** (Graph on `FakeIntune`, fixture as in `tests/test_publish.py`)

```python
def test_find_picks_the_newest_of_the_chain(intune, graph):
    # 7-Zip 22.01 superseded by 23.01 (relationships), analysis 7-Zip 24.08 MSI
    # -> candidates == [23.01 summary], already == [], chosen == 23.01 id
def test_find_lists_an_equal_or_newer_app_as_already_there(intune, graph): ...  # app 24.08 / 25.00 -> already, chosen None
def test_find_does_not_preselect_among_several(intune, graph): ...              # two heads -> 2 candidates, chosen None
def test_find_does_not_preselect_an_uncomparable_version(intune, graph): ...    # app displayVersion "" -> candidate, chosen None
def test_a_failing_list_gives_nothing(intune, graph):
    intune.refuse_app_list = True  # -> {"candidates": [], "already": [], "chosen": None}
```

- [ ] **Step 2: Run** → FAIL (`find` missing).

- [ ] **Step 3: Implement.** `superseded(relationships)` = any `SUPERSEDENCE` with `targetType == "parent"`. Version of an app: `appmodel.app_version`. `compare_versions(installer, app)` `None` or `> 0` → candidate, else already. `chosen` = the only candidate when its comparison was `> 0`. Catch `GraphError` and `httpx.HTTPError`, log a warning on `logging.getLogger("iafd.sameapp")`, return the empty result.

- [ ] **Step 4: Run** `uv run pytest tests/test_sameapp.py tests/test_web.py -v` → PASS (`list_apps` unchanged for callers).

- [ ] **Step 5: Check** the beta reference page "List win32LobApps" returns `msiInformation`; add it to the README list of Graph pages in Task 5 if new. **Commit** — `feat: find the Intune app a new installer should supersede`.

### Task 3: Switch the job on the server

**Files:**
- Modify: `src/iafd/web.py` (`start_analysis`, new helper, new route)
- Modify: `src/iafd/locales/en.json`, `fr.json` (`error.not_a_candidate`)
- Test: `tests/test_sameapp.py` (own `client` / `wait` helpers, as in `tests/test_web.py`)

**Interfaces:**
- Consumes: `sameapp.find`.
- Produces (job result, read by Task 4):
  - Jobs started **without** `app_id`: `result["match"] = {"candidates", "already", "chosen"}`; when `chosen`, `result["existing"]`, `result["form"]` (update form), `result["older"]`, `result["rollout"]` are those of that app, and `job.data["existing"]` is set.
  - `POST /api/jobs/{job_id}/existing` body `{"app_id": str | null}` → `job.public()`. `null` → new-app form, `existing` None, `older` [], `rollout` `store.get("")`, `match.chosen` None.
  - Errors: job not `ready` → 409 `error.job_not_ready`; no `match` in `job.data`, or `app_id` not among `match` candidate ids → 400 `error.not_a_candidate`.

- [ ] **Step 1: Write the failing tests** (use the real sample: `sample("7z.msi")`, 7-Zip 24.08; demo seeds 7-Zip 22.01 → 23.01)

```python
def test_a_new_version_supersedes_the_app_already_in_intune(client, sample):
    # upload without app_id -> ready; match.chosen == id of "7-Zip 23.01 (x64 edition)"
    # existing.version == "23.01.00.0"; form.display_name == "7-Zip 24.08 (x64 edition)"
    # publish {**form, mode: "supersede", rollout: "none"} -> done; /api/apps/<new>.older[0].id == chosen
def test_publishing_as_a_separate_app_leaves_the_current_one_alone(client, sample):
    # POST existing {app_id: None} -> existing None, match.chosen None
    # publish mode "new" -> done; new app has no older; 23.01 app has no newer
def test_only_a_found_app_can_be_chosen(client, sample):
    # Notepad++ id -> 400 error.not_a_candidate; job started with app_id -> 400 same code
def test_the_choice_cannot_change_while_publishing(client, sample): ...  # state publishing -> 409
def test_an_installer_older_than_intune_only_warns(client, sample):
    # 23.01 app displayVersion "25.00.00.0" -> chosen None, already == [that app], existing None
def test_a_failing_lookup_does_not_block_a_new_app(client, sample):
    # intune.refuse_app_list = True -> state ready, match candidates [], existing None
```

- [ ] **Step 2: Run** `uv run pytest tests/test_sameapp.py -v` → the web tests FAIL.

- [ ] **Step 3: Implement.** Extract from `start_analysis` a helper `load_review(graph, job, app_id: str | None) -> dict` that sets `job.data["existing"]` and returns `{"form", "existing", "older", "rollout"}` (today's code for both branches). Without `app_id`, run `sameapp.find`, then `load_review` with `chosen`; a `GraphError` while loading the chosen app falls back to `None` and `chosen` None. Keep `match` in `job.data` too (server copy used for validation). The route takes the job with `jobs.claim(job, "ready", "running")` and gives it back to `ready` in `finally`. Add `error.not_a_candidate` ("This application cannot be chosen here" / "Cette application ne peut pas être choisie ici").

- [ ] **Step 4: Run** `uv run pytest -q` → PASS; `uv run ruff check . && uv run ruff format .` clean.

- [ ] **Step 5: Commit** — `feat: open the review of a new version as an update of the app it supersedes`.

### Task 4: Review screen

**Files:**
- Modify: `src/iafd/static/app.js` (`showReview`, `replaceEditor`, one new `matchNotice` function)
- Modify: `src/iafd/locales/en.json`, `fr.json`
- Test: `tests/test_locales.py` (existing), browser check on the demo

**Interfaces:**
- Consumes: Task 3 job result and route.

- [ ] **Step 1: Add the texts** (both files, same keys):

| Key | en | fr |
|---|---|---|
| `match.found` | `{name} {version} is already in Intune: this version will supersede it.` | `{name} {version} est déjà dans Intune : cette version va la remplacer.` |
| `match.separate` | `Publish as a separate app` | `Publier comme application séparée` |
| `match.several` | `Several applications of this software are in Intune. Which one does this version supersede?` | `Plusieurs applications de ce logiciel sont dans Intune. Laquelle cette version remplace-t-elle ?` |
| `match.none` | `None: a separate app` | `Aucune : application séparée` |
| `match.use` | `Supersede it` | `La remplacer` |
| `match.already` | `Already in Intune at this version or a newer one: {names}` | `Déjà dans Intune dans cette version ou une plus récente : {names}` |

- [ ] **Step 2: Implement `matchNotice(job, onChange)`** returning `null` when `job.result.match` is absent or empty; a `.notice` (never a `.panel`, the screenshot script counts panels): with `existing` → `match.found` + a ghost button `match.separate` (`app_id: null`); else with candidates → `match.several` + select (`match.none` + `name version` per candidate) + button `match.use`; plus a `match.already` line when `already` is not empty. Buttons call `POST /api/jobs/${job.id}/existing` through `busy()`, errors with `errorBox`, then `onChange(updatedJob)`.

- [ ] **Step 3: Hook it in `showReview`:** place the notice right under the "detected" panel; `onChange` sets `pendingReplace` to the current `replace.value()` when that block is enabled, then calls `showReview(updatedJob, appId)`. `replaceEditor(seed, version)` takes `seed.below`, `seed.mode`, `seed.command` when present (defaults unchanged).

- [ ] **Step 4: Check** `uv run pytest tests/test_locales.py -q` → PASS. Run the demo (`uv run python -m tests.demo`), New application → link `https://www.7-zip.org/a/7z2408-x64.msi`: the review opens as an update of 7-Zip 23.01 with the banner; **Publish as a separate app** shows the new-app screen; from the inventory **Replace with a newer version** keeps its block ticked after the switch. Screenshot as proof.

- [ ] **Step 5: Commit** — `feat: show and change the app a new version supersedes on the review screen`.

### Task 5: Documentation

**Files:**
- Modify: `README.md`, `README.fr.md`

- [ ] **Step 1:** In "New application" (around `README.md:107` and `:232`) and in the inventory replacement section (`:478`), say: after the analysis the tool looks for an app of the same software in Intune (same MSI upgrade code, or same name without version numbers and same publisher), newest of its chain and older than the file; one found → the review opens as an update that supersedes it, with **Publish as a separate app**; several → pick one; same or newer version already there → a warning. Same text in French. Add any new Graph reference page from Task 2.
- [ ] **Step 2:** `node docs/screenshots/make.js en` only if a captured screen changed (expected: none — screenshot 08 uses the EXE, whose name does not match the MSI app).
- [ ] **Step 3: Commit** — `docs: a new version supersedes the app already in Intune`.
