"""What an automated Win32 application does in Intune: at a sign-in, or from Run now.

The timer prepares a version without a token (``win32check``). The first administrator
who signs in after it publishes it, with their account, as a new version that supersedes
the current one, to its pilot groups. Once the pilot has run ``promote_after_days``
without failures, the production groups are added the same way.

The publication goes through ``PublishFlow``, the code of the review screen. Before it:

- at most ``max_publish_per_day`` versions of one application are published in a day;
- the installer is downloaded again and must be the file the check read (same SHA-256);
- the form is built again against the application as it is in Intune, and must miss
  nothing;
- ``PublishFlow.check`` refuses what the review screen refuses (a rule's application, a
  badly formed rollout, a protected replacement).

A promotion never takes "no device reported" for success: it needs ``min_installed``
devices that installed the version, and at most ``max_failed`` that failed.
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from . import publish, win32form, win32record, winget
from .alerts import Alert
from .appmodel import FormError
from .auth import AuthError, Session
from .automationstore import AutomationStore
from .dailycheck import DailyCheck, SweepResult, reason, refused
from .download import DownloadError, DownloadResult
from .graph import Graph, GraphError
from .jobs import Job
from .publishflow import PublishFlow
from .store import RolloutStore, StoreError

log = logging.getLogger("iafd.automations")

FEATURE = "automated_apps"
DAY = 24 * 3600


def _epoch(iso: str) -> float | None:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


class Win32Publisher(DailyCheck):
    subject = "automated application"

    def __init__(
        self,
        store: AutomationStore,
        flow: PublishFlow,
        rollout: RolloutStore,
        make_graph: Callable[[Session], Graph],
        fetch: Callable[[str, Path], DownloadResult],
        work_dir: Path,
        notify: Callable[[Alert], object] | None = None,
    ) -> None:
        super().__init__(FEATURE, "iafd-win32-publish", log)
        self.store = store
        self.flow = flow
        self.rollout = rollout
        self.make_graph = make_graph
        self.fetch = fetch
        self.work_dir = work_dir
        self.notify = notify

    def run(self, session: Session) -> SweepResult:
        """Publish what the timer prepared, promote what has run its pilot."""
        completed = True
        ended: list[dict] = []
        graph = self.make_graph(session)
        try:
            for automation_id, record in self.store.win32_records().items():
                if not self.store.is_enabled(automation_id):
                    continue
                try:
                    done = self.step(
                        automation_id,
                        record,
                        graph,
                        session.login,
                        app=getattr(session, "kind", "delegated") == "app",
                    )
                except AuthError as exc:
                    return self.signed_out(exc, ended)
                except GraphError as exc:
                    if refused(exc):  # its scope may leave only this one out: go on
                        self.refused_item(exc, session.login, automation_id)
                    else:
                        log.warning("automation %s not run: %s", automation_id, reason(exc))
                    completed = False
                    continue
                except Exception as exc:
                    log.warning("automation %s not run: %s", automation_id, reason(exc))
                    completed = False
                    continue
                if done:
                    ended.append({"automation": automation_id, "result": done})
        finally:
            graph.close()
        return SweepResult(completed, ended)

    def step(
        self, automation_id: str, record: dict, graph: Graph, login: str, app: bool = False
    ) -> str:
        """``app``: the tool acts alone (``apponly``) and deletes nothing, so the older
        versions stay for a publication made by a person."""
        status = record["state"]["status"]
        if status == "ready":
            return self.publish(automation_id, record, graph, login, app=app)
        if status == "pilot":
            return self.promote(automation_id, record, graph)
        return ""

    # ------------------------------------------------------------------ helpers

    def _alert(self, event: str, automation_id: str, record: dict, version: str, **values) -> None:
        if self.notify is None:
            return
        reason_text = str(values.get("reason", ""))
        self.notify(
            Alert(
                event,
                f"{version}:{reason_text}" if reason_text else version,
                automation=automation_id,
                values={"name": record["name"], "version": version, **values},
                route=f"#/automations/{automation_id}",
            )
        )

    def _set_state(self, automation_id: str, **fields) -> dict | None:
        return self.store.update_win32(
            automation_id, lambda current: {**current, "state": {**current["state"], **fields}}
        )

    def _published_today(self, record: dict) -> int:
        today = win32record.now_iso(self.clock())[:10]
        return sum(1 for day in record["state"]["published"] if day[:10] == today)

    # ------------------------------------------------------------------ publication

    def publish(
        self, automation_id: str, record: dict, graph: Graph, login: str, app: bool = False
    ) -> str:
        pending = record["state"]["pending"]
        if pending is None or not record["app_id"]:
            return ""  # a first publication is a person's, from the interface
        if self._published_today(record) >= record["guards"]["max_publish_per_day"]:
            return ""
        folder = self.work_dir / f"automation-{automation_id}-publish"
        shutil.rmtree(folder, ignore_errors=True)
        job = Job(
            id=f"automation-{automation_id}", owner=f"automation:{automation_id}", work_dir=folder
        )
        try:
            return self._publish(automation_id, record, graph, login, job, app)
        except (FormError, GraphError, DownloadError, StoreError) as exc:
            if refused(exc):
                # The person lacks the role, the version is fine: nothing is written, and
                # the run stops (``run``) so the next sign-in publishes it.
                raise
            code = str(getattr(exc, "code", "") or exc)
            if not code.startswith("error."):
                code = "error.publish_failed"
            self._set_state(automation_id, status="error", last_error=code[:70])
            log.warning("automation %s not published: %s", automation_id, reason(exc))
            return "error"
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _still_ready(self, automation_id: str, pending: dict) -> dict | None:
        """The record as it is now, when it still asks to publish this very file: the timer
        may have prepared another version, or blocked this one, since the run started."""
        current = self.store.win32_record(automation_id)
        if current is None or current["state"]["status"] != "ready":
            return None
        now_pending = current["state"]["pending"]
        if now_pending is None or now_pending["sha256"] != pending["sha256"]:
            return None
        known = current["known"]["version"]
        if known and winget.compare_versions(pending["version"], known) <= 0:
            return None  # no downgrade, and never the same version twice
        return current

    def _publish(
        self, automation_id: str, record: dict, graph: Graph, login: str, job: Job, app: bool
    ) -> str:
        pending = record["state"]["pending"]
        version = pending["version"]
        record = self._still_ready(automation_id, pending)
        if record is None:
            return ""
        job.work_dir.mkdir(parents=True, exist_ok=True)
        result = self.fetch(pending["url"], job.work_dir)
        if result.sha256.casefold() != pending["sha256"]:
            self._set_state(
                automation_id, status="blocked", pending={**pending, "reason": "hash_mismatch"}
            )
            self._alert("blocked", automation_id, record, version, reason="hash_mismatch")
            return "blocked"
        self.flow.analyze(job, result, graph, record["app_id"])
        existing, analysis = job.data["existing"], job.data["analysis"]
        form = win32form.build(analysis, existing, {}, record["overrides"], version=version)
        missing = win32form.missing(form, analysis, existing)
        if missing:
            changed = {**pending, "missing": missing, "reason": "missing_fields"}
            self._set_state(automation_id, status="needs_info", pending=changed)
            self._alert("needs_info", automation_id, record, version, reason="missing_fields")
            return "needs_info"
        if app:
            form = {**form, "cleanup_old": False}
        plan = self.flow.check(job, form)
        outcome = self.flow.publish(job, form, plan, graph, saved_by=login)
        new_id = outcome["app_id"]
        now = win32record.now_iso(self.clock())

        def published(current: dict) -> dict:
            # Intune has the version: this is kept whatever happened to the record meanwhile,
            # or the next sign-in would publish it a second time.
            state = current["state"]
            return {
                **current,
                "app_id": new_id,
                "lineage": [*current["lineage"], new_id][-win32record.MAX_LINEAGE :],
                "known": {"version": version, "sha256": pending["sha256"], "host": pending["host"]},
                "snapshot": None,
                "state": {
                    **state,
                    "status": "pilot",
                    "pending": None,
                    "pilot_since": now,
                    "published": [*state["published"], now][-win32record.MAX_PUBLISHED :],
                    "last_error": "",
                },
            }

        self.store.update_win32(automation_id, published)
        try:
            snapshot = graph.get_app(new_id)
            self.store.update_win32(
                automation_id, lambda current: {**current, "snapshot": snapshot}
            )
        except (GraphError, StoreError) as exc:
            # The check that runs without a token then builds the next form without it.
            log.warning("automation %s: snapshot not kept (%s)", automation_id, reason(exc))
        self._alert("published", automation_id, record, version, who=login)
        return "published"

    # ------------------------------------------------------------------ promotion

    def promote(self, automation_id: str, record: dict, graph: Graph) -> str:
        state, rollout = record["state"], record["rollout"]
        since = _epoch(state["pilot_since"])
        if since is None or self.clock() - since < rollout["promote_after_days"] * DAY:
            return ""
        app_id = record["app_id"]
        version = record["known"]["version"]
        statuses = graph.device_statuses(app_id)
        installed = sum(1 for item in statuses if item.get("installState") == "installed")
        failed = sum(1 for item in statuses if item.get("installState") == "failed")
        counts = {"installed": str(installed), "failed": str(failed)}
        if installed < rollout["min_installed"] or failed > rollout["max_failed"]:
            self._alert("blocked", automation_id, record, version, reason="not_promoted", **counts)
            return ""
        try:
            publish.promote(graph, self.rollout, app_id)
        except FormError as exc:
            self._set_state(automation_id, last_error=str(exc)[:70])
            self._alert("blocked", automation_id, record, version, reason="not_promoted", **counts)
            return ""
        self._set_state(automation_id, status="ok", pilot_since="", last_error="")
        self._alert("promoted", automation_id, record, version, **counts)
        return "promoted"
