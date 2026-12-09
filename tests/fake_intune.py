"""A tiny in-memory stand-in for the Intune part of Microsoft Graph.

It only checks that the tool sends a coherent sequence of calls. It is not
proof that the real service accepts the same payloads.
"""

from __future__ import annotations

import base64
import itertools
import json
import re
import uuid

import httpx

from iafd.intunerole import WRITE_ACTIONS

BASE = "https://graph.test/beta"
STORAGE = "https://fakeaccount.blob.core.windows.net/container/blob?sig=abc"


class FakeIntune:
    def __init__(self) -> None:
        self.apps: dict[str, dict] = {}
        self.assignments: dict[str, list[dict]] = {}
        self.relationships: dict[str, list[dict]] = {}  # app id -> outgoing (child) links
        self.files: dict[str, dict] = {}
        self.blocks: dict[str, bytes] = {}
        self.committed_blob: bytes | None = None
        self.calls: list[tuple[str, str]] = []
        self.patches: list[dict] = []  # bodies of the PATCH requests on apps, in order
        self.fail_commit = False
        self.devices: dict[str, dict] = {}
        self.installed: dict[str, list[tuple[str, str, str]]] = {}  # device id -> software
        self.removal_results: dict[str, dict[str, str]] = {}  # app id -> device id -> state
        # Update apps: app id -> device id -> installed, failed or notApplicable.
        self.update_results: dict[str, dict[str, str]] = {}
        self.fail_statuses = False
        self.no_silent: set[str] = set()
        self.groups: dict[str, dict] = {}  # group id -> {name, members: set of object ids}
        self.directory: dict[str, str] = {}  # groups of the tenant found by the search: id -> name
        self.unregistered: set[str] = set()  # device ids without an Entra object
        self.health_scripts: dict[str, dict] = {}  # detection / remediation scripts
        self.health_states: dict[str, list[dict]] = {}  # script id -> device run states
        self.health_assignments: dict[str, list[dict]] = {}
        self.refuse_device_expand = False  # Graph refuses to expand the devices
        self.list_without_content = False  # the list leaves the script content out
        self.list_null_content = False  # the list gives the script content as null
        self.unreadable_health_scripts: set[str] = set()  # GET of these and of their states: 500
        self.refuse_health_assign = False
        self.refuse_health_assignments_read = False  # GET of a script's assignments answers 403
        self.refuse_summaries = False
        self.refuse_group_delete = False  # DELETE of a group answers 403
        self.refuse_group_read = False  # GET of a group answers 403
        self.refuse_app_list = False  # the list of applications answers 503
        # Only the list of Win32 apps ($filter) answers 503: the role proof still reads one id.
        self.refuse_win32_list = False
        # The signed-in person holds no Intune role: every Intune request answers 403
        # (Entra, /groups and /devices, still answers).
        self.no_intune_role = False
        # What getEffectivePermissions says the person's roles allow and take away: by
        # default every action the write proof asks for (a read-only role lists fewer).
        self.role_actions: list[str] = [
            action for actions in WRITE_ACTIONS.values() for action in actions
        ]
        self.denied_actions: list[str] = []
        self.refuse_effective_permissions = False  # getEffectivePermissions answers 403
        self.refuse_app_create = False  # POST of an application answers 403
        self.refuse_app_delete = False  # DELETE of an application answers 403
        # Every request about these applications answers 403: a role whose scope covers
        # the others only.
        self.refused_apps: set[str] = set()
        self.refuse_app_patch = False  # PATCH of an application answers 403
        self.fail_assign = False  # assign of an application answers 500
        # updateRelationships answers 403 once this many went through (None: never).
        self.refuse_relationship_update_after: int | None = None
        self.refuse_relationship_update_for: set[str] = set()  # these apps answer 403
        # These apps apply the change, then answer 500 all the same.
        self.error_after_relationship_update_for: set[str] = set()
        self.detected_list_empty = False  # a new tenant: Intune has no software list yet
        self.statuses_not_found = False  # deviceStatuses answers 404 while the app exists
        # Apps outside the scope tags of the signed-in administrator: Intune answers 404 on
        # every request about them, with its own wording, and leaves them out of the list.
        self.out_of_scope: set[str] = set()
        # Devices deviceStatuses leaves out: they have not checked in since the assignment.
        self.unlisted_devices: set[str] = set()
        # Update catalog the demo and the tests fill; nothing is seeded.
        self.windows_update_catalog: list[dict] = []
        self.catalog_page_size = 100
        self.catalog_queries: list[dict] = []  # query string of each catalog request
        # Compliance policies: nothing is seeded.
        self.compliance_policies: dict[str, dict] = {}
        self.compliance_assignments: dict[str, list[dict]] = {}
        self.compliance_requests: list[tuple[str, str, dict]] = []  # method, path, body
        self.refuse_compliance_list = False  # the list of policies answers 503
        self.refuse_compliance_create = False  # POST of a policy answers 403
        self.refuse_compliance_patch = False  # PATCH of a policy answers 403
        self.refuse_compliance_assign = False  # assign of a policy answers 403
        self.refuse_compliance_assignments = False  # reading its assignments answers 403
        self._ids = itertools.count(1)

    def add_app(self, **fields) -> dict:
        app_id = f"app-{next(self._ids)}"
        app = {
            "@odata.type": "#microsoft.graph.win32LobApp",
            "id": app_id,
            "displayName": "App",
            "publisher": "Pub",
            "description": "Desc",
            "isAssigned": False,
            "publishingState": "published",
            "rules": [],
            **fields,
        }
        self.apps[app_id] = app
        self.assignments[app_id] = []
        self.relationships[app_id] = []
        return app

    @staticmethod
    def _check_settings(body: dict) -> None:
        """Types and values the reference gives for the settings a form can change."""
        for prop in (
            "minimumFreeDiskSpaceInMB",
            "minimumMemoryInMB",
            "minimumNumberOfProcessors",
            "minimumCpuSpeedInMHz",
        ):
            value = body.get(prop)
            assert value is None or (type(value) is int and value > 0), (prop, value)
        if "allowAvailableUninstall" in body:
            assert isinstance(body["allowAvailableUninstall"], bool)
        if "minimumSupportedWindowsRelease" in body:
            assert isinstance(body["minimumSupportedWindowsRelease"], str)
        experience = body.get("installExperience")
        if experience is not None:
            assert experience["runAsAccount"] in ("system", "user"), experience
            assert experience.get("deviceRestartBehavior", "allow") in (
                "basedOnReturnCode",
                "allow",
                "suppress",
                "force",
            ), experience
            minutes = experience.get("maxRunTimeInMinutes", 60)
            assert type(minutes) is int and minutes > 0, experience

    def add_device(self, name: str, user: str, software: list[tuple[str, str, str]]) -> dict:
        """A Windows device with (name, version, publisher) entries installed on it."""
        number = len(self.devices) + 1
        device_id = f"dev-{number}"
        self.devices[device_id] = {
            "id": device_id,
            "azureADDeviceId": f"aaaaaaaa-0000-0000-0000-{number:012d}",
            "deviceName": name,
            "userPrincipalName": user,
            "userDisplayName": user.split("@", 1)[0],
            "emailAddress": user,
            "skuFamily": "Enterprise",
            "operatingSystem": "Windows",
            "osVersion": "10.0.26100.2314",
            "manufacturer": "Contoso",
            "model": "Laptop 14",
            "lastSyncDateTime": "2026-11-25T08:15:00Z",
        }
        self.installed[device_id] = software
        return self.devices[device_id]

    # ----------------------------------------------------------------- scheduled scripts

    def add_health_script(
        self,
        name: str,
        detection: str,
        remediation: str = "",
        states: list[dict] | None = None,
        **fields,
    ) -> dict:
        """A script and what each device reported: each state names its ``device`` (an id)
        next to the deviceHealthScriptDeviceState properties."""
        script_id = f"{next(self._ids):08d}-1111-2222-3333-444444444444"

        def encode(text: str) -> str:
            return base64.b64encode(text.encode("utf-8-sig")).decode() if text else ""

        script = {
            "@odata.type": "#microsoft.graph.deviceHealthScript",
            "id": script_id,
            "displayName": name,
            "description": "",
            "publisher": "Contoso IT",
            "version": "1",
            "runAsAccount": "system",
            "runAs32Bit": False,
            "enforceSignatureCheck": False,
            "isGlobalScript": False,
            "deviceHealthScriptType": "deviceHealthScript",
            "lastModifiedDateTime": "2026-11-20T09:00:00Z",
            "detectionScriptContent": encode(detection),
            "remediationScriptContent": encode(remediation),
            **fields,
        }
        self.health_scripts[script_id] = script
        self.health_assignments[script_id] = []
        self.health_states[script_id] = []
        for state in states or []:
            state = dict(state)
            device_id = state.pop("device")
            self.health_states[script_id].append(
                {
                    "id": f"{script_id}:{device_id}",
                    "detectionState": "success",
                    "remediationState": "unknown",
                    "lastStateUpdateDateTime": "2026-11-28T07:30:00Z",
                    "lastSyncDateTime": "2026-11-28T07:29:00Z",
                    "_device": device_id,
                    **state,
                }
            )
        return script

    def _summary(self, script_id: str) -> dict:
        states = self.health_states[script_id]

        def count(key: str, value: str) -> int:
            return sum(1 for state in states if state.get(key) == value)

        return {
            "id": script_id,
            "noIssueDetectedDeviceCount": count("detectionState", "success"),
            "issueDetectedDeviceCount": count("detectionState", "fail"),
            "detectionScriptErrorDeviceCount": count("detectionState", "scriptError"),
            "detectionScriptPendingDeviceCount": count("detectionState", "pending"),
            "issueRemediatedDeviceCount": count("remediationState", "success"),
            "remediationScriptErrorDeviceCount": count("remediationState", "scriptError"),
            "issueReoccurredDeviceCount": 0,
            "lastScriptRunDateTime": max(
                (state["lastStateUpdateDateTime"] for state in states), default=None
            ),
        }

    @staticmethod
    def _check_health_assignment(item: dict) -> None:
        """Shapes the reference gives for deviceHealthScriptAssignment and its schedules."""
        assert item["@odata.type"] == "#microsoft.graph.deviceHealthScriptAssignment", item
        assert isinstance(item["runRemediationScript"], bool), item
        target = item["target"]
        assert target["@odata.type"] in (
            "#microsoft.graph.groupAssignmentTarget",
            "#microsoft.graph.exclusionGroupAssignmentTarget",
            "#microsoft.graph.allDevicesAssignmentTarget",
            "#microsoft.graph.allLicensedUsersAssignmentTarget",
        ), target
        if "Group" in target["@odata.type"]:
            assert re.fullmatch(r"[0-9a-fA-F-]{36}", target["groupId"]), target
        if target["@odata.type"].endswith("exclusionGroupAssignmentTarget"):
            return
        schedule = item["runSchedule"]
        kind = schedule["@odata.type"].removeprefix("#microsoft.graph.deviceHealthScript")
        assert kind in ("RunOnceSchedule", "HourlySchedule", "DailySchedule"), schedule
        assert type(schedule["interval"]) is int and 1 <= schedule["interval"] <= 23
        if kind != "HourlySchedule":
            # TimeOfDay: Graph answers with fractions of a second ("11:58:36.2550000").
            assert re.fullmatch(r"\d{2}:\d{2}:\d{2}(\.\d{1,7})?", schedule["time"]), schedule
            assert isinstance(schedule["useUtc"], bool)
        if kind == "RunOnceSchedule":
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", schedule["date"]), schedule

    @staticmethod
    def _app_not_found(text: str) -> httpx.Response:
        message = json.dumps({"_version": 3, "Message": f"{text} - Operation ID: 0"})
        return httpx.Response(404, json={"error": {"code": "ResourceNotFound", "message": message}})

    def _health(self, request: httpx.Request, path: str) -> httpx.Response:
        method = request.method
        body = json.loads(request.content) if request.content else {}
        missing = httpx.Response(404, json={"error": {"code": "NotFound", "message": path}})
        if path == "":
            if method == "GET":
                scripts = list(self.health_scripts.values())
                if self.list_without_content:
                    scripts = [
                        {k: v for k, v in item.items() if not k.endswith("ScriptContent")}
                        for item in scripts
                    ]
                if self.list_null_content:
                    scripts = [
                        {k: None if k.endswith("ScriptContent") else v for k, v in item.items()}
                        for item in scripts
                    ]
                return httpx.Response(200, json={"value": scripts})
            assert method == "POST"
            for forbidden in ("id", "isGlobalScript", "createdDateTime"):
                assert forbidden not in body, forbidden
            assert body["displayName"] and body["runAsAccount"] in ("system", "user")
            assert base64.b64decode(body["detectionScriptContent"]).strip()
            script = self.add_health_script(body["displayName"], "x")
            script.update(body)
            return httpx.Response(201, json=script)
        match = re.fullmatch(r"/([^/]+)(/.*)?", path)
        script_id, rest = match.group(1), match.group(2) or ""
        script = self.health_scripts.get(script_id)
        if script is None:
            return missing
        if script_id in self.unreadable_health_scripts and method == "GET":
            if rest in ("", "/deviceRunStates"):
                return httpx.Response(500, json={"error": {"code": "Internal", "message": ""}})
        if rest == "" and method == "GET":
            return httpx.Response(200, json=script)
        if rest == "" and method == "PATCH":
            assert body and not script["isGlobalScript"]
            for forbidden in ("id", "isGlobalScript"):
                assert forbidden not in body, forbidden
            script.update(body)
            return httpx.Response(200, json=script)
        if rest == "" and method == "DELETE":
            del self.health_scripts[script_id]
            return httpx.Response(204)
        if rest == "/runSummary":
            if self.refuse_summaries:
                return httpx.Response(503, json={"error": {"code": "Unavailable", "message": ""}})
            return httpx.Response(200, json=self._summary(script_id))
        if rest == "/assignments":
            if self.refuse_health_assignments_read:
                return httpx.Response(403, json={"error": {"code": "Forbidden", "message": ""}})
            return httpx.Response(200, json={"value": self.health_assignments[script_id]})
        if rest == "/assign":
            assert method == "POST"
            if self.refuse_health_assign:
                return httpx.Response(400, json={"error": {"code": "BadRequest", "message": "x"}})
            items = body["deviceHealthScriptAssignments"]
            for item in items:
                self._check_health_assignment(item)
            self.health_assignments[script_id] = [
                {**item, "id": f"{script_id}:{number}"} for number, item in enumerate(items)
            ]
            return httpx.Response(204)
        if rest == "/deviceRunStates":
            expand = request.url.params.get("$expand", "")
            if expand and self.refuse_device_expand:
                return httpx.Response(403, json={"error": {"code": "Forbidden", "message": ""}})
            rows = []
            for state in self.health_states[script_id]:
                row = {key: value for key, value in state.items() if not key.startswith("_")}
                if expand.startswith("managedDevice"):
                    device = self.devices.get(state["_device"], {"id": state["_device"]})
                    row["managedDevice"] = {
                        key: device.get(key) for key in ("id", "deviceName", "userPrincipalName")
                    }
                rows.append(row)
            return httpx.Response(200, json={"value": rows})
        return missing

    # ----------------------------------------------------------------- removals

    def _removal_config(self, app: dict) -> dict | None:
        """Settings embedded in the detection script of a removal application."""
        for rule in app.get("rules", []):
            if rule.get("@odata.type", "").endswith("PowerShellScriptRule"):
                script = base64.b64decode(rule["scriptContent"]).decode("utf-8-sig")
                match = re.search(r"\$ConfigBase64 = '([A-Za-z0-9+/=]+)'", script)
                if match:
                    return json.loads(base64.b64decode(match.group(1)))
        return None

    def _targeted(self, app_id: str) -> bool:
        return any(a.get("intent") == "uninstall" for a in self.assignments.get(app_id, []))

    def _removal_matches(self, app_id: str) -> list[tuple[str, tuple[str, str, str]]]:
        config = self._removal_config(self.apps[app_id])
        if not config or not self._targeted(app_id):
            return []
        names = {name.casefold() for name in config["names"]}
        return [
            (device_id, entry)
            for device_id, software in self.installed.items()
            if self._reached(app_id, device_id)
            for entry in software
            if entry[0].casefold() in names
        ]

    def _reached(self, app_id: str, device_id: str) -> bool:
        """Is this device in one of the targets of the app's uninstall assignments?"""
        for assignment in self.assignments.get(app_id, []):
            if assignment.get("intent") != "uninstall":
                continue
            group = self.groups.get(assignment["target"].get("groupId", ""))
            # "All devices", "all users" and groups the fake knows nothing about reach everyone.
            if group is None or self._object_id(device_id) in group["members"]:
                return True
        return False

    def sync(self) -> None:
        """The devices check in: every targeted removal runs.

        Names listed in ``no_silent`` stand for an EXE without a silent
        uninstaller: they stay, unless the rule carries a command.
        """
        for app_id in list(self.apps):
            config = self._removal_config(self.apps[app_id])
            for device_id, entry in self._removal_matches(app_id):
                stubborn = entry[0] in self.no_silent and not config.get("command")
                self.removal_results.setdefault(app_id, {})[device_id] = (
                    "uninstallFailed" if stubborn else "notInstalled"
                )
                if not stubborn:
                    self.installed[device_id] = [e for e in self.installed[device_id] if e != entry]

    def _update_statuses(self, app_id: str) -> list[dict]:
        """Every device of the groups an update app is required for, pending unless set."""
        by_object = {self._object_id(d): d for d in self.devices}
        reached: set[str] = set()
        for assignment in self.assignments.get(app_id, []):
            group = self.groups.get(assignment["target"].get("groupId", ""))
            if assignment.get("intent") == "required" and group is not None:
                reached.update(by_object[o] for o in group["members"] if o in by_object)
        results = self.update_results.get(app_id, {})
        rows = []
        for device_id in sorted(reached - self.unlisted_devices):
            state = results.get(device_id, "pendingInstall")
            rows.append(
                {
                    "id": f"{app_id}_{device_id}",
                    "deviceId": device_id,
                    "deviceName": self.devices[device_id]["deviceName"],
                    "userPrincipalName": self.devices[device_id]["userPrincipalName"],
                    "installState": state,
                    "errorCode": -2016281112 if state == "failed" else 0,
                    "lastSyncDateTime": "2026-11-26T09:30:00Z",
                }
            )
        return rows

    def _device_statuses(self, app_id: str) -> list[dict]:
        if self.apps[app_id].get("displayName", "").startswith("Update - "):
            return self._update_statuses(app_id)
        results = dict(self.removal_results.get(app_id, {}))
        for device_id, _ in self._removal_matches(app_id):
            results.setdefault(device_id, "installed")  # targeted, has not checked in yet
        return [
            {
                "id": f"{app_id}_{device_id}",
                "deviceId": device_id,
                "deviceName": self.devices[device_id]["deviceName"],
                "userPrincipalName": self.devices[device_id]["userPrincipalName"],
                "installState": state,
                "errorCode": -2016345060 if state == "uninstallFailed" else 0,
                "lastSyncDateTime": "2026-11-26T09:30:00Z",
            }
            for device_id, state in sorted(results.items())
            if device_id not in self.unlisted_devices
        ]

    def _detected(self, device_id: str | None = None) -> list[dict]:
        rows: dict[tuple[str, str, str], list[str]] = {}
        for owner, software in self.installed.items():
            if device_id in (None, owner):
                for entry in software:
                    rows.setdefault(entry, []).append(owner)
        return [
            {
                "id": "det" + str(abs(hash(entry)) % 10**12),
                "displayName": entry[0],
                "version": entry[1],
                "publisher": entry[2],
                "platform": "windows",
                "deviceCount": len(owners),
                "_devices": owners,
            }
            for entry, owners in sorted(rows.items())
        ]

    # ----------------------------------------------------------------- Entra directory

    def _object_id(self, device_id: str) -> str:
        return "obj-" + device_id

    def _directory(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/beta")
        method = request.method
        body = json.loads(request.content) if request.content else {}
        if path == "/devices" and method == "GET":
            wanted = re.fullmatch(r"deviceId eq '([0-9a-f-]{36})'", request.url.params["$filter"])
            assert wanted, "only an exact, well-formed identifier may be searched"
            found = [
                {"id": self._object_id(device_id)}
                for device_id, device in self.devices.items()
                if device["azureADDeviceId"] == wanted.group(1)
                and device_id not in self.unregistered
            ]
            return httpx.Response(200, json={"value": found})
        if path == "/groups" and method == "GET":
            # The only search the tool does: by the start of the name, 20 results, sorted.
            wanted = re.fullmatch(
                r"startswith\(displayName,'(.*)'\)",
                request.url.params.get("$filter", "startswith(displayName,'')"),
            )
            assert wanted, "groups are only searched by the start of their name"
            # Like Entra ID: $filter with $orderby is an "advanced query", refused without
            # ConsistencyLevel: eventual and $count=true.
            advanced = (
                request.headers.get("consistencylevel") == "eventual"
                and request.url.params.get("$count") == "true"
            )
            if (
                "$filter" in request.url.params
                and "$orderby" in request.url.params
                and not advanced
            ):
                return httpx.Response(
                    400,
                    json={
                        "error": {
                            "code": "Request_UnsupportedQuery",
                            "message": "Sorting not supported for current query.",
                        }
                    },
                )
            start = wanted.group(1).replace("''", "'").casefold()
            found = sorted(
                (
                    {"id": group_id, "displayName": name}
                    for group_id, name in self.directory.items()
                    if name.casefold().startswith(start)
                ),
                key=lambda group: group["displayName"].casefold(),
            )
            return httpx.Response(200, json={"value": found[: int(request.url.params["$top"])]})
        if path == "/groups" and method == "POST":
            assert body["securityEnabled"] is True and body["mailEnabled"] is False
            assert re.fullmatch(r"[A-Za-z0-9-]{1,64}", body["mailNickname"])
            group_id = f"44444444-4444-4444-4444-{len(self.groups) + 1:012d}"
            self.groups[group_id] = {
                "name": body["displayName"],
                "nickname": body["mailNickname"],
                "description": body.get("description"),
                # What Entra gives a group created this way: assigned members, no mail.
                "securityEnabled": body["securityEnabled"],
                "mailEnabled": body["mailEnabled"],
                "groupTypes": [],
                "members": set(),
            }
            return httpx.Response(201, json={"id": group_id, **body})
        match = re.fullmatch(r"/groups/([^/]+)/members", path)
        if match and method == "GET" and match.group(1) in self.groups:
            assert "deviceId" in request.url.params["$select"].split(",")
            by_object = {self._object_id(d): device for d, device in self.devices.items()}
            members = [
                {
                    "@odata.type": "#microsoft.graph.device",
                    "id": object_id,
                    "deviceId": by_object[object_id]["azureADDeviceId"],
                    "displayName": by_object[object_id]["deviceName"],
                }
                for object_id in sorted(self.groups[match.group(1)]["members"])
                if object_id in by_object
            ]
            # A person in the group proves that only devices are kept.
            members.append({"@odata.type": "#microsoft.graph.user", "id": "user-1"})
            return httpx.Response(200, json={"value": members})
        match = re.fullmatch(r"/groups/([^/]+)/members/\$ref", path)
        if match and method == "POST" and match.group(1) in self.groups:
            object_id = body["@odata.id"].rsplit("/", 1)[1]
            members = self.groups[match.group(1)]["members"]
            if object_id in members:
                return httpx.Response(
                    400,
                    json={
                        "error": {
                            "code": "Request_BadRequest",
                            "message": "One or more added object references already exist",
                        }
                    },
                )
            members.add(object_id)
            return httpx.Response(204)
        match = re.fullmatch(r"/groups/([^/]+)", path)
        if match and method == "PATCH" and match.group(1) in self.groups:
            bound = body["members@odata.bind"]
            if len(bound) > 20:
                return httpx.Response(
                    400,
                    json={"error": {"code": "Request_BadRequest", "message": "At most 20"}},
                )
            object_ids = [reference.rsplit("/", 1)[1] for reference in bound]
            members = self.groups[match.group(1)]["members"]
            if any(object_id in members for object_id in object_ids):
                return httpx.Response(
                    400,
                    json={
                        "error": {
                            "code": "Request_BadRequest",
                            "message": "One or more added object references already exist",
                        }
                    },
                )
            members.update(object_ids)
            return httpx.Response(204)
        if match and method == "GET":
            group_id = match.group(1)
            if self.refuse_group_read:
                return httpx.Response(403, json={"error": {"code": "Forbidden", "message": path}})
            if group_id in self.groups:
                group = self.groups[group_id]
                found = {
                    "id": group_id,
                    "displayName": group["name"],
                    "mailNickname": group["nickname"],
                    "description": group["description"],
                    "securityEnabled": group["securityEnabled"],
                    "mailEnabled": group["mailEnabled"],
                    "groupTypes": group["groupTypes"],
                }
            elif group_id in self.directory:
                found = {
                    "id": group_id,
                    "displayName": self.directory[group_id],
                    "mailNickname": "x",
                    "description": None,
                    "securityEnabled": True,
                    "mailEnabled": False,
                    "groupTypes": [],
                }
            else:
                found = None
            if found is not None:
                # Like Graph: only the properties asked for.
                wanted = request.url.params.get("$select")
                if wanted:
                    found = {key: found[key] for key in wanted.split(",") if key in found}
                return httpx.Response(200, json=found)
        if match and method == "DELETE" and self.refuse_group_delete:
            return httpx.Response(403, json={"error": {"code": "Forbidden", "message": path}})
        if match and method == "DELETE" and self.groups.pop(match.group(1), None) is not None:
            return httpx.Response(204)
        return httpx.Response(404, json={"error": {"code": "NotFound", "message": path}})

    def _catalog(self, request: httpx.Request) -> httpx.Response:
        """The update catalog, paged with @odata.nextLink like Graph does."""
        assert request.method == "GET"
        self.catalog_queries.append(dict(request.url.params))
        start = int(request.url.params.get("skip", 0))
        end = start + self.catalog_page_size
        answer: dict = {"value": self.windows_update_catalog[start:end]}
        if end < len(self.windows_update_catalog):
            answer["@odata.nextLink"] = (
                f"{BASE}/deviceManagement/windowsUpdateCatalogItems?skip={end}"
            )
        return httpx.Response(200, json=answer)

    @staticmethod
    def _check_compliance_assignment(item: dict) -> None:
        assert item["@odata.type"] == "#microsoft.graph.deviceCompliancePolicyAssignment", item
        target = item["target"]
        assert target["@odata.type"] in (
            "#microsoft.graph.groupAssignmentTarget",
            "#microsoft.graph.exclusionGroupAssignmentTarget",
            "#microsoft.graph.allDevicesAssignmentTarget",
            "#microsoft.graph.allLicensedUsersAssignmentTarget",
        ), target
        if target["@odata.type"].lower().endswith("groupassignmenttarget"):
            assert re.fullmatch(r"[0-9a-fA-F-]{36}", target.get("groupId", "")), target

    def _compliance(self, request: httpx.Request, path: str) -> httpx.Response:
        method = request.method
        body = json.loads(request.content) if request.content else {}
        self.compliance_requests.append((method, request.url.path.removeprefix("/beta"), body))
        denied = httpx.Response(403, json={"error": {"code": "Forbidden", "message": path}})
        if path == "":
            if method == "GET" and self.refuse_compliance_list:
                return httpx.Response(503, json={"error": {"code": "Unavailable", "message": ""}})
            if method == "GET":
                return httpx.Response(200, json={"value": list(self.compliance_policies.values())})
            assert method == "POST"
            if self.refuse_compliance_create:
                return denied
            for forbidden in ("id", "createdDateTime"):
                assert forbidden not in body, forbidden
            for required in ("@odata.type", "displayName", "scheduledActionsForRule"):
                assert body.get(required), required
            policy_id = str(uuid.uuid4())
            policy = {**body, "id": policy_id, "createdDateTime": "2026-12-01T00:00:00Z"}
            self.compliance_policies[policy_id] = policy
            self.compliance_assignments[policy_id] = []
            return httpx.Response(201, json=policy)
        match = re.fullmatch(r"/([^/]+)(/.*)?", path)
        policy_id, rest = match.group(1), match.group(2) or ""
        policy = self.compliance_policies.get(policy_id)
        if policy is None:
            return httpx.Response(404, json={"error": {"code": "NotFound", "message": path}})
        if rest == "" and method == "GET":
            return httpx.Response(200, json=policy)
        if rest == "" and method == "PATCH":
            if self.refuse_compliance_patch:
                return denied
            assert set(body) == {"@odata.type", "validOperatingSystemBuildRanges"}, body
            assert body["@odata.type"] == "#microsoft.graph.windows10CompliancePolicy", body
            policy.update(body)
            return httpx.Response(200, json=policy)
        if rest == "/assignments" and method == "GET":
            if self.refuse_compliance_assignments:
                return denied
            return httpx.Response(200, json={"value": self.compliance_assignments[policy_id]})
        if rest == "/assign" and method == "POST":
            if self.refuse_compliance_assign:
                return denied
            items = body["assignments"]
            for item in items:
                self._check_compliance_assignment(item)
            self.compliance_assignments[policy_id] = [
                {**item, "id": f"{policy_id}_{number}"} for number, item in enumerate(items)
            ]
            return httpx.Response(200, json={"value": self.compliance_assignments[policy_id]})
        return httpx.Response(404, json={"error": {"code": "NotFound", "message": path}})

    def _effective_permissions(self, request: httpx.Request) -> httpx.Response:
        """The rolePermissions of the signed-in person over the whole tenant."""
        assert request.method == "GET"
        if self.refuse_effective_permissions:
            return self._no_role()
        actions = {
            "allowedResourceActions": list(self.role_actions),
            "notAllowedResourceActions": list(self.denied_actions),
        }
        return httpx.Response(200, json={"value": [{"resourceActions": [actions]}]})

    def _inventory(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/beta/deviceManagement")
        if path.startswith("/deviceHealthScripts"):
            return self._health(request, path.removeprefix("/deviceHealthScripts"))
        if path == "/getEffectivePermissions(scope='')":
            return self._effective_permissions(request)
        if path == "/windowsUpdateCatalogItems":
            return self._catalog(request)
        if path.startswith("/deviceCompliancePolicies"):
            return self._compliance(request, path.removeprefix("/deviceCompliancePolicies"))
        assert request.method == "GET", "the inventory is read-only"
        public = lambda row: {k: v for k, v in row.items() if not k.startswith("_")}  # noqa: E731
        if path == "/detectedApps":
            if self.detected_list_empty:
                return httpx.Response(200, json={"value": []})
            rows = [public(row) for row in self._detected()]
            # An iPhone app proves that other platforms are filtered out.
            rows.append(
                {
                    "id": "ios1",
                    "displayName": "Outlook",
                    "version": "4.1",
                    "platform": "ios",
                    "deviceCount": 3,
                }
            )
            return httpx.Response(200, json={"value": rows})
        match = re.fullmatch(r"/detectedApps/([^/]+)/managedDevices", path)
        if match and self.detected_list_empty:
            # No software list yet, so no entry of it to ask about.
            return httpx.Response(404, json={"error": {"code": "NotFound", "message": path}})
        if match:
            row = next((r for r in self._detected() if r["id"] == match.group(1)), None)
            if row is None:
                return httpx.Response(404, json={"error": {"code": "NotFound", "message": ""}})
            return httpx.Response(200, json={"value": [self.devices[d] for d in row["_devices"]]})
        if path == "/managedDevices":
            assert "Windows" in request.url.params["$filter"]
            return httpx.Response(200, json={"value": list(self.devices.values())})
        match = re.fullmatch(r"/managedDevices/([^/]+)", path)
        if match and match.group(1) in self.devices:
            device = dict(self.devices[match.group(1)])
            if request.url.params.get("$expand") == "detectedApps":
                device["detectedApps"] = [public(row) for row in self._detected(match.group(1))]
            return httpx.Response(200, json=device)
        return httpx.Response(404, json={"error": {"code": "NotFound", "message": path}})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    @staticmethod
    def _no_role() -> httpx.Response:
        """Intune refusing a person who holds none of its roles (not seen on a tenant yet)."""
        return httpx.Response(403, json={"error": {"code": "Forbidden", "message": "no role"}})

    def _with_counts(self, app: dict) -> dict:
        """The app with the supersedence counts Intune computes (as seen on a real tenant):
        ``supersededAppCount`` on the app that supersedes (how many it replaces) and
        ``supersedingAppCount`` on the app replaced (how many replace it)."""

        def supersedence(items: list[dict]) -> list[dict]:
            return [
                i for i in items if i.get("@odata.type") == "#microsoft.graph.mobileAppSupersedence"
            ]

        app_id = app["id"]
        replaces = len(supersedence(self.relationships.get(app_id, [])))
        replaced_by = sum(
            1
            for items in self.relationships.values()
            for item in supersedence(items)
            if item["targetId"] == app_id
        )
        return {**app, "supersededAppCount": replaces, "supersedingAppCount": replaced_by}

    def _relationships_of(self, app_id: str) -> list[dict]:
        result = []
        for item in self.relationships.get(app_id, []):
            target = self.apps.get(item["targetId"], {})
            result.append(
                {
                    **item,
                    "targetType": "child",
                    "targetDisplayName": target.get("displayName", ""),
                    "targetDisplayVersion": target.get("displayVersion", ""),
                }
            )
        for other, items in self.relationships.items():
            for item in items:
                if item["targetId"] == app_id:
                    parent = self.apps.get(other, {})
                    result.append(
                        {
                            **item,
                            "targetId": other,
                            "targetType": "parent",
                            "targetDisplayName": parent.get("displayName", ""),
                            "targetDisplayVersion": parent.get("displayVersion", ""),
                        }
                    )
        return result

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith("https://fakeaccount.blob.core.windows.net/"):
            assert "authorization" not in request.headers
            if "comp=blocklist" in url:
                ids = re.findall(r"<Latest>([^<]+)</Latest>", request.content.decode())
                self.committed_blob = b"".join(self.blocks[i] for i in ids)
            else:
                self.blocks[request.url.params["blockid"]] = request.content
            return httpx.Response(201)

        assert request.headers["authorization"] == "Bearer test-token"
        if request.url.path.startswith(("/beta/groups", "/beta/devices")):
            self.calls.append((request.method, request.url.path.removeprefix("/beta")))
            return self._directory(request)
        if request.url.path.startswith("/beta/deviceManagement/"):
            self.calls.append((request.method, request.url.path.removeprefix("/beta")))
            if self.no_intune_role:
                return self._no_role()
            return self._inventory(request)
        path = request.url.path.removeprefix("/beta/deviceAppManagement/mobileApps")
        self.calls.append((request.method, path))
        if self.no_intune_role:
            return self._no_role()
        body = json.loads(request.content) if request.content else {}
        method = request.method

        if path == "" and method == "GET":
            if self.refuse_app_list or (self.refuse_win32_list and "$filter" in request.url.params):
                return httpx.Response(503, json={"error": {"code": "Unavailable", "message": ""}})
            return httpx.Response(
                200,
                json={
                    "value": [
                        self._with_counts(app)
                        for app_id, app in self.apps.items()
                        if app_id not in self.out_of_scope
                    ]
                },
            )
        if path == "" and method == "POST" and self.refuse_app_create:
            return self._no_role()
        if path == "" and method == "POST":
            for forbidden in ("id", "committedContentVersion", "isAssigned", "detectionRules"):
                assert forbidden not in body, forbidden
            assert body["displayName"] and body["publisher"] and body["description"]
            assert body["rules"], "an app needs a detection rule"
            self._check_settings(body)
            # Graph writes its dates with seven digits of a second.
            app = self.add_app(**body, createdDateTime="2026-11-28T23:10:54.1234567Z")
            return httpx.Response(201, json=app)

        match = re.fullmatch(r"/([^/]+)(/.*)?", path)
        app_id, rest = match.group(1), match.group(2) or ""
        # The two wordings of a real tenant (December 2026), message nested as Intune does.
        if app_id in self.out_of_scope:
            return self._app_not_found(
                "Resource does not contain a tag allowed by the current role."
            )
        if app_id not in self.apps:
            return self._app_not_found(f"App with id '{app_id}' not found.")
        if app_id in self.refused_apps:
            return self._no_role()
        app = self.apps[app_id]

        if rest == "" and method == "GET":
            return httpx.Response(200, json=self._with_counts(app))
        if rest == "" and method == "PATCH":
            if self.refuse_app_patch:
                return httpx.Response(403, json={"error": {"code": "Forbidden", "message": app_id}})
            self.patches.append(body)
            self._check_settings(body)
            app.update(body)
            return httpx.Response(204)
        if rest == "" and method == "DELETE":
            if self.refuse_app_delete:
                return httpx.Response(403, json={"error": {"code": "Forbidden", "message": app_id}})
            if any(i["targetId"] == app_id for items in self.relationships.values() for i in items):
                return httpx.Response(
                    400, json={"error": {"code": "BadRequest", "message": "app is superseded"}}
                )
            # Intune (seen on a real tenant): an app linked by supersedence or dependency,
            # on either side, is not deleted until those links are removed.
            if self.relationships[app_id]:
                return httpx.Response(
                    400, json={"error": {"code": "BadRequest", "message": "app has relationships"}}
                )
            del self.apps[app_id]
            self.relationships.pop(app_id, None)
            return httpx.Response(204)
        if rest == "/deviceStatuses":
            if self.statuses_not_found:
                return httpx.Response(404, json={"error": {"code": "NotFound", "message": rest}})
            if self.fail_statuses:
                return httpx.Response(
                    400, json={"error": {"code": "BadRequest", "message": "report not available"}}
                )
            return httpx.Response(200, json={"value": self._device_statuses(app_id)})
        if rest == "/assignments":
            return httpx.Response(200, json={"value": self.assignments[app_id]})
        if rest == "/assign":
            if self.fail_assign:
                return httpx.Response(500, json={"error": {"code": "Internal", "message": app_id}})
            keys = [
                (a["target"].get("groupId") or a["target"]["@odata.type"])
                for a in body["mobileAppAssignments"]
            ]
            assert len(keys) == len(set(keys)), "duplicate assignment target"
            self.assignments[app_id] = [
                {"id": f"as-{n}", **a} for n, a in enumerate(body["mobileAppAssignments"])
            ]
            app["isAssigned"] = bool(keys)
            return httpx.Response(204)
        if rest == "/relationships":
            return httpx.Response(200, json={"value": self._relationships_of(app_id)})
        if rest == "/updateRelationships":
            if app_id in self.refuse_relationship_update_for:
                return httpx.Response(403, json={"error": {"code": "Forbidden", "message": app_id}})
            if self.refuse_relationship_update_after is not None:
                if self.refuse_relationship_update_after <= 0:
                    return httpx.Response(
                        403, json={"error": {"code": "Forbidden", "message": app_id}}
                    )
                self.refuse_relationship_update_after -= 1
            for item in body["relationships"]:
                assert item["targetId"] in self.apps
            self.relationships[app_id] = body["relationships"]
            if app_id in self.error_after_relationship_update_for:
                self.error_after_relationship_update_for.discard(app_id)
                return httpx.Response(500, json={"error": {"code": "Internal", "message": app_id}})
            return httpx.Response(204)

        content = "/microsoft.graph.win32LobApp/contentVersions"
        if rest == content and method == "POST":
            return httpx.Response(201, json={"id": "1"})
        if rest == f"{content}/1/files" and method == "POST":
            assert body["sizeEncrypted"] > body["size"] > 0
            self.files[app_id] = {
                "id": "file-1",
                "uploadState": "azureStorageUriRequestSuccess",
                "azureStorageUri": STORAGE,
                **body,
            }
            return httpx.Response(201, json=self.files[app_id])
        if rest == f"{content}/1/files/file-1" and method == "GET":
            return httpx.Response(200, json=self.files[app_id])
        if rest == f"{content}/1/files/file-1/commit":
            info = body["fileEncryptionInfo"]
            assert info.pop("@odata.type") == "microsoft.graph.fileEncryptionInfo"
            assert set(info) == {
                "encryptionKey",
                "macKey",
                "initializationVector",
                "mac",
                "profileIdentifier",
                "fileDigest",
                "fileDigestAlgorithm",
            }
            self.encryption = body["fileEncryptionInfo"]
            self.files[app_id]["uploadState"] = (
                "commitFileFailed" if self.fail_commit else "commitFileSuccess"
            )
            return httpx.Response(200)
        return httpx.Response(404, json={"error": {"code": "NotImplemented", "message": path}})
