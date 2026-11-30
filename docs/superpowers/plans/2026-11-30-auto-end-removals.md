# Ending Finished Removal Rules Automatically: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One-off removal rules whose software is gone from the devices they target end themselves at an administrator's sign-in, at most once a day, and every ended rule is kept in a visible history.

**Architecture:**
- A `RemovalSweeper` (new `src/iafd/removalsweep.py`) is started from `/auth/callback` in a daemon thread, with the signing-in administrator's delegated session.
- It decides with pure functions in `removal.py` and ends rules through the existing `publish.finish_removal`.
- `finish_removal` now writes a history entry kept by `RemovalStore` in `config/removals.json`.

**Tech Stack:** Python 3, FastAPI, httpx-based `Graph`, pytest with `tests/fake_intune.py`, vanilla JS UI, JSON locales.

**Spec:** `docs/superpowers/specs/2026-11-30-auto-end-removals-design.md`. Read it before any task.

## Global Constraints

- **Delegated access only.** No application permission, no secret, no token stored or logged.
- **Code, comments and commit messages in English.** Commits follow `type: description` and end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Python.** Type annotations on every signature. `uv run ruff check .` and `uv run ruff format --check .` must stay clean.
- **Texts.** Every text shown to a person is in both `src/iafd/locales/en.json` and `fr.json`, with the same keys; `tests/test_locales.py` enforces it.
- **Docs.** `README.md` and `README.fr.md` stay in step.
- **Graph calls.** Every Graph call is checked against the Microsoft Graph **beta** reference before it is relied on.
- **Values from the spec:**

  | Name | Value |
  |---|---|
  | `CHECK_INTERVAL` | `24 * 3600` s, between completed checks |
  | `MIN_RULE_AGE` | `24 * 3600` s |
  | `HISTORY_LIMIT` | `200` entries |
  | Logger | `iafd.removals` |

- **Log line,** at INFO, exactly:
  `removal rule <id> (<label>) ended automatically: gone from its devices; check started at the sign-in of <account>`
- **Finished states:** a rule counts as finished on its devices only when every status maps through `removal.STATES` to `removed` or `not_applicable`.

## Review Focus

1. **A device status without `deviceId`.** The real Graph may omit it. Expect "not finished", never "finished". Test in Task 2.
2. **`created_at` missing or malformed** in a hand-edited `removals.json`. Expect "not eligible" and no crash. Test in Task 2.
3. **A rule ended by hand while the check runs.** Expect one history line, not two, and no error. Test in Task 1 (`finish_removal` on a rule already gone from the store).
4. **An unexpected exception inside a check** (a `StoreError` or a bug). Expect it logged, `running` reset, `last_done` unchanged, and the next sign-in able to start a check. Test in Task 3.
5. **The sweeper raising inside `/auth/callback`.** Expect the sign-in to still succeed with a 302. Test in Task 3.

---

### Task 1: History of ended rules, and ending past the point of no return

**Files:**
- Modify: `src/iafd/store.py` (`RemovalStore`)
- Modify: `src/iafd/publish.py` (`finish_removal`, at about lines 372-389)
- Modify: `src/iafd/web.py` (`removals_list` at about line 585, `removals_finish` at about line 784)
- Modify: `tests/fake_intune.py`. Add switches `refuse_group_delete: bool = False` and `refuse_app_delete: bool = False`. When set, `DELETE /groups/{id}` or `DELETE /deviceAppManagement/mobileApps/{id}` answers 403 `{"error": {"code": "Forbidden", ...}}`. Task 3 uses the second one.
- Test: `tests/test_removals.py`

**Interfaces:**
- Produces:
  - `store.HISTORY_LIMIT = 200`.
  - `RemovalStore.ended() -> list[dict]`: newest first; `[]` when the file or the key is missing.
  - `RemovalStore.end(rule_id: str, entry: dict) -> bool`: under the lock, in one write, removes the rule and puts `entry` first in `ended`, capped at `HISTORY_LIMIT`. Returns `False` and writes nothing when the rule is no longer stored.
  - `publish.finish_removal(graph: Graph, store: RemovalStore, rule: dict, ended_by: str, automatic: bool) -> dict | None`: returns the history entry written, or `None` when the rule was already gone from the store.
  - History entry keys:
    - `id`, `label`, `names` (from `rule["config"]["names"]`);
    - `created_at`, `created_by`;
    - `ended_at`: UTC, `%Y-%m-%dT%H:%M:%SZ` like `created_at`;
    - `ended_by`, `automatic`;
    - `app_already_gone: bool`;
    - `group_left: str`, empty when none.
  - `GET /api/removals` returns `{"rules": [...], "ended": [...]}`. `POST /api/removals/{id}/finish` still answers `{"ok": True}`.
- Behaviour of `finish_removal`:
  - On-demand rules (`mechanism == "remediation"`): no Graph call.
  - `assign(app_id, [])`, then `delete_app`. A 404 on either sets `app_already_gone` and skips the rest of the app part. Any other `GraphError` there propagates, and nothing local changes.
  - Then, if `rule.get("device_group")`, `delete_group`. A 404 is ignored. Any other `GraphError` sets `group_left` to the group's `name` (or its `id`) and logs a WARNING on `iafd.removals`. It never raises.
  - Finally, `store.end(...)`.

- [ ] **Step 1: Write the failing tests** in `tests/test_removals.py`. Reuse the `client`/`wait` helpers and the creation call of `test_removal_from_creation_to_the_end`, and the device-picking creation of `test_devices_can_be_picked_when_the_removal_is_created` for a rule with a group.

```python
def test_ending_a_rule_by_hand_is_kept_in_the_history(client): ...
    # after POST /finish: body == {"ok": True}; GET /api/removals -> rules == []
    entry = client.get("/api/removals").json()["ended"][0]
    assert entry["id"] == rule_id and entry["names"] == [name]
    assert entry["automatic"] is False and entry["ended_by"] == "admin@example.test"
    assert entry["ended_at"].endswith("Z") and entry["group_left"] == "" and entry["app_already_gone"] is False

def test_a_group_that_cannot_be_deleted_does_not_keep_the_rule(...): ...
    # build(group_picker=True); rule with picked devices; intune.refuse_group_delete = True
    assert rule_id not in intune.apps
    assert ended[0]["group_left"] == rule["device_group"]["name"]
    assert client.get(f"/api/removals/{rule_id}").status_code == 404

def test_an_application_deleted_in_the_portal_ends_the_rule_and_says_so(client): ...
    # del intune.apps[rule_id]; POST /finish -> ok
    assert ended[0]["app_already_gone"] is True

def test_ending_a_rule_already_ended_writes_nothing_more(tmp_path): ...
    # RemovalStore(tmp_path); save rule; end it once; publish.finish_removal(graph_stub, store, rule, "x", True) is None
    assert len(store.ended()) == 1

def test_the_history_is_newest_first_and_capped(tmp_path): ...
    # 205 save+end pairs -> len(store.ended()) == 200 and store.ended()[0]["id"] == last id

def test_a_removals_file_without_history_still_reads(tmp_path): ...
    # write {"rules": {}} -> RemovalStore(tmp_path).ended() == []
```

For `graph_stub` in the store-level test, use a `Graph` on the fake (`Graph("t", BASE, transport=FakeIntune().transport(), sleep=lambda _: None)`). A deleted app answers 404 there, so the call reaches `store.end`.

- [ ] **Step 2: Run them and check they fail.** Run `uv run pytest tests/test_removals.py -k "history or ended or cannot_be_deleted or deleted_in_the_portal" -v`. Expected: FAIL (missing `ended` key, `ended()`, new signature).
- [ ] **Step 3: Implement** `HISTORY_LIMIT`, `RemovalStore.ended`, `RemovalStore.end`, the new `finish_removal`, and the two web changes. `removals_finish` passes `session.login` and `automatic=False`.
- [ ] **Step 4: Run the tests and check they pass.** Run `uv run pytest tests/test_removals.py -v`. Expected: all PASS, including the existing `test_removal_from_creation_to_the_end`.
- [ ] **Step 5: Commit.** Message: `feat: keep a history of ended removal rules`.

---

### Task 2: Deciding whether a rule is finished

**Files:**
- Modify: `src/iafd/removal.py`, next to `STATES` and `status_rows`.
- Modify: `tests/fake_intune.py`. `_device_statuses` adds `"deviceId": device_id` to each row.
- Test: `tests/test_removals.py`

**Interfaces:**
- Produces:
  - `removal.MIN_RULE_AGE = 24 * 3600`.
  - `removal.auto_end_eligible(rule: dict, now: float) -> bool`. It is True only when:
    - `rule.get("permanent") is False`;
    - `rule.get("mechanism") != "remediation"`;
    - `created_at` parses as `%Y-%m-%dT%H:%M:%SZ` in UTC and is at least `MIN_RULE_AGE` before `now`.
  - `removal.finished_on_devices(statuses: list[dict], with_software: set[str]) -> bool`. It is True only when:
    - `statuses` is not empty;
    - every status has a non-empty `deviceId`;
    - `STATES.get(installState, "unknown")` is `removed` or `not_applicable` for every status;
    - no status's `deviceId` is in `with_software`.

- [ ] **Step 1: Check the Graph reference.** Confirm `deviceId` is a property of `mobileAppInstallStatus` on the Microsoft Graph beta reference page. If the page of `deviceStatuses` is not yet in the README's *Microsoft Graph reference* list (Development section, EN and FR), add it.
- [ ] **Step 2: Write the failing tests.**

```python
@pytest.mark.parametrize(("states", "with_software", "expected"), [
    (["notInstalled", "notInstalled"], set(), True),
    (["notInstalled", "notApplicable"], set(), True),
    ([], set(), False),
    (["notInstalled", "installed"], set(), False),        # pending
    (["notInstalled", "uninstallFailed"], set(), False),
    (["notInstalled", "somethingNew"], set(), False),     # unknown
    (["notInstalled"], {"dev-0"}, False),                 # a listed device still has it
    (["notInstalled"], {"elsewhere"}, True),              # software outside the targets
])
def test_a_rule_is_finished_only_when_its_listed_devices_are(states, with_software, expected):
    statuses = [{"deviceId": f"dev-{n}", "installState": s} for n, s in enumerate(states)]
    assert removal.finished_on_devices(statuses, with_software) is expected

def test_a_status_without_device_id_is_not_finished():
    assert removal.finished_on_devices([{"installState": "notInstalled"}], set()) is False

@pytest.mark.parametrize(("rule", "hours", "expected"), [
    ({"permanent": False}, 25, True),
    ({"permanent": False}, 23, False),
    ({"permanent": True}, 25, False),
    ({"permanent": False, "mechanism": "remediation"}, 25, False),
])
def test_only_one_off_rules_a_day_old_can_end_by_themselves(rule, hours, expected): ...
    # created_at = now - hours*3600, formatted "%Y-%m-%dT%H:%M:%SZ"

@pytest.mark.parametrize("created_at", [None, "", "yesterday", "2026-13-40T99:00:00Z"])
def test_a_rule_with_a_bad_creation_date_is_not_eligible(created_at): ...
    assert removal.auto_end_eligible({"permanent": False, "created_at": created_at}, time.time()) is False
```

- [ ] **Step 3: Run them and check they fail.** Run `uv run pytest tests/test_removals.py -k "finished or eligible or one_off" -v`. Expected: FAIL (`AttributeError`).
- [ ] **Step 4: Implement** `MIN_RULE_AGE`, `auto_end_eligible`, `finished_on_devices`, and the `deviceId` of the fake.
- [ ] **Step 5: Run the whole suite and check it passes.** Run `uv run pytest -q`. Expected: all pass. The fake change must not break `status_rows` tests.
- [ ] **Step 6: Commit.** Message: `feat: decide when a one-off removal rule is finished on its devices`.

---

### Task 3: The sweeper, started at sign-in

**Files:**
- Create: `src/iafd/removalsweep.py`
- Modify: `src/iafd/publish.py`. Add `removal_devices`.
- Modify: `src/iafd/web.py`:
  - move `DEVICE_SCAN_LIMIT` to module level;
  - `load_detected` records completeness;
  - `config_devices` delegates to `publish.removal_devices`;
  - build the sweeper and expose it as `app.state.removal_sweeper`;
  - hook `/auth/callback`.
- Modify: `tests/demo.py`. `DemoAuth.finish_login(self, query, browser=None)` returns its session, and `build` sets `app.state.demo_auth`.
- Modify: `tests/fake_intune.py`. Add switch `detected_list_empty: bool = False`; when set, `GET /detectedApps` answers `{"value": []}`.
- Test: `tests/test_removal_sweep.py` (new).

**Interfaces:**
- Consumes:
  - Task 1: `publish.finish_removal(graph, store, rule, ended_by, automatic) -> dict | None`, `RemovalStore.get`, `RemovalStore.all`.
  - Task 2: `removal.auto_end_eligible`, `removal.finished_on_devices`.
- Produces:
  - `publish.removal_devices(graph: Graph, groups: list[dict], owners: dict | None, config: dict) -> dict[str, dict]`: the body of today's `web.config_devices`, unchanged in behaviour. Its result is keyed by managed device id.
  - In `removalsweep.py`:
    - `CHECK_INTERVAL = 24 * 3600`.
    - `@dataclass(frozen=True) class Inventory: groups: list[dict]; owners: dict | None; complete: bool`.
    - `@dataclass(frozen=True) class SweepResult: completed: bool; ended: list[dict]`.
    - `class RemovalSweeper(removals: RemovalStore, make_graph: Callable[[Session], Graph], read_inventory: Callable[[Session], Inventory])`. Its attributes are public so tests can replace them:
      - `clock: Callable[[], float] = time.time`;
      - `start: Callable[[Callable[[], None]], None]`, a daemon `threading.Thread` named `iafd-removal-sweep` by default;
      - `running: bool`;
      - `last_done: float | None`.
    - `RemovalSweeper.on_sign_in(session: Session) -> bool`: True when it started a check.
    - `RemovalSweeper.run(session: Session) -> SweepResult`: one check, synchronous.
  - Web:
    - `session.data["detected_complete"]`: `False` only when the device-by-device fallback found more managed devices than `DEVICE_SCAN_LIMIT`.
    - `read_inventory(session)` calls `cached(session, "detected", True, load_detected(session))` and returns `Inventory(items, session.data.get("detected_owners"), session.data.get("detected_complete", True))`.

**`on_sign_in`**, in this order:
1. Return False if `missing_permissions("device_inventory", session.permissions)` is not empty. Nothing is consumed.
2. Under the lock, return False if `running`, or if `last_done` is not None and `clock() - last_done < CHECK_INTERVAL`.
3. Set `running`, and `start` a wrapper. The wrapper calls `run`, logs any exception with `log.exception`, and in a `finally` clears `running`. It sets `last_done = clock()` only when `run` returned `completed=True`.

**`run`**, in this order:
1. Read the inventory with `read_inventory(session)`. Return `SweepResult(False, [])` if it raises `GraphError`, if `complete` is False, or if `groups` is empty.
2. Compute `can_groups = not missing_permissions("device_groups", session.permissions)`, and set a `skipped` flag to False.
3. For each rule in `removals.all()` that passes `auto_end_eligible(rule, clock())`:
   1. Read `graph.device_statuses(rule["app_id"])`.
      - On a 404, go straight to ending: the app is gone.
      - On any other `GraphError`, log a WARNING and go to the next rule.
   2. Otherwise compute `with_software` as the set of keys of `publish.removal_devices(graph, inventory.groups, inventory.owners, rule["config"])`. If `finished_on_devices` is False, go to the next rule.
   3. If the rule has a `device_group` and not `can_groups`, set `skipped` and go to the next rule.
   4. If `removals.get(rule["id"])` is None, go to the next rule.
   5. Call `finish_removal(..., session.login, automatic=True)`.
      - On a `GraphError` with status 403, log and return `SweepResult(False, ended)`.
      - On any other `GraphError`, log a WARNING and go on.
      - When it returns an entry, log the INFO line from the Global Constraints and collect the entry.
4. Return `SweepResult(not skipped, ended)`.

Use one `Graph` from `make_graph(session)` for the whole check, closed in a `finally`.

**`/auth/callback`**: after `finish_login` succeeds, call `removal_sweeper.on_sign_in(session)` inside `try/except Exception` that logs and never changes the response.

- [ ] **Step 1: Write the failing tests** in `tests/test_removal_sweep.py`.
  - Fixture: `build(group_picker=True)` in a `TestClient`, with `X-IAFD: 1`.
  - Setup: `sweeper.start = lambda fn: fn()` and `sweeper.clock = lambda: time.time() + 2 * 86400`, unless a test says otherwise.
  - Helper `sign_in(client)` does `GET /auth/callback?state=s&code=c` with `follow_redirects=False` and asserts a 302.
  - Create rules through `POST /api/removals`, with `"permanent": False`.
  - Use `intune.sync()` and `GET /api/inventory/apps?refresh=true` as in `test_removal_from_creation_to_the_end`.

```python
def test_a_finished_one_off_rule_ends_at_the_next_sign_in(client, caplog):
    # rule on all devices for "Java 8 Update 201 (64-bit)"; intune.sync(); sign_in
    assert rule_id not in intune.apps
    body = client.get("/api/removals").json()
    assert body["rules"] == [] and body["ended"][0]["automatic"] is True
    assert body["ended"][0]["ended_by"] == "admin@example.test"
    assert "ended automatically: gone from its devices; check started at the sign-in of admin@example.test" in caplog.text

def test_software_outside_the_targets_does_not_keep_the_rule(client): ...
    # rule with one picked device; sync; that device's group deleted in the fake; the other device still has Java; rule ended

def test_a_rule_is_kept_while_a_listed_device_is_pending(client): ...          # no sync -> kept; sweeper.last_done is not None
def test_a_rule_is_kept_while_a_listed_device_still_has_the_software(client): ...  # sync, then put the software back in intune.installed for one listed device
def test_a_rule_is_kept_when_the_removal_failed(client): ...                   # "WinRAR 5.91 (64-bit)" (intune.no_silent) -> uninstallFailed
def test_a_permanent_rule_is_never_ended(client): ...
def test_a_young_rule_is_kept(client): ...                                     # sweeper.clock = time.time
def test_a_rule_is_kept_when_intune_refuses_the_report(client): ...            # intune.fail_statuses = True
def test_a_rule_whose_app_is_gone_is_cleaned_up(client): ...                   # del intune.apps[rule_id] -> ended[0]["app_already_gone"] is True

def test_one_check_a_day(client):
    # first sign_in -> last_done set; on_sign_in again -> False
    # clock moved 24 h + 1 s later -> on_sign_in(session) -> True
def test_no_check_without_the_inventory_permission(): ...   # build(permissions=[BASE_PERMISSION]); sign_in; last_done is None and on_sign_in False
def test_an_incomplete_inventory_does_not_complete_the_check(client, monkeypatch): ...
    # monkeypatch web.DEVICE_SCAN_LIMIT to 1, intune.detected_list_empty = True; finished rule kept; last_done is None
def test_a_refused_deletion_stops_the_check_without_completing_it(client): ...  # intune.refuse_app_delete = True; rule kept; ended == []; last_done is None
def test_a_rule_with_a_group_waits_for_someone_allowed_to_delete_it(client): ...
    # session = client.app.state.demo_auth.session(None)
    # result = sweeper.run(dataclasses.replace(session, permissions=frozenset(demo_permissions(group_picker=False))))
    assert result.completed is False and rule_id in intune.apps
def test_two_sign_ins_start_one_check(client): ...         # sweeper.start = started.append; two on_sign_in -> [True, False]
def test_the_sign_in_does_not_wait_for_the_check(): ...    # default start; read_inventory blocks on threading.Event; callback returns 302 before the event is set
def test_a_crash_in_a_check_is_logged_and_retried(client): ...   # sweeper.read_inventory raises RuntimeError -> running False, last_done None, on_sign_in True again
def test_the_sign_in_survives_a_broken_sweeper(client, monkeypatch): ...  # on_sign_in raises -> callback still 302
```

- [ ] **Step 2: Run them and check they fail.** Run `uv run pytest tests/test_removal_sweep.py -v`. Expected: FAIL (`ModuleNotFoundError: iafd.removalsweep`).
- [ ] **Step 3: Implement** `removalsweep.py`, `publish.removal_devices`, the web wiring, and the fake/demo additions listed under Files.
- [ ] **Step 4: Run the tests and check they pass.** Run `uv run pytest tests/test_removal_sweep.py -v`, then `uv run pytest -q`. Expected: all pass, with no change in `test_removals.py` results.
- [ ] **Step 5: Commit.** Message: `feat: end finished one-off removal rules at the first sign-in of the day`.

---

### Task 4: The history in the interface

**Files:**
- Modify: `src/iafd/static/app.js` (`showRemovals`, at about line 1734)
- Modify: `src/iafd/locales/en.json`, `src/iafd/locales/fr.json`

**Interfaces:**
- Consumes: `GET /api/removals` → `{"rules", "ended"}` from Task 1.
- New locale keys, same in both files. EN and FR copy:

  | Key | EN | FR |
  |---|---|---|
  | `removal.ended_title` | Ended rules | Règles terminées |
  | `removal.ended_on` | Ended on | Terminée le |
  | `removal.ended_how` | How | Comment |
  | `removal.ended_auto` | Automatically: the software is gone from the devices it targeted (check at the sign-in of {account}) | Automatiquement : le logiciel a disparu des postes visés (vérification à la connexion de {account}) |
  | `removal.ended_manual` | By {account} | Par {account} |
  | `removal.ended_app_gone` | its Intune application was already gone | son application Intune avait déjà disparu |
  | `removal.ended_group_left` | its device group {name} is left in Entra ID: delete it by hand | son groupe de postes {name} reste dans Entra ID : supprimez-le à la main |

- Changed copy:

  | Key | EN | FR |
  |---|---|---|
  | `removal.once_long` | One-off: closed automatically once the software is gone from the devices it targets | Ponctuelle : clôturée automatiquement quand le logiciel a disparu des postes visés |

- [ ] **Step 1: Add the keys** to both locale files.
- [ ] **Step 2: Run the locale test.** Run `uv run pytest tests/test_locales.py -v`. Expected: PASS.
- [ ] **Step 3: Implement the panel.** In `showRemovals`, render under the rules table, or under the empty message when there is no rule, a second `panel` titled `removal.ended_title` when `ended` is not empty.
  - The table has three columns: software (`names.join(", ")`), `removal.ended_on` (`when(ended_at)`), and `removal.ended_how`.
  - The how column is `ended_auto` or `ended_manual` with `{account: ended_by}`, followed by `ended_app_gone` and/or `ended_group_left` (`{name: group_left}`) when they apply.
  - Use the existing `h`, `table`, `t` and `when` helpers. No `innerHTML`.
- [ ] **Step 4: Check it in the demo.** Start the demo with `uv run python -m tests.demo`. Create a one-off removal, `POST /demo/sync`, then end it with **End the rule**. The Removals page must show the history line "By admin@example.test", in both themes and both languages. Check the browser console for errors.
- [ ] **Step 5: Commit.** Message: `feat: show ended removal rules in the Removals section`.

---

### Task 5: Documentation

**Files:**
- Modify: `README.md` and `README.fr.md`, section *Following and ending a removal* / *Suivre et terminer une désinstallation*.
- Modify: `CLAUDE.md`, *What only a real tenant can settle*.

- [ ] **Step 1: Update both READMEs, same content.** Say:
  - one-off rules end themselves at the first administrator sign-in after the container starts, then at most once a day, with that administrator's rights;
  - the four conditions: one-off, at least a day old, every device Intune lists for the rule removed or not applicable, and none of them still has the software in the inventory;
  - the risk for a targeted device that never checked in;
  - nothing happens while nobody signs in;
  - the history, and the leftover-group case;
  - Intune's audit log names the administrator who signed in.
- [ ] **Step 2: Update `CLAUDE.md`.** In trial 4 (one removal), add: whether `deviceStatuses` lists a targeted device before its first check-in, whether it returns `deviceId`, and an automatic end at the next day's sign-in.
- [ ] **Step 3: Check.** Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check .`. Expected: all pass, clean.
- [ ] **Step 4: Commit.** Message: `docs: automatic end of one-off removal rules`.
