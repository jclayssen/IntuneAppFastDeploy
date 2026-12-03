"""The publication of an installer, from its analysis to Intune, outside of any request.

``web.py`` used to hold these steps in closures of its routes. They live here so that the
routes and the automations (which run at a sign-in, from **Run now** or from the timer)
go through the same code: the analysis and the review the person sees, the checks made
before a long upload starts, the package, and the publication itself (a new application,
a new version that supersedes the current one, or an update in place).

A ``Job`` carries the work: ``job.data`` keeps what the server needs between the steps
(the installer's path, its analysis, the application it updates, the older versions the
person saw), ``job.result`` what the page shows. Nothing here starts a thread, claims a
job or reads a session: the caller does, and passes the ``Graph`` to use.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from . import appmodel, intunewin, publish, removal, sameapp
from .analyze import analyze as analyze_installer
from .config import Settings
from .download import DownloadResult
from .graph import Graph, GraphError
from .jobs import Job
from .store import RemovalStore, RolloutStore, UpdateStore

MODES = ("new", "supersede", "inplace")


@dataclass(frozen=True)
class Plan:
    """What ``check`` accepted: ``publish`` acts on this, not on the job's data, which a
    second tab may switch to another application before the job is claimed."""

    mode: str
    existing: dict | None
    older: tuple[str, ...]


class PublishFlow:
    def __init__(
        self,
        settings: Settings,
        store: RolloutStore,
        removals: RemovalStore,
        updates: UpdateStore,
    ) -> None:
        self.settings = settings
        self.store = store
        self.removals = removals
        self.updates = updates

    # ------------------------------------------------------------------ review

    def review(self, graph: Graph, job: Job, app_id: str | None) -> dict:
        """What the review screen shows for the app a new installer would update, if any."""
        existing = None
        older: list[dict] = []
        if app_id:
            existing = graph.get_app(app_id)
            # Its rule assigns and ends it: a new version would take it from the rule.
            publish.refuse_rule_app(existing, self.removals, self.updates)
            older = [
                publish._old(item) for item in appmodel.older_versions(graph.relationships(app_id))
            ]
        job.data["existing"] = existing
        # The publication deletes no older version but these, the ones the person saw.
        job.data["older"] = [item["id"] for item in older]
        return {
            "form": appmodel.propose_form(job.data["analysis"], existing),
            "existing": appmodel.summarize(existing) if existing else None,
            "older": older,
            "rollout": self.store.get(app_id or ""),
        }

    def analyze(self, job: Job, result: DownloadResult, graph: Graph, app_id: str) -> None:
        """Read the installer, then prepare the review: of ``app_id``'s update, or of the
        application Intune already has that looks the same (``sameapp``), or of a new one."""
        job.set_step("step.analyze")
        analysis = analyze_installer(result).to_dict()
        job.data.update(path=result.path, analysis=analysis, app_id=app_id or None)
        if app_id:
            review = self.review(graph, job, app_id)
            match = None
        else:
            match = sameapp.find(graph, analysis)
            try:
                review = self.review(graph, job, match["chosen"])
            except (GraphError, httpx.HTTPError, appmodel.FormError):
                match = {**match, "chosen": None}
                review = self.review(graph, job, None)
        job.data["match"] = match
        shown = {"analysis": analysis, **review}
        if match is not None:
            shown["match"] = match
        job.result = shown

    # ------------------------------------------------------------------ package

    def replacement(self, form: dict) -> dict | None:
        """Settings of "remove the older version first", validated, or None."""
        # The wrapper uninstalls software: the protected list applies.
        return publish.check_replace(form, self.settings.config_dir)

    def ensure_package(self, job: Job) -> intunewin.Package:
        if "package" not in job.data:
            job.data["package"] = intunewin.build_package(job.data["path"], job.work_dir / "pkg")
        return job.data["package"]

    def package(self, job: Job, form: dict) -> intunewin.Package:
        """The package to send: the installer alone, or with the scripts that remove the
        older version before installing."""
        replace = self.replacement(form)
        if replace is None:
            return self.ensure_package(job)
        config = replace["config"]
        folder = job.work_dir / "replace"
        folder.mkdir(parents=True, exist_ok=True)
        remove = folder / removal.script_file_name(config)
        remove.write_text(removal.render_script(config, "Uninstall"), encoding="utf-8-sig")
        wrapper = folder / removal.replace_script_name(config)
        wrapper.write_text(
            removal.render_replace_script(config, str(form.get("install_command") or "")),
            encoding="utf-8-sig",
        )
        return intunewin.build_package(
            wrapper, job.work_dir / "pkg-replace", [job.data["path"], remove]
        )

    # ------------------------------------------------------------------ publication

    def check(self, job: Job, form: dict) -> Plan:
        """What to publish, once the form is complete: an incomplete form is refused
        before the long upload starts. ``publish`` takes only what this returns."""
        analysis = job.data["analysis"]
        existing = job.data.get("existing")
        mode = form.get("mode") if existing else "new"
        if mode not in MODES:
            raise appmodel.FormError("error.bad_mode")
        if mode != "new":
            # A new version of a rule's application would take it from its rule.
            publish.refuse_rule_app(existing, self.removals, self.updates)
        if mode == "new":
            appmodel.new_app_body(form, analysis)
        elif mode == "supersede":
            appmodel.clone_app_body(existing, form, analysis)
        else:
            appmodel.inplace_patch(existing, form, analysis, "pending")
        if mode != "inplace":
            publish.check_rollout(form, new_app=mode == "new")
        self.replacement(form)
        return Plan(mode, existing, tuple(job.data.get("older", [])))

    def publish(self, job: Job, form: dict, plan: Plan, graph: Graph, saved_by: str) -> dict:
        """Package and publish what ``check`` accepted; the outcome is also kept in
        ``job.result``."""
        mode = plan.mode
        if mode not in MODES or (mode != "new" and plan.existing is None):
            raise appmodel.FormError("error.bad_mode")
        job.set_step("step.package")
        package = self.package(job, form)
        analysis = job.data["analysis"]
        current = plan.existing
        if mode != "new":
            # The review may be hours old: act on the application as it is now.
            current = graph.get_app(plan.existing["id"])
            publish.refuse_rule_app(current, self.removals, self.updates)
        config_dir = self.settings.config_dir
        if mode == "new":
            outcome = publish.publish_new(
                graph,
                self.store,
                package,
                analysis,
                form,
                job.set_step,
                job.set_progress,
                saved_by=saved_by,
                config_dir=config_dir,
            )
        elif mode == "supersede":
            outcome = publish.publish_supersede(
                graph,
                self.store,
                package,
                analysis,
                form,
                current,
                job.set_step,
                job.set_progress,
                self.settings.keep_versions,
                removals=self.removals,
                updates=self.updates,
                config_dir=config_dir,
                reviewed=list(plan.older),
            )
        else:
            outcome = publish.publish_inplace(
                graph,
                package,
                analysis,
                form,
                current,
                job.set_step,
                job.set_progress,
                config_dir=config_dir,
            )
        outcome = {**outcome, "mode": mode}
        job.result = {**job.result, "outcome": outcome}
        return outcome
