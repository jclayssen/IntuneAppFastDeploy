"""Run the interface against the in-memory fake Intune, with sign-in bypassed.

For development and screenshots only:  uv run python -m tests.demo

It listens on port 8080; set ``PORT`` to use another one. The demo stands for an app
registration that grants every optional permission but the search of groups by name:
set ``GROUP_PICKER=true`` to grant that one too, or ``LOCKED=true`` to grant none and
see every optional section locked.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import httpx
import uvicorn

from iafd import alertchannels, appmodel, scripttemplates, updatepush, windowsversionsweb
from iafd.auth import Session
from iafd.config import BASE_PERMISSION, FEATURE_PERMISSIONS, Settings
from iafd.devicegroups import ObjectIds
from iafd.graph import Graph
from iafd.store import UpdateStore
from iafd.web import create_app

from . import windowsbuild_data
from .fake_alerts import SmtpServer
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
            "LastUpdateMonth": day[:7],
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


def _version_catalog(intune: FakeIntune, now: datetime) -> None:
    """What the Windows versions sub-tab reads beyond the Windows sub-tab: severities and
    exploited vulnerabilities, an older release, Windows 10's releases, and the end of
    support of each version (23H2 and Windows 10 are past it)."""
    data = windowsbuild_data
    severities = {
        "KB5072033": ((), "important"),
        "KB5070773": (("CVE-2026-41234",), "critical"),
        "KB5066835": (("CVE-2026-38811",), "critical"),
    }
    for item in intune.windows_update_catalog:
        if item.get("kbArticleId") in severities:
            item["cveSeverityInformation"] = data.severity_info(*severities[item["kbArticleId"]])
    old = data.stamp(now, 80)
    revisions = [
        data.revision(v, b, 6584, "KB5065426", old) for v, b in (("24H2", 26100), ("25H2", 26200))
    ]
    intune.windows_update_catalog.append(
        data.catalog_item("KB5065426", old, revisions, severity="important")
    )
    for days, kb, rev in ((5, "KB5072049", 6691), (20, "KB5070789", 6575), (50, "KB5066851", 6456)):
        released = data.stamp(now, days)
        revision = data.revision("22H2", 19045, rev, kb, released, product="Windows 10")
        intune.windows_update_catalog.append(data.catalog_item(kb, released, [revision]))
    for version, days in (
        ("Windows 11, version 23H2", 22),
        ("Windows 11, version 24H2", -315),
        ("Windows 11, version 25H2", -680),
        ("Windows 10, version 22H2", 415),
    ):
        intune.windows_update_catalog.append(data.feature_item(version, data.stamp(now, days)))


# Days since the release of each KB the reports name: the month its title starts with
# (KB5070881 is the hotpatch of the month of KB5070773).
_KB_RELEASED = {
    "KB5072033": 5,
    "KB5070773": 20,
    "KB5070881": 20,
    "KB5070789": 20,
    "KB5066835": 50,
    "KB5065426": 80,
    "KB5060999": 120,
}


def _wu_report(now: datetime, build: str, kb: str, days: int, **fields) -> dict:
    """A Windows Update status report: last update ``kb`` to ``build`` ``days`` ago."""
    released = now - timedelta(days=_KB_RELEASED.get(kb, days))
    return {
        "DisplayVersion": "24H2",
        "Build": build,
        "LastUpdateKB": kb,
        "LastUpdateDate": (now - timedelta(days=days)).strftime("%Y-%m-%d"),
        "LastUpdateMonth": released.strftime("%Y-%m"),
        "LastUpdateBuild": build,
        "DaysSinceLastUpdate": days,
        "RebootPending": False,
        "WuauservStartType": "Manual",
        "WuauservStatus": "Running",
        "LastResult": "Succeeded",
        "HotpatchEnrolled": False,
        "VbsRunning": True,
        **fields,
    }


# The PCs of the Windows versions sub-tab, one per state and flag: name, user, mail login
# (<login>@example.test), edition, build.revision, days since the last sync.
VERSION_PCS = [
    ("PC-VENTE-01", "Camille Durand", "camille.durand", "Enterprise", "26100.7462", 0.3),
    ("PC-VENTE-02", "Lucas Martin", "lucas.martin", "Professional", "26100.7171", 0.5),
    ("PC-VENTE-03", "Inès Moreau", "ines.moreau", "Enterprise", "26100.6899", 1.2),
    # The same person, the address spelled with capitals: copied once.
    ("LAPTOP-MOREAU", "Inès Moreau", "Ines.Moreau", "Professional", "26200.6899", 23),
    ("PC-LOGISTIQUE-01", "Hugo Bernard", "hugo.bernard", "Enterprise", "26200.7462", 0.2),
    ("PC-COMPTA-05", "Élodie Bernard", "elodie.bernard", "Enterprise", "26200.6584", 2),
    # Hotpatch revisions the catalog does not list: with a report (the hotpatch of the month
    # of KB5070773, settled by its title), and without.
    ("PC-DIRECTION-02", "Nathalie Roux", "nathalie.roux", "Enterprise", "26100.7208", 0.4),
    ("PC-DIRECTION-03", "Paul Lefèvre", "paul.lefevre", "Enterprise", "26100.7484", 0.6),
    ("PC-ACCUEIL-02", "Emma Girard", "emma.girard", "Professional", "22631.5472", 1.5),
    ("PC-ENTREPOT-01", "Karim Haddad", "karim.haddad", "Professional", "19045.6575", 0.8),
    # Intune gives the build without its revision; a shared account has no address.
    ("PC-ATELIER-05", "Atelier (compte partagé)", "", "Enterprise", "26100", 0.7),
    # Older than every release the catalog holds: behind by at least all of them.
    ("PC-STOCK-01", "Julie Petit", "julie.petit", "Professional", "26100.1742", 0.9),
    ("SRV-FICHIERS-01", "", "", "ServerDatacenter", "26100.7171", 0.1),
]


def _version_reports(now: datetime) -> dict[str, dict]:
    """The Windows Update status report of each PC of ``VERSION_PCS`` that sent one."""
    wu = partial(_wu_report, now)
    stopped = {"WuauservStartType": "Disabled", "WuauservStatus": "Stopped"}
    return {
        "PC-VENTE-01": wu("26100.7462", "KB5072033", 4),
        # 7462 is installed but waits for a restart: Windows still runs 7171.
        "PC-VENTE-02": wu(
            "26100.7171",
            "KB5072033",
            3,
            LastUpdateBuild="26100.7462",
            RebootPending=True,
            VbsRunning=False,
        ),
        "PC-VENTE-03": wu("26100.6899", "KB5066835", 48, LastResult="Failed"),
        "LAPTOP-MOREAU": wu("26200.6899", "KB5066835", 47, DisplayVersion="25H2"),
        "PC-LOGISTIQUE-01": wu(
            "26200.7462", "KB5072033", 4, DisplayVersion="25H2", HotpatchEnrolled=True
        ),
        "PC-COMPTA-05": wu(
            "26200.6584", "KB5065426", 79, DisplayVersion="25H2", LastResult="Failed", **stopped
        ),
        "PC-DIRECTION-02": wu("26100.7208", "KB5070881", 18, HotpatchEnrolled=True),
        "PC-ACCUEIL-02": wu("22631.5472", "KB5060999", 118, DisplayVersion="23H2"),
        "PC-ENTREPOT-01": wu("19045.6575", "KB5070789", 19, DisplayVersion="22H2"),
        "PC-ATELIER-05": wu("26100.7171", "KB5070773", 18),
    }


def _add_status_reports(intune: FakeIntune, now: datetime, reports: list[tuple]) -> None:
    """(device id, report, age in days) added to the demo's Windows Update status script."""
    script_id = next(
        key
        for key, script in intune.health_scripts.items()
        if windowsversionsweb.is_status_script(script)
    )
    for device_id, report, age in reports:
        updated = windowsbuild_data.stamp(now, age)
        intune.health_states[script_id].append(
            {
                "id": f"{script_id}:{device_id}",
                "detectionState": "success",
                "remediationState": "unknown",
                "lastStateUpdateDateTime": updated,
                "lastSyncDateTime": updated,
                "_device": device_id,
                "preRemediationDetectionScriptOutput": json.dumps(report, separators=(",", ":")),
            }
        )


def seed_windows_versions(intune: FakeIntune, now: datetime) -> None:
    """PCs in every state of the Windows versions sub-tab, most with a status report sent
    when they last synced.

    They go straight into the fake tenant with GUID ids, so their portal link shows (the
    ``dev-N`` ids of ``add_device`` get none). The devices already there sync recently.
    """
    _version_catalog(intune, now)
    for number, device in enumerate(intune.devices.values()):
        device["lastSyncDateTime"] = windowsbuild_data.stamp(now, 0.2 + number / 4)
    sent = _version_reports(now)
    reports = []
    for number, (name, user, login, edition, build, synced) in enumerate(VERSION_PCS, start=1):
        device_id = f"4d2a6f10-7b3c-4e5a-9d1e-{number:012d}"
        email = f"{login}@example.test" if login else ""
        intune.devices[device_id] = {
            "id": device_id,
            "azureADDeviceId": f"bbbbbbbb-0000-0000-0000-{number:012d}",
            "deviceName": name,
            "userPrincipalName": email.lower(),
            "userDisplayName": user,
            "emailAddress": email,
            "skuFamily": edition,
            "operatingSystem": "Windows",
            "osVersion": f"10.0.{build}",
            "manufacturer": "Contoso",
            "model": "Laptop 14" if name.startswith("LAPTOP") else "Desktop 5",
            "lastSyncDateTime": windowsbuild_data.stamp(now, synced),
        }
        if name in sent:
            reports.append((device_id, sent[name], synced))
    _add_status_reports(intune, now, reports)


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
    windows_versions: bool = False,
    demo_alerts: bool = False,
    demo_automations: bool = False,
    app_only: bool = False,
):
    """The demo application. ``permissions`` stands for what Entra grants the person.

    ``update_rules`` adds winget update rules, ``windows_versions`` PCs in every state of the
    Windows versions sub-tab (the demo server has both; tests start without, so the device
    counts of ``windowsbuild_data`` hold). ``demo_alerts`` gives the Notifications page
    channels that answer without leaving the process (the demo server has them; tests read
    the real environment). ``app_only`` gives the tool an identity of its own that the fake
    Intune accepts (``DemoIdentity``); without it the environment decides, as in production.
    """
    intune = FakeIntune()
    seed(intune)
    seed_devices(intune)
    seed_scripts(intune)
    seed_updates(intune)
    # Windows 11 builds: the catalog and the devices' versions; the policy is left to create.
    seed_windows_build(intune)
    if windows_versions:
        seed_windows_versions(intune, datetime.now(UTC))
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
        alert_channels=demo_channels(settings) if demo_alerts else None,
        app_identity=DemoIdentity() if app_only else None,
    )
    if demo_alerts:
        seed_alerts(app.state.notifier)
    if demo_automations:
        from .demo_automations import install

        install(app)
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


class DemoIdentity:
    """The tool's own identity in the demo: set up, with every permission of the sections
    that may act alone, its certificate ending in 300 days."""

    PERMISSIONS = frozenset(
        {"DeviceManagementApps.ReadWrite.All", "GroupMember.Read.All", "Group.ReadWrite.All"}
    )

    def state(self) -> str:
        return "ready"

    def not_after(self):
        return datetime.now(UTC) + timedelta(days=300)

    def describe(self) -> dict:
        return {
            "state": "ready",
            "missing": [],
            "client_id": "00000000-0000-0000-0000-00000000a99f",
            "not_after": self.not_after().isoformat(timespec="seconds"),
        }

    def token(self) -> str:
        return "test-token"  # the only token the fake tenant accepts

    def session(self, automation_id: str) -> Session:
        return Session(
            id=f"app:{automation_id}",
            user_id="",
            user_name=f"app:{automation_id}",
            login=f"app:{automation_id}",
            home_account_id="",
            expires=math.inf,
            permissions=self.PERMISSIONS,
            access_token=self.token(),
            kind="app",
        )


DEMO_ALERT_ENV = {
    "SMTP_HOST": "smtp.contoso.com",
    "SMTP_FROM": "intune-tools@contoso.com",
    "TEAMS_WORKFLOW_URL": "https://prod-00.westeurope.logic.azure.com/workflows/demo/triggers/manual/paths/invoke?sig=demo",
    "NOTIFY_WEBHOOK_URL": "https://n8n.contoso.com/webhook/iafd",
    "NOTIFY_WEBHOOK_SECRET": "demo",
}


def demo_channels(settings: Settings) -> dict:
    """SMTP through a relay, Teams and a signed webhook that accept every message without
    leaving the process; Graph mail is left unset, as a page shows it."""
    accept = httpx.MockTransport(lambda request: httpx.Response(202))
    mail_app = alertchannels.MailApp(settings, DEMO_ALERT_ENV)
    return {
        "smtp": alertchannels.SmtpChannel(mail_app, DEMO_ALERT_ENV, smtp=SmtpServer()),
        "graph_mail": alertchannels.GraphMailChannel(mail_app, BASE, DEMO_ALERT_ENV),
        "teams": alertchannels.TeamsChannel(DEMO_ALERT_ENV, transport=accept),
        "webhook": alertchannels.WebhookChannel(DEMO_ALERT_ENV, transport=accept),
    }


def seed_alerts(notifier) -> None:
    notifier.store.update_settings(
        {
            "channels": {
                "smtp": {"enabled": True, "to": ["it-team@contoso.com"]},
                "teams": {"enabled": True, "events": ["failed"]},
            }
        },
        "admin@contoso.com",
        datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
    )
    notifier.test("teams", "admin@contoso.com")


if __name__ == "__main__":
    uvicorn.run(
        build(
            group_picker=os.environ.get("GROUP_PICKER", "").lower() in ("1", "true"),
            permissions=[BASE_PERMISSION]
            if os.environ.get("LOCKED", "").lower() in ("1", "true")
            else None,
            update_rules=True,
            windows_versions=True,
            demo_alerts=True,
            demo_automations=True,
            app_only=True,
        ),
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "8080")),
        log_level="warning",
    )
