"""Winget applications in Intune: deploy one from the catalog, find them again, keep them
up to date.

A winget application is a Win32 app whose script runs ``winget install`` on the device
(``wingetapp``). It is created like any application of the tool (``publish.publish_body``):
its groups saved, then assigned to the pilot, to production, or to nobody yet. It is
found again from Intune alone by the marker that opens its description.

Keeping it up to date (``WingetAppsCheck``, at the first sign-in of the day or from
**Run now**): when the winget catalog has a newer version than the one an application
must reach, that version becomes its target. Devices whose winget installs it then
report the application installed again; the others are asked to install it. No package
is sent: the script installs the latest version winget has.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from . import intunewin, publish, winget, wingetapp
from .auth import AuthError, Session
from .dailycheck import DailyCheck, SweepResult, reason
from .graph import Graph, GraphError
from .store import RolloutStore

log = logging.getLogger("iafd.winget")

FEATURE = "automated_apps"


def _package(config: dict, work_dir: Path) -> intunewin.Package:
    work_dir.mkdir(parents=True, exist_ok=True)
    script = work_dir / wingetapp.script_file_name(config)
    # Windows PowerShell 5.1 reads a script without a byte order mark as ANSI.
    script.write_text(wingetapp.render_script(config, "Install"), encoding="utf-8-sig")
    return intunewin.build_package(script, work_dir / "pkg")


def deploy(
    graph: Graph,
    store: RolloutStore,
    config: dict,
    name: str,
    form: dict,
    work_dir: Path,
    step: Callable[[str], None],
    progress: Callable[[int, int | None], None],
    saved_by: str,
) -> dict:
    """Create the winget application of a catalog package, with its groups (``form``:
    pilot, prod, notifications, rollout)."""
    config = wingetapp.clean_config(config)
    publish.check_rollout(form, new_app=True)
    step("step.package")
    package = _package(config, work_dir)
    body = wingetapp.app_body(config, name)
    return publish.publish_body(graph, store, package, body, form, step, progress, saved_by)


def found(graph: Graph) -> list[tuple[dict, dict]]:
    """Every winget application of the tool in Intune, with its settings."""
    apps = []
    for app in graph.win32_apps():
        if not wingetapp.is_winget_app(app):
            continue
        config = wingetapp.config_of(app)
        if config is None:
            # The list may leave the rules out: the application read on its own has them.
            try:
                app = graph.get_app(app["id"])
            except GraphError as exc:  # deleted meanwhile, or hidden: the others still count
                log.warning("winget application %s not read: %s", app["id"], reason(exc))
                continue
            config = wingetapp.config_of(app)
        if config is not None:
            apps.append((app, config))
    return apps


def newer(latest: str, config: dict) -> bool:
    target = config["target"]
    return (
        bool(latest)
        and winget.is_version(latest)
        and (not target or winget.compare_versions(latest, target) > 0)
    )


def raise_target(graph: Graph, app: dict, config: dict, version: str) -> dict:
    """Make ``version`` the version the application must reach."""
    changed = wingetapp.clean_config({**config, "target": version})
    name = str(app.get("displayName") or "")
    rules = app.get("rules")
    if rules is None:
        rules = graph.get_app(app["id"]).get("rules") or []
    graph.patch_app(app["id"], wingetapp.content_patch(changed, name, rules))
    return changed


def describe(graph: Graph, latest: Callable[[str], str]) -> list[dict]:
    """The winget applications as the page lists them, with the catalog's latest version."""
    items = []
    for app, config in found(graph):
        try:
            version = latest(config["package_id"])
        except Exception as exc:  # noqa: BLE001 - the list shows it as unknown
            log.warning("winget catalog not read: %s", type(exc).__name__)
            version = ""
        items.append(
            {
                "id": app["id"],
                "name": str(app.get("displayName") or ""),
                "package_id": config["package_id"],
                "scope": config["scope"],
                "target": config["target"],
                "locale": config["locale"],
                "latest": version,
                "behind": newer(version, config),
            }
        )
    return sorted(items, key=lambda item: item["name"].casefold())


class WingetAppsCheck(DailyCheck):
    """At the first sign-in of the day: each winget application moves to the latest
    version of the catalog."""

    subject = "winget application"

    def __init__(
        self,
        make_graph: Callable[[Session], Graph],
        latest: Callable[[str], str],
        excluded: Callable[[], list[str]] = list,
    ):
        super().__init__(FEATURE, "iafd-winget-apps", log)
        self.make_graph = make_graph
        self.latest = latest
        self.excluded = excluded

    def run(self, session: Session) -> SweepResult:
        ended: list[dict] = []
        completed = True
        graph = self.make_graph(session)
        try:
            try:
                apps = found(graph)
            except GraphError as exc:
                log.warning("winget applications not read (%s)", reason(exc))
                return SweepResult(False, [])
            except AuthError as exc:
                return self.signed_out(exc, [])
            left = {item.casefold() for item in self.excluded()}
            for app, config in apps:
                if config["package_id"].casefold() in left:
                    continue
                try:
                    version = self.latest(config["package_id"])
                    if newer(version, config):
                        raise_target(graph, app, config, version)
                        ended.append({"id": app["id"], "version": version})
                except AuthError as exc:
                    return self.signed_out(exc, ended)
                except Exception as exc:  # noqa: BLE001 - one application never stops the others
                    log.warning("winget application %s not raised: %s", app["id"], reason(exc))
                    completed = False
        finally:
            graph.close()
        return SweepResult(completed, ended)
