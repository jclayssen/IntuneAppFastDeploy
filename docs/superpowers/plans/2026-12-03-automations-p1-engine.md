# Automations, P1: the engine and the Automations page — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An automation store, a daily scheduler and an **Automations** tab that lists every automation with its state and settings. The three existing sign-in checks (end of removal rules, end of update rules, Windows build raise) become the first automations, with the same behaviour. Later phases (sources, Win32 automations, winget, notifications, app-only) plug into this engine.

**Architecture:** `actor.py` (who acts), `automations.py` (registry of kinds and their state), `scheduler.py` (one daemon thread started by the FastAPI `lifespan`), `AutomationStore` in `store.py` (`config/automations.json`), routes in `automationsweb.py` (registered like `windowsbuildweb.register`), the page in `static/automations.js`. `DailyCheck` keeps its gate but reads and writes `last_done` through the store and records each run.

**Tech Stack:** Python 3 / FastAPI, pytest, ruff; vanilla JS modules; Playwright (screenshots).

**Spec:** `docs/superpowers/specs/2026-12-03-automations-design.md`.

## Global Constraints

- Code, comments, commits in English; every shown string in `src/iafd/locales/en.json` **and** `fr.json` under the new prefix `auto` (added to `tests/test_locales.py` `PREFIXES`). The existing `notify` prefix is Intune's end-user notifications: later phases use `alerts` for the tool's own notifications.
- Still delegated only in P1: the scheduler makes **no Graph call** and borrows no session. What needs Intune runs at sign-in (as today) or from **Run now** with the caller's session.
- `web.py` and `app.js` get hook lines only; files under 800 lines.
- Time zones through `zoneinfo`; add the `tzdata` package (Windows has no system database, and the slim image may not carry one).
- The scheduler lock works on Linux (`fcntl.flock`) and Windows (`msvcrt.locking`), so local tests run on the maintainer's machine.

## Review Focus

1. A container restart no longer re-runs a check done less than 24 hours ago (`last_done` persisted). → Task 3, `test_a_check_done_before_a_restart_is_not_run_again`.
2. A disabled automation never starts, at sign-in or from the timer; **Run now** on it is refused. → Tasks 3 and 5, `test_a_disabled_check_does_not_start_at_sign_in`, `test_run_now_refuses_a_disabled_automation`.
3. **Run now** starts the check with the caller's session even inside the 24 hours, never two at once, and never for someone missing the automation's feature. → Task 5.
4. Changing an automation or the daily settings proves an Intune role first and refuses a bad time or time zone. → Task 5, `test_settings_need_an_intune_role`, `test_a_bad_time_zone_is_refused`.
5. Two schedulers on one `config` folder: the second stays passive. → Task 4, `test_a_second_scheduler_on_the_same_folder_stays_passive`.
6. A broken `automations.json` is backed up and read as empty, never crashes the sign-in. → Task 1.

---

### Task 1: `AutomationStore`

**Files:** Modify `src/iafd/store.py`; Create `tests/test_automation_store.py`; Modify `tests/test_store.py` (`every_store` and the file-name list gain `automations`).

**Interfaces:**
- `AutomationStore(config_dir)` on `config/automations.json`, shape as in the spec (`version`, `settings`, `automations`, `runs`).
- `settings() -> dict` (defaults `daily_at="06:40"`, `tz="Europe/Paris"`), `update_settings(changes, by, at) -> dict` (validated: `HH:MM`, a key of `zoneinfo.available_timezones()`).
- `get(id) -> dict | None`, `all() -> dict`, `save(id, record)`, `set_enabled(id, enabled, by, at)`.
- `last_done(id) -> float | None`, `mark_done(id, at: float)`.
- `record_run(entry)` (newest first, capped at `HISTORY_LIMIT`), `runs(limit) -> list`.

- [ ] Failing tests: defaults on a missing file; round-trip; validation of settings (`25:00`, `Mars/Olympus` refused with `error.automation_bad_setting`); history cap; a file that is not JSON raises `error.config_unreadable`; entries of the wrong shape are dropped and the file backed up (`_back_up`); writes go through `_write_json`.
- [ ] Implement with `_load_json` / `_read_json` / `_write_json`, one `threading.Lock`.
- [ ] `uv run pytest tests/test_automation_store.py tests/test_store.py -q` passes; commit `feat: a store for automations`.

### Task 2: `Actor`

**Files:** Create `src/iafd/actor.py`, `tests/test_actor.py`.

**Interfaces:** frozen dataclass `Actor(kind: "delegated" | "app", login: str, owner: str, permissions: frozenset[str], token: Callable[[], str])`; `Actor.of_session(session, token)`; `actor.label()` → `"delegated:<login>"` or `"app:<id>"` for the run history.

- [ ] Failing tests: built from a `Session`, it carries the session's login and permissions and calls the given token function; `label()`.
- [ ] Implement; commit `feat: the identity an automation acts as`.

### Task 3: `DailyCheck` with a persisted gate and run history

**Files:** Modify `src/iafd/dailycheck.py`, `removalsweep.py`, `updatesweep.py`, `windowsbuildcheck.py` (constructor wiring only); Modify `tests/test_dailycheck.py`.

**Interfaces:**
- `DailyCheck.__init__(…, automation_id: str, store: AutomationStore | None = None)`. With a store: `last_done` read from `store.last_done(id)` and written by `store.mark_done`; `enabled` read from `store.get(id)` (absent = enabled); every check ends with `store.record_run({"automation", "actor", "started", "ended", "result": "done|incomplete|error", "detail"})`.
- `DailyCheck.run_now(session) -> bool`: same as `on_sign_in` without the 24-hour gate; still one at a time and only with the feature's permissions.
- Without a store (existing tests), behaviour is exactly today's.

- [ ] Failing tests: `test_a_check_done_before_a_restart_is_not_run_again`, `test_a_disabled_check_does_not_start_at_sign_in`, `test_each_check_is_recorded_with_who_started_it`, `test_run_now_ignores_the_daily_gate_but_not_a_running_check`, `test_run_now_needs_the_feature`. Existing `test_dailycheck.py`, `test_removal_sweep.py`, `test_update_sweep.py`, `test_windowsbuild_check.py` stay green.
- [ ] Implement; commit `feat: remember when each daily check last ran, across restarts`.

### Task 4: Registry and scheduler

**Files:** Create `src/iafd/automations.py`, `src/iafd/scheduler.py`, `tests/test_automations.py`, `tests/test_scheduler.py`; Modify `pyproject.toml` / `uv.lock` (`tzdata`).

**Interfaces:**
- `automations.Kind(id, label_key, feature, check: DailyCheck | None, settings_route: str | None)`; `Registry.register(kind)`, `Registry.describe(store, permissions, now) -> list[dict]` with `id`, `kind`, `label_key`, `enabled`, `locked` (feature missing for this person), `status` (`ok`, `waiting` — due and waiting for a sign-in, `running`, `error`, `disabled`), `last_run`, `last_done`, `next_run`, `settings_route` (the Windows build automation links to its existing settings).
- `Registry.on_sign_in(session)`: calls each enabled check's `on_sign_in` in its own try/except (replaces the three blocks of `callback`).
- `scheduler.Scheduler(store, registry, clock, start, lock_path)`: `start()` / `close()`; wakes every 60 s; at `daily_at` in `tz`, once per local day, runs `registry.daily_pass(now)`. In P1 the pass only marks checks that are due as `waiting` and records `{"actor": "timer", "result": "waiting"}`; later phases add token-free work. Holds `config/.scheduler.lock` (non-blocking `flock` / `msvcrt.locking`); without it, it stays passive and says so in `describe`.

- [ ] Failing tests (clock injected, `start` runs inline): the pass runs once per local day at the set time, also across a DST change; a time zone change takes effect the next day; a second scheduler on the same folder stays passive; `close()` stops the thread; `describe` shows `locked` for a person missing the feature and `waiting` for a due check.
- [ ] Implement; commit `feat: a daily scheduler and the registry of automations`.

### Task 5: Routes — `automationsweb.py`

**Files:** Create `src/iafd/automationsweb.py`, `tests/test_automations_web.py`; Modify `src/iafd/web.py` (create the store and registry; `lifespan` starts and closes the scheduler; `callback` calls `registry.on_sign_in`; `automationsweb.register(app, current, allowed, …)`), `tests/demo.py` (a store with a few runs).

**Routes:**
- `GET /api/automations` → `{"settings", "scheduler": {"active", "next_pass"}, "automations": [...]}`.
- `GET /api/automations/runs?limit=` → history.
- `PUT /api/automations/settings` → `daily_at`, `tz`; Intune role proof (`require_intune_role`); `X-IAFD`.
- `PUT /api/automations/{id}` → `{"enabled": bool}`; id validated against the registry (404 `error.automation_not_found`); Intune role proof.
- `POST /api/automations/{id}/run` → `run_now` with the caller's session; 409 `error.automation_running`, 409 `error.automation_disabled`, 403 from `allowed` when the feature is missing.

- [ ] Failing tests with the demo `TestClient`: list; run now (started, running, disabled, missing feature); settings need a role (`no_intune_role` switch of `fake_intune.py`) and refuse bad values; an unknown id is 404; the CSRF header is required; `test_every_route_of_a_locked_section_is_refused_including_the_ones_added_later` still passes.
- [ ] Implement; commit `feat: routes to list, configure and run the automations`.

### Task 6: The Automations page

**Files:** Create `src/iafd/static/automations.js`; Modify `src/iafd/static/app.js` (import, `#/automations` in `openRoute`, a sixth tab in `drawNav`), `style.css` (`[data-section="automations"]` accent, status chips with icon + text), locales (`auto.*`, `nav.automations`, `error.automation_*`).

**Screen** (spec, *Interface*): daily time and time zone with **Save**; scheduler state and next pass; groups *Applications* and *winget* (empty states pointing at later phases are **not** shown in P1: only the *Maintenance* group with the three checks); per row: name, status (icon + words), last run, next run, on/off switch (`role="switch"`, `aria-checked`), **Run now**, a link to the Windows build settings for that automation; the history below (`table`, cards under 640 px). `aria-live="polite"` on the result of **Run now** and of a save; buttons busy while their request runs.

- [ ] Run the demo (`uv run python -m tests.demo`), open `#/automations` in the browser preview, check both themes, 375 / 768 / 1440 px, keyboard only (tab order, visible focus, the switch toggles with Space).
- [ ] Commit `feat: an Automations tab that lists every automation`.

### Task 7: Documentation and screenshots

**Files:** `README.md`, `README.fr.md` (an *Automations* section: what the page shows, the daily time, that nothing touches Intune while nobody signs in in this version; `config/automations.json` in the list of local files), `CLAUDE.md` (layout rows, `automations.json` in the list of `./config` files), `docs/screenshots/make.js` (scene `31-automations`), screenshots en and fr.

- [ ] Write both READMEs in step; regenerate the screenshots (restart the demo before each language).
- [ ] Commit `docs: the Automations tab`.

### Task 8: Review and pull request

- [ ] `uv run pytest -q`, `uv run ruff check . && uv run ruff format --check .`.
- [ ] `code-reviewer` then `security-reviewer` agents on the diff; fix CRITICAL and HIGH.
- [ ] Draft PR: what was tested; separately, not verified (nothing new calls Graph; the sign-in checks are unchanged and still untested on a real tenant where CLAUDE.md says so).
