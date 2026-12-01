"""Run the interface against the in-memory fake Intune, with sign-in bypassed.

For development and screenshots only:  uv run python -m tests.demo

It listens on port 8080; set ``PORT`` to use another one. The demo stands for an app
registration that grants every optional permission but the search of groups by name:
set ``GROUP_PICKER=true`` to grant that one too, or ``LOCKED=true`` to grant none and
see every optional section locked.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import uvicorn

from iafd import appmodel, scripttemplates, updatepush
from iafd.auth import Session
from iafd.config import BASE_PERMISSION, FEATURE_PERMISSIONS, Settings
from iafd.devicegroups import ObjectIds
from iafd.graph import Graph
from iafd.store import UpdateStore
from iafd.web import create_app

from . import windowsbuild_data
from .fake_intune import BASE, FakeIntune


class DemoAuth:
    redirect_uri = "http://localhost:8080/auth/callback"

    def __init__(self, permissions: list[str]) -> None:
        # One session per server: nothing cached leaks from one test to the next.
        self._session = Session(
            "demo",
            "demo-user",
            "Demo Admin",
            "admin@example.test",
            "",
            time.time() + 1e9,
            permissions=frozenset(permissions),
        )

    def session(self, _):
        return self._session

    def finish_login(self, query: dict[str, str], browser: str | None = None) -> Session:
        """Any return from the sign-in page signs in as the demo administrator."""
        return self._session

    def token(self, _):
        return "test-token"

    def logout(self, _):
        pass


def seed(intune: FakeIntune) -> None:
    def msi(version: str, code: str) -> dict:
        return intune.add_app(
            displayName=f"7-Zip {version} (x64 edition)",
            displayVersion=f"{version}.00.0",
            publisher="Igor Pavlov",
            setupFilePath=f"7z{version.replace('.', '')}-x64.msi",
            installCommandLine=f'msiexec /i "7z{version.replace(".", "")}-x64.msi" /qn /norestart',
            uninstallCommandLine=f'msiexec /x "{code}" /qn /norestart',
            rules=[
                {
                    "@odata.type": appmodel.RULE_PRODUCT,
                    "ruleType": "detection",
                    "productCode": code,
                    "productVersionOperator": "notConfigured",
                    "productVersion": None,
                }
            ],
        )

    old = msi("22.01", "{23170F69-40C1-2702-2201-000001000000}")
    current = msi("23.01", "{23170F69-40C1-2702-2301-000001000000}")
    intune.relationships[current["id"]] = [
        {"@odata.type": appmodel.SUPERSEDENCE, "targetId": old["id"], "supersedenceType": "update"}
    ]
    intune.assignments[current["id"]] = [
        {
            "id": "a",
            "intent": "required",
            "settings": None,
            "target": {"@odata.type": "#microsoft.graph.allDevicesAssignmentTarget"},
        }
    ]
    current["isAssigned"] = True
    current["description"] = "File archiver with a high compression ratio."
    intune.add_app(
        displayName="Notepad++",
        displayVersion="8.6.0",
        publisher="Notepad++ Team",
        setupFilePath="npp.8.6.0.Installer.x64.exe",
        installCommandLine='"npp.8.6.0.Installer.x64.exe" /S',
        uninstallCommandLine='"%ProgramFiles%\\Notepad++\\uninstall.exe" /S',
        rules=[
            {
                "@odata.type": appmodel.RULE_FILE,
                "ruleType": "detection",
                "path": "%ProgramFiles%\\Notepad++",
                "fileOrFolderName": "notepad++.exe",
                "check32BitOn64System": False,
                "operationType": "version",
                "operator": "greaterThanOrEqual",
                "comparisonValue": "8.6.0",
            }
        ],
    )

    # A few more rows so the list looks like a real tenant in screenshots.
    for name, version, publisher, file, assigned in (
        ("VLC media player", "3.0.20", "VideoLAN", "vlc-3.0.20-win64.msi", True),
        ("Mozilla Firefox ESR", "115.9.0", "Mozilla", "Firefox Setup 115.9.0esr.msi", False),
    ):
        app = intune.add_app(
            displayName=name,
            displayVersion=version,
            publisher=publisher,
            setupFilePath=file,
            installCommandLine=f'msiexec /i "{file}" /qn /norestart',
            uninstallCommandLine='msiexec /x "{00000000-0000-0000-0000-000000000000}" /qn',
            isAssigned=assigned,
            rules=[
                {
                    "@odata.type": appmodel.RULE_PRODUCT,
                    "ruleType": "detection",
                    "productCode": "{00000000-0000-0000-0000-000000000000}",
                    "productVersionOperator": "notConfigured",
                    "productVersion": None,
                }
            ],
        )
        if assigned:
            intune.assignments[app["id"]] = [
                {
                    "id": "a",
                    "intent": "available",
                    "settings": None,
                    "target": {"@odata.type": "#microsoft.graph.allLicensedUsersAssignmentTarget"},
                }
            ]


def seed_devices(intune: FakeIntune) -> None:
    zip23 = ("7-Zip 23.01 (x64 edition)", "23.01.00.0", "Igor Pavlov")
    zip19 = ("7-Zip 19.00 (x64 edition)", "19.00.00.0", "Igor Pavlov")
    vlc = ("VLC media player", "3.0.20", "VideoLAN")
    npp86 = ("Notepad++ (64-bit x64)", "8.6", "Notepad++ Team")
    npp79 = ("Notepad++ (64-bit x64)", "7.9.5", "Notepad++ Team")
    chrome = ("Google Chrome", "131.0.6778.86", "Google LLC")
    java = ("Java 8 Update 201 (64-bit)", "8.0.2010.9", "Oracle Corporation")
    winrar = ("WinRAR 5.91 (64-bit)", "5.91.0", "win.rar GmbH")
    teamviewer = ("TeamViewer", "15.20.6", "TeamViewer")
    zoom = ("Zoom Workplace", "6.2.11", "Zoom Video Communications, Inc.")
    weather = ("Microsoft.BingWeather", "4.53.52892.0", "Microsoft Corporation")
    webview = ("Microsoft Edge WebView2 Runtime", "131.0.2903.70", "Microsoft Corporation")
    fleet = [
        ("PC-ACCUEIL-01", "accueil@example.test", [zip23, vlc, chrome, weather]),
        ("PC-COMPTA-02", "compta@example.test", [zip23, chrome, java, winrar]),
        ("PC-COMPTA-03", "paie@example.test", [zip19, chrome, java]),
        ("PC-DIRECTION-01", "direction@example.test", [zip23, chrome, zoom, teamviewer]),
        ("PC-ATELIER-04", "atelier@example.test", [zip19, npp79, vlc, winrar]),
        ("PC-IT-01", "admin@example.test", [zip23, npp86, chrome, teamviewer, zoom, webview]),
        ("PC-IT-02", "support@example.test", [zip23, npp86, chrome, vlc, webview]),
        ("LAPTOP-RH-07", "rh@example.test", [zip23, chrome, zoom, weather]),
    ]
    for name, user, software in fleet:
        intune.add_device(name, user, software)


def seed_scripts(intune: FakeIntune) -> None:
    """Detection and remediation scripts, with what the devices of the fleet answered."""
    devices = list(intune.devices)
    uptime = [12.4, 3.1, 41.7, 0.6, 27.0, 1.2, 8.9, 63.5]
    boots = ["2026-11-16", "2026-11-25", "2026-10-18", "2026-11-28", "2026-11-01", "2026-11-27"]
    states = []
    for number, device in enumerate(devices):
        if number == 6:
            states.append({"device": device, "detectionState": "pending"})
            continue
        if number == 7:
            states.append(
                {
                    "device": device,
                    "detectionState": "scriptError",
                    "preRemediationDetectionScriptError": "Get-CimInstance : Access denied",
                }
            )
            continue
        output = (
            f'{{"UptimeDays":{uptime[number]},"LastBoot":"{boots[number]}T08:02:00",'
            f'"FastStartup":{"true" if number % 2 else "false"}}}'
        )
        states.append({"device": device, "preRemediationDetectionScriptOutput": output})
    script = intune.add_health_script(
        "Uptime des postes",
        scripttemplates.render("uptime"),
        states=states,
        description="Days since the last real start of Windows.",
    )
    intune.health_assignments[script["id"]] = [
        {
            "id": "u1",
            "@odata.type": "#microsoft.graph.deviceHealthScriptAssignment",
            "target": {"@odata.type": "#microsoft.graph.allDevicesAssignmentTarget"},
            "runRemediationScript": False,
            "runSchedule": {
                "@odata.type": "#microsoft.graph.deviceHealthScriptDailySchedule",
                "interval": 1,
                "time": "08:00:00.0000000",
                "useUtc": False,
            },
        }
    ]

    states = []
    for device in devices:
        software = intune.installed[device]
        output = json.dumps(
            [{"Name": name, "Version": version} for name, version, _ in software],
            separators=(",", ":"),
        )
        states.append({"device": device, "preRemediationDetectionScriptOutput": output})
    intune.add_health_script(
        "Applications installées",
        scripttemplates.render("installed_apps", {"names": []}),
        states=states,
    )

    sizes = ["34.2 GB", "12.8 GB", "51.0 GB", "8.4 GB", "22.7 GB", "96.3 GB", "40.1 GB", "17.5 GB"]
    temps = ["812.0 MB", "1.4 GB", "96.0 MB", "3.2 GB", "540.5 MB", "12.0 MB", "2.1 GB", "77.3 MB"]
    states = [
        {
            "device": device,
            "preRemediationDetectionScriptOutput": (
                f"C:\\Users={sizes[n]}; C:\\Windows\\Temp={temps[n]}; "
                f"D:\\Data={'absent' if n % 3 else '120.4 GB'}"
            ),
        }
        for n, device in enumerate(devices)
    ]
    intune.add_health_script(
        "Espace disque - dossiers",
        scripttemplates.render("folder_size", {"paths": ["C:\\Users", "C:\\Windows\\Temp"]}),
        states=states,
    )

    builds = [
        ("24H2", "26100.4946", "KB5046617", "2026-11-20", 11, False, "Running", "Succeeded"),
        ("24H2", "26100.4946", "KB5046617", "2026-11-21", 10, True, "Running", "Succeeded"),
        ("23H2", "22631.4460", "KB5044285", "2026-10-09", 53, False, "Running", "Failed"),
        ("24H2", "26100.4770", "KB5043080", "2026-09-17", 75, False, "Stopped", "Succeeded"),
        ("24H2", "26100.4946", "KB5046617", "2026-11-19", 12, False, "Running", "Succeeded"),
        ("22H2", "19045.5131", "", "", None, True, "Stopped", ""),
        ("24H2", "26100.4946", "KB5046617", "2026-11-22", 9, False, "Running", "Succeeded"),
        ("24H2", "26100.4946", "KB5046617", "2026-11-20", 11, False, "Running", "Succeeded"),
    ]
    states = []
    for number, device in enumerate(devices):
        version, build, kb, day, since, reboot, wu_status, last = builds[number % len(builds)]
        report = {
            "DisplayVersion": version,
            "Build": build,
            "LastUpdateKB": kb,
            "LastUpdateDate": day,
            "LastUpdateBuild": build if kb else "",
            "DaysSinceLastUpdate": since,
            "RebootPending": reboot,
            "WuauservStartType": "Disabled" if wu_status == "Stopped" else "Manual",
            "WuauservStatus": wu_status,
            "LastResult": last,
            "HotpatchEnrolled": number % 3 == 0,
            "VbsRunning": None if number % 4 == 3 else number % 2 == 0,
        }
        output = json.dumps(report, separators=(",", ":"))
        states.append({"device": device, "preRemediationDetectionScriptOutput": output})
    intune.add_health_script(
        "État de Windows Update",
        scripttemplates.render("windows_update"),
        states=states,
    )

    bios = (
        "Fabricant : Contoso, version du BIOS 1.24.0 du 12/09/2026, démarrage sécurisé activé, "
        "TPM 2.0 prêt, BitLocker actif sur C: (XTS-AES 128), mise à jour du microprogramme "
        "disponible : 1.26.1 (correctif de sécurité, redémarrage nécessaire)."
    )
    intune.add_health_script(
        "Version du BIOS",
        "Write-Output 'BIOS'; exit 0",
        states=[
            {"device": device, "preRemediationDetectionScriptOutput": bios} for device in devices
        ],
    )

    states = []
    for number, device in enumerate(devices):
        if number % 3 == 0:
            states.append(
                {
                    "device": device,
                    "detectionState": "success",
                    "remediationState": "skipped",
                    "preRemediationDetectionScriptOutput": "Temp=0.2 GB; Seuil=2 GB",
                }
            )
        elif number == 4:
            states.append(
                {
                    "device": device,
                    "detectionState": "fail",
                    "remediationState": "scriptError",
                    "preRemediationDetectionScriptOutput": "Temp=3.2 GB; Seuil=2 GB",
                    "remediationScriptError": (
                        "Remove-Item : The process cannot access the file "
                        "'C:\\Windows\\Temp\\setup.log' because it is being used "
                        "by another process."
                    ),
                    "postRemediationDetectionScriptOutput": "Temp=3.1 GB; Seuil=2 GB",
                }
            )
        else:
            states.append(
                {
                    "device": device,
                    "detectionState": "fail",
                    "remediationState": "success",
                    "preRemediationDetectionScriptOutput": f"Temp={2 + number / 2} GB; Seuil=2 GB",
                    "postRemediationDetectionScriptOutput": "Temp=0.1 GB; Seuil=2 GB",
                }
            )
    intune.add_health_script(
        "Nettoyage du dossier Temp",
        "# detection\nexit 0",
        "# remediation\nexit 0",
        states=states,
        description="Empties C:\\Windows\\Temp past 2 GB.",
    )
    intune.add_health_script(
        "Restart stopped Office C2R svc",
        "# Microsoft detection",
        "# Microsoft remediation",
        states=[],
        publisher="Microsoft",
        isGlobalScript=True,
    )


def seed_updates(intune: FakeIntune) -> None:
    """The two winget collectors and what the devices of the fleet reported to them."""
    devices = list(intune.devices)
    now = datetime.now(UTC)

    def stamp(days: float = 0.1) -> str:
        return (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def report(entries: list[list[str]], **extra) -> str:
        data = {"v": 1, "w": "1.9.25200", "u": entries, "n": len(entries), "x": 0, "t": 0}
        return json.dumps({**data, **extra}, separators=(",", ":"))

    npp = ["Notepad++.Notepad++", "8.6", "8.7.4", "Notepad++"]
    chrome = ["Google.Chrome", "131.0.6778.86", "132.0.6834.83", "Google Chrome"]
    zip_ = ["7zip.7zip", "23.01", "24.09", "7-Zip"]
    zoom = ["Zoom.Zoom", "6.2.11", "6.3.0", "Zoom Workplace"]
    machine = [
        (devices[0], report([zip_, chrome]), 0.1),
        (devices[1], report([chrome, npp], t=3), 0.2),
        (devices[2], report([npp, zip_]), 0.1),
        (devices[3], '{"v":1,"e":"no_winget","d":""}', 0.3),
        (devices[4], report([zip_]), 5),
        (devices[5], report([npp, chrome]), 0.1),
        (devices[7], report([chrome]), 0.2),
    ]
    users = [
        (devices[3], report([zoom], us="direction"), 0.1),
        (devices[7], report([zoom]), 0.4),
    ]
    for scope, run_as, rows in (("machine", "system", machine), ("user", "user", users)):
        states = [
            {
                "device": device,
                "preRemediationDetectionScriptOutput": output,
                "lastStateUpdateDateTime": stamp(days),
            }
            for device, output, days in rows
        ]
        if scope == "machine":
            states.append({"device": devices[6], "detectionState": "pending"})
        script = intune.add_health_script(
            f"IntuneAppFastDeploy - winget updates ({scope})",
            scripttemplates.render("winget_updates", {"scope": scope}),
            states=states,
            runAsAccount=run_as,
            publisher="IntuneAppFastDeploy",
        )
        intune.health_assignments[script["id"]] = [
            {
                "id": f"w-{scope}",
                "@odata.type": "#microsoft.graph.deviceHealthScriptAssignment",
                "target": {"@odata.type": "#microsoft.graph.allDevicesAssignmentTarget"},
                "runRemediationScript": False,
                "runSchedule": {
                    "@odata.type": "#microsoft.graph.deviceHealthScriptDailySchedule",
                    "interval": 1,
                    "time": "09:00:00.0000000",
                    "useUtc": False,
                },
            }
        ]


def seed_update_rules(intune: FakeIntune, config_dir: Path, work_dir: Path) -> None:
    """One active update rule with devices in every state, and two ended ones.

    Made through the code that pushes and ends rules, so the stored shapes are the real ones.
    """
    graph = Graph(lambda: "test-token", BASE, transport=intune.transport(), sleep=lambda _: None)
    store = UpdateStore(config_dir)
    devices = list(intune.devices.values())
    admin = "admin@example.test"

    def push(package_id: str, scope: str, target: str, name: str, picked: list[dict]) -> str:
        item = updatepush.PushItem(package_id, scope, target, name, tuple(picked))
        result = updatepush.push_package(
            graph,
            store,
            item,
            admin,
            work_dir / "demo-push",
            ObjectIds(graph),
            lambda _: None,
            lambda *_: None,
        )
        return result["rule_id"]

    def backdate(rule_id: str, days: int) -> dict:
        rule = store.get(rule_id)
        stamp = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return store.save({**rule, "created_at": stamp})

    # Ended: every device of the rule updated.
    zoom = push("Zoom.Zoom", "user", "6.3.0", "Zoom Workplace", [devices[3], devices[7]])
    updatepush.finish_update(graph, store, backdate(zoom, 6), admin, "done")
    # Ended: 30 days passed with two devices still pending.
    zip_ = push("7zip.7zip", "machine", "24.09", "7-Zip", [devices[0], devices[2], devices[4]])
    updatepush.finish_update(graph, store, backdate(zip_, 31), admin, "expired", pending=2)

    # Active: Chrome, one device in each state Intune can report.
    picked = [devices[0], devices[1], devices[5], devices[6], devices[7]]
    chrome = push("Google.Chrome", "machine", "132.0.6834.83", "Google Chrome", picked)
    backdate(chrome, 2)
    intune.update_results[chrome] = {
        devices[0]["id"]: "installed",
        devices[1]["id"]: "failed",
        devices[5]["id"]: "notApplicable",
        # devices[7] stays pendingInstall.
    }
    # devices[6] is in the rule but not in its group yet: Intune lists no status for it.
    group = store.get(chrome)["device_group"]
    intune.groups[group["id"]]["members"].discard(intune._object_id(devices[6]["id"]))


def seed_windows_build(intune: FakeIntune) -> None:
    """The Windows catalog and device versions, plus two releases the tool must ignore."""
    now = datetime.now(UTC)
    windowsbuild_data.seed(intune, now)
    ignored = [
        ("KB5071111", 18, 7250, "nonSecurity", "monthly"),
        ("KB5072222", 25, 7300, "security", "outOfBand"),
    ]
    for kb, days, rev, classification, cadence in ignored:
        released = windowsbuild_data.stamp(now, days)
        item = windowsbuild_data.catalog_item(
            kb, released, [windowsbuild_data.revision("24H2", 26100, rev, kb, released)], cadence
        )
        item["classification"] = classification
        intune.windows_update_catalog.append(item)


def seed_directory(intune: FakeIntune) -> None:
    """Groups of the simulated tenant, found by the search of groups by name."""
    names = [
        "Pilot - IT team",
        "Pilote - équipe informatique",
        "Production - Accounting",
        "Production - Reception",
        "Production - Workshop",
        "Shared laptops",
    ]
    for number, name in enumerate(names, start=1):
        intune.directory[f"55555555-5555-5555-5555-{number:012d}"] = name


def demo_permissions(group_picker: bool = False) -> list[str]:
    """What the app registration of the demo grants: everything but the search of groups."""
    granted = [BASE_PERMISSION]
    for feature, permissions in FEATURE_PERMISSIONS.items():
        if feature != "group_picker" or group_picker:
            granted.extend(permissions)
    return granted


def build(
    group_picker: bool = False,
    permissions: list[str] | None = None,
    update_rules: bool = False,
):
    """The demo application. ``permissions`` stands for what Entra grants the person.

    ``update_rules`` adds winget update rules (the demo server has them; tests start without).
    """
    intune = FakeIntune()
    seed(intune)
    seed_devices(intune)
    seed_scripts(intune)
    seed_updates(intune)
    # Windows 11 builds: the catalog and the devices' versions; the policy is left to create.
    seed_windows_build(intune)
    seed_directory(intune)
    # WinRAR stands for an EXE whose uninstaller has no silent mode declared.
    intune.no_silent = {"WinRAR 5.91 (64-bit)"}
    root = Path(tempfile.mkdtemp(prefix="iafd-demo-"))
    settings = Settings(
        tenant_id="demo",
        client_id="demo",
        config_dir=root / "config",
        work_dir=root / "work",
        default_language="fr",
    )
    demo_auth = DemoAuth(demo_permissions(group_picker) if permissions is None else permissions)
    app = create_app(
        settings,
        graph_factory=lambda token: Graph(
            token, BASE, transport=intune.transport(), sleep=lambda _: None
        ),
        auth=demo_auth,
    )
    if update_rules:
        seed_update_rules(intune, settings.config_dir, settings.work_dir)
    # Tests and the screenshot script reach the simulated tenant through these.
    app.state.intune = intune
    app.state.settings = settings
    app.state.demo_auth = demo_auth

    def demo_sync() -> dict:
        """Pretend the devices checked in with Intune (demo only)."""
        intune.sync()
        return {"ok": True}

    # The interface is mounted on "/" and would swallow a route added after it.
    app.add_api_route("/demo/sync", demo_sync, methods=["POST"], include_in_schema=False)
    app.router.routes.insert(0, app.router.routes.pop())

    return app


if __name__ == "__main__":
    uvicorn.run(
        build(
            group_picker=os.environ.get("GROUP_PICKER", "").lower() in ("1", "true"),
            permissions=[BASE_PERMISSION]
            if os.environ.get("LOCKED", "").lower() in ("1", "true")
            else None,
            update_rules=True,
        ),
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "8080")),
        log_level="warning",
    )
