# Ending finished removal rules automatically

Date: 2026-11-30. Status: design, awaiting the maintainer's approval.

## Intent

A removal rule lives in Intune as an application named *IntuneAppFastDeploy removal - \<program\>*. It stays there until an administrator clicks **End the rule**, even when the program is long gone from the devices it targets. These applications pile up in the Intune portal's app list. That clutter is the problem to solve.

The maintainer wants one-off rules to close themselves once their work is done, and the tool to keep a visible trace that an automatic action removed the application.

## Goals

- A **one-off** rule (`permanent: false`, *"One-off: I close the rule when the software is gone"*) whose work is done on the devices it targets is ended automatically. Ending does what **End the rule** does (`publish.finish_removal`):
  - the assignments are removed;
  - the Intune application and the rule's device group are deleted;
  - the rule is removed from `config/removals.json`.
- The check runs at the **sign-in of an administrator**:
  - at the first sign-in after the container starts;
  - then at the first sign-in once 24 hours have passed since the last completed check;
  - with that administrator's delegated token, in the background, so the sign-in is not slowed.
- Ended rules are kept in a **history** shown in the **Removals** section:
  - the software, the date, and how the rule ended: *ended automatically: the software is gone from the devices it targeted (check started at the sign-in of \<account\>)*, or *ended by \<account\>*;
  - **End the rule** clicked by hand also writes a history line;
  - the container log gets one line per automatic end.

## Non-goals

- No application permission, no secret, no token kept beyond the session. Nothing happens while nobody signs in.
- **Permanent** rules (*"remove it again if it comes back"*) are never ended automatically.
- Nothing is written in Intune. The application is deleted, and the project never writes in the Notes field of Intune applications.
- No change to what runs on the devices.
- On-demand rules left by an older version (`mechanism: "remediation"`) are not touched.

## Anti-goals

These would make the feature a failure even if it works:

- Ending a rule while a device it lists still has the software, or still has a removal pending or failed.
- Ending a rule when the information is missing:
  - the status report cannot be read;
  - the inventory cannot be read;
  - the inventory is incomplete.
- Slowing or breaking the sign-in.
- Deleting something in Intune with an administrator's rights without the history naming them. Intune's own audit log will show that account as the one that deleted the application.

## Constraints

- Delegated access only (CLAUDE.md, SECURITY.md):
  - tokens live in memory;
  - sessions last `SESSION_HOURS` (12 by default);
  - a container restart forgets every session.
- The person's Intune role decides what their token may do. A token can carry a permission and still get 403 on a write.
- Reading the inventory and the device statuses needs the `device_inventory` feature, which every removal already requires. Deleting a rule's device group needs the `device_groups` feature.
- Not verified on a real tenant: the Graph calls are tested against `tests/fake_intune.py` only. One real-tenant fact is known: the maintainer saw a removal succeed on a device and its application stay in Intune, which is how this request started. On a real tenant it is not yet known:
  - whether `deviceStatuses` answers;
  - whether it lists a targeted device before that device has checked in.

## Approaches

**When the check runs**

1. **At sign-in (picked).** Right after a successful sign-in (`/auth/callback`), start the check in the background if none completed since the container started or in the last 24 hours. It matches what was asked and keeps the code in one place. A session already open when the 24 hours pass triggers nothing until the next sign-in, which is at most `SESSION_HOURS` later.
2. **At the first action of the day.** Same, triggered by any request of a signed-in administrator. It covers a long session, but it touches every request, and the check may start in the middle of someone's work.
3. **A timer borrowing the token of whoever is signed in** (rejected). It would act with the rights of someone who is not using the tool, and make it unclear who did what.
4. **Application permission and secret, run on a schedule without anyone** (rejected). The secret would let anyone who reads the container push code as SYSTEM to every device, which SECURITY.md advises against.

The maintainer picked 1.

**What "done" means**

- **A. Tenant-wide.** The software is on no device of the tenant. This is the safest choice, but a rule aimed at a pilot group never ends while the software remains outside that group. The README advises starting with a small group.
- **B. The devices the rule targets (picked).** Every device Intune lists for the rule reports removed or not applicable, and the inventory shows the software on none of those devices. It needs no extra permission, and a test rule on two devices ends. The risk: if Intune only lists a device once it has checked in, a targeted device that stayed off since the rule was created is not waited for. The 24-hour minimum age reduces this risk, and it fits the meaning of a one-off rule.

The maintainer picked B.

## Design

### When the check starts

- In `/auth/callback`, after `auth.finish_login` succeeds, hand the new session to the sweeper. The redirect is returned without waiting.
- The sweeper keeps in memory, under a lock:
  - `running`: a check is in progress;
  - `last_done`: when the last *completed* check ended, or `None` since the container started.
- It starts a check only if all of these hold:
  - no check is running;
  - `last_done` is `None` or at least 24 hours old;
  - the session is allowed the `device_inventory` feature (`config.is_granted` on the session's permissions, the same rule as `allowed()`, without raising).
- When the session lacks the feature, nothing is consumed.
- The check runs in a daemon thread, using `make_graph(session)` like the routes do. A session that expires meanwhile makes the next Graph call fail, which is handled like any Graph error.

### When a check counts as completed

A completed check sets `last_done`. A check that does not complete leaves `last_done` unchanged, so the next sign-in tries again.

A check does **not** complete when:

- the inventory cannot be read, is empty, or is incomplete. The device-by-device fallback of `load_detected` stopped at `DEVICE_SCAN_LIMIT`, and the loader must now report it;
- a write before the point of no return was refused with 403 (`assign`, `delete_app`). The check stops there, so a later administrator with the rights can act. A refused `delete_group` comes after the application is deleted: it is recorded as a leftover group (see *Ending a rule, and a partial failure*), not as a stop;
- a rule that would be ended has a device group and the session lacks the `device_groups` feature. That rule is skipped.

Any other error on one rule is logged, and the check goes on with the next rule.

### When a rule counts as finished

All of these must hold:

1. `permanent` is false, and `mechanism` is not `"remediation"`.
2. The rule was created at least 24 hours ago. The inventory is refreshed about once a day, so a younger rule cannot be judged yet.
3. Intune's device statuses for its application (`graph.device_statuses(app_id)`, raw, with their `deviceId`) list at least one device, and every listed device is `removed` or `not_applicable` once mapped through `removal.STATES`. None may be `pending`, `failed` or `unknown`.
4. The inventory shows the targeted software on none of the listed devices. That means no `deviceId` from step 3 is among the managed devices that have it, as `config_devices(session, graph, rule["config"])` returns them: same names and same version rule.

Two more cases:

- When the status report raises a `GraphError` other than 404, the rule is kept and the error is logged.
- A 404 means the rule's Intune application no longer exists (deleted in the portal, or an earlier end stopped part-way). A one-off rule in that state is cleaned up: its device group is deleted if any, it leaves the store, and its history line says the application was already gone.

Just before ending a rule, it is read again from the store. If an administrator ended it by hand meanwhile, it is gone and nothing more is done.

### Ending a rule, and a partial failure

`publish.finish_removal` keeps its order: `assign([])`, `delete_app`, then `delete_group`.

- Deleting the application is the point of no return. Once it succeeds (or returns 404), the rule is ended: the history line is written and the rule leaves the store.
- A group that cannot be deleted no longer keeps the rule alive. The history line records the leftover group by name, the interface shows *its device group \<name\> is left in Entra ID: delete it by hand*, and the log says the same.
- This applies to **End the rule** clicked by hand too. For both callers, a failure before the application is deleted leaves everything as it was and is reported as today.

### History

- `RemovalStore` keeps an `ended` list in `config/removals.json`, next to `rules`, newest first, capped at 200 entries. A file without the key reads as an empty list.
- Each entry holds:
  - `id`, `label`, `names`;
  - `created_at`, `created_by`, `ended_at`;
  - `ended_by`: the account, for both kinds;
  - `automatic`: true or false;
  - `app_already_gone`: true when the application was missing;
  - `group_left`: the name of a group that could not be deleted, or empty.
- Both callers write it:
  - the **End the rule** route, with `automatic: false`;
  - the sweeper, with `automatic: true`.

### API and interface

- `GET /api/removals` returns `{"rules": [...], "ended": [...]}`.
- The **Removals** page shows, under the active rules, a panel **Ended rules** when the list is not empty. Its columns are the software, *Ended on* and *How*:
  - *Automatically: the software is gone from the devices it targeted (check at the sign-in of X)*;
  - or *By X*;
  - plus the leftover-group note, or *its application was already gone*, when they apply.
- With no active rule but some history, the page shows the empty message and the history.
- The one-off choice in the form and on the rule page reads *"One-off: closed automatically once the software is gone from the devices it targets"*, in both locales.
- Every new text goes in `locales/en.json` and `locales/fr.json`.

### Log

One line per automatic end, at INFO, on a logger named like the others (`iafd.removals`):

```
removal rule <id> (<label>) ended automatically: gone from its devices; check started at the sign-in of <account>
```

Errors met during a check are logged at WARNING with the rule id. Graph error codes may be logged; tokens must not be.

### Documentation

- `README.md` and `README.fr.md`, section *Following and ending a removal*:
  - one-off rules end themselves at the first sign-in of the day once the software is gone from their devices;
  - the conditions, including the risk for a device that never checked in;
  - the history and the leftover-group case;
  - nothing happens while nobody signs in.
- `CLAUDE.md`, *What only a real tenant can settle*: add the automatic end to the removal trial, and whether `deviceStatuses` lists a device before its first check-in.
- Update the screenshots of the Removals page if the demo data shows the history.

## Calls made while writing this, not discussed with the maintainer

- An empty or truncated inventory counts as unreadable: nothing is ended.
- Deleting the application is the point of no return. A group that cannot be deleted no longer keeps the rule alive; the history says so.
- A 403 on a write, or a missing `device_groups` feature for a rule with a group, means the day's check does not count, and the next sign-in tries again.
- A one-off rule whose application was deleted outside the tool is cleaned up and noted.
- A rule must be at least 24 hours old before it can end automatically.

## Tests (pytest, fake Intune)

A one-off rule older than 24 h, whose listed devices are all `removed` and none of them has the software in the inventory:

- its app and group are deleted;
- it leaves the store;
- a history entry with `automatic: true` and the account is written;
- the software still being on a device the rule does not list does not keep it.

The rule is kept in each of these cases:

- a listed device is pending, failed or unknown;
- no device status at all;
- a listed device still has the software in the inventory;
- the rule is permanent;
- the rule is younger than 24 h;
- the status report raises a `GraphError` other than 404.

A 404 on the status report:

- a one-off rule is cleaned up, with `app_already_gone` in its history entry.

The check itself:

- runs at the first sign-in, and not again within 24 h;
- runs again after 24 h, with time injected;
- does not run, and consumes nothing, when the session lacks `device_inventory`;
- an empty or truncated inventory does not complete the check;
- a 403 on `delete_app` stops the check without completing it;
- a rule with a group is skipped without `device_groups`;
- two sign-ins at once start one check;
- the sign-in redirect does not wait for the check.

Partial failure:

- `delete_group` refused after `delete_app`: the rule is ended, and `group_left` is recorded, for the sweeper and for **End the rule**.

The rest:

- **End the rule** by hand writes a history entry with `automatic: false`;
- `GET /api/removals` returns the history;
- a `removals.json` without `ended` still reads.

## Left to the builder

- Where the sweeper lives (a small module such as `removalsweep.py`, wired in `web.create_app`) and how time is injected for tests.
- How `load_detected` reports a truncated scan, and how `config_devices` is shared with the sweeper.
- Checking `deviceId` on `mobileAppInstallStatus` against the Microsoft Graph beta reference, and adding it to the device statuses of `tests/fake_intune.py`, which does not return it today.
- The exact wording of the texts, within the meaning above, and the layout of the history panel in the existing style.
- How the history entry is passed to `finish_removal`.
