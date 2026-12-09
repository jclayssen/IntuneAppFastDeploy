"""Microsoft Graph calls for Intune Win32 apps.

Every call uses the signed-in administrator's own token (delegated access):
this tool can never do more than that person can do in the Intune portal.
"""

from __future__ import annotations

import base64
import re
import time
from collections.abc import Callable
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

from . import appmodel
from .intunewin import Package
from .inventory import safe_id

BLOCK_SIZE = 6 * 1024 * 1024
SAS_RENEW_SECONDS = 7 * 60
WIN32_FILTER = "isof('microsoft.graph.win32LobApp')"
CONTENT = "microsoft.graph.win32LobApp/contentVersions"
# Azure Storage, where Intune hands out the upload address of a package.
STORAGE_SUFFIXES = (
    ".blob.core.windows.net",
    ".blob.core.usgovcloudapi.net",
    ".blob.core.chinacloudapi.cn",
)
# Asking again is safe for these: the server did nothing, or doing it twice changes nothing.
IDEMPOTENT = {"GET", "HEAD", "PUT", "DELETE"}
# Pages of one list read at most: a nextLink that never ends must not hold a request.
# Well above the largest tenant's device inventory at Graph's page sizes.
MAX_PAGES = 5000
MAX_WAIT = 60
# Seen on a real tenant (December 2026): an application whose scope tags the signed-in
# administrator's role does not cover answers 404 ResourceNotFound, like a deleted one,
# with this in its message. A deleted application answers "App with id '...' not found".
OUT_OF_SCOPE = "tag allowed by the current role"


def _retry_delay(value: str | None, attempt: int) -> float:
    """Seconds to wait, from a Retry-After header in seconds or as an HTTP date."""
    delay = 2.0 * (attempt + 1)
    if value:
        try:
            delay = float(value)
        except ValueError:
            try:
                delay = parsedate_to_datetime(value).timestamp() - time.time()
            except (TypeError, ValueError):
                pass
    return min(max(delay, 1.0), MAX_WAIT)


class GraphError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


def app_not_found(exc: BaseException) -> bool:
    """True when Intune answered that the application does not exist.

    A 404 is not enough: an application outside the scope tags of the signed-in
    administrator answers 404 too. Only the wording of a missing application counts; any
    other wording is not taken as proof that it is gone.
    """
    if not isinstance(exc, GraphError) or exc.status != 404:
        return False
    text = exc.message.casefold()
    return "not found" in text and OUT_OF_SCOPE not in text


class Graph:
    def __init__(
        self,
        token: Callable[[], str],
        base_url: str = "https://graph.microsoft.com/beta",
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._token = token
        self._base = base_url.rstrip("/")
        # False for the tool's own identity (``apponly``): it never deletes anything.
        self.deletes_allowed = True
        self._sleep = sleep
        self._client = httpx.Client(timeout=httpx.Timeout(30, read=120), transport=transport)
        # Azure Storage must never receive the Graph token.
        self._storage = httpx.Client(timeout=httpx.Timeout(30, write=300), transport=transport)

    def close(self) -> None:
        self._client.close()
        self._storage.close()

    # ----------------------------------------------------------------- plumbing

    def request(
        self,
        method: str,
        path: str,
        json: dict | None = None,
        params=None,
        headers: dict | None = None,
    ) -> dict:
        if method.upper() == "DELETE" and not self.deletes_allowed:
            raise GraphError(0, "app_only_no_delete", "")
        if path.startswith("https://"):
            # Only Graph receives the token, whatever a link in an answer says.
            if not path.startswith(f"{self._base}/"):
                raise GraphError(0, "unexpected_link", urlsplit(path).netloc)
            url = path
        else:
            url = f"{self._base}{path}"
        unanswered = False  # a request was sent and got no answer
        for attempt in range(5):
            try:
                response = self._client.request(
                    method,
                    url,
                    json=json,
                    params=params,
                    headers={**(headers or {}), "Authorization": f"Bearer {self._token()}"},
                )
            except httpx.TransportError as exc:
                # No answer. When the connection could not be made nothing was sent, and
                # any request may go again; once sent, only one that does the same twice
                # may (a POST sent again could make a second app). An error that will not
                # pass by itself (unsupported protocol, proxy) is not tried again.
                not_sent = isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
                passing = isinstance(
                    exc, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)
                )
                if passing and (not_sent or method.upper() in IDEMPOTENT) and attempt < 4:
                    unanswered = unanswered or not not_sent
                    self._sleep(_retry_delay(None, attempt))
                    continue
                raise GraphError(0, "unreachable", type(exc).__name__) from exc
            # A 5xx after a POST may come once the app was made: sending it again
            # would make a second one. A 429 means Graph did nothing yet.
            retry = response.status_code == 429 or (
                response.status_code in (502, 503, 504) and method.upper() in IDEMPOTENT
            )
            if retry and attempt < 4:
                self._sleep(_retry_delay(response.headers.get("retry-after"), attempt))
                continue
            break
        if response.status_code == 404 and method.upper() == "DELETE" and unanswered:
            return {}  # sent again after no answer: the first one was applied
        if response.status_code >= 400:
            code, message = str(response.status_code), response.text[:500]
            try:
                error = response.json().get("error", {})
                code, message = error.get("code", code), error.get("message", message)
            except ValueError:
                pass
            raise GraphError(response.status_code, code, message)
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()

    def get_all(self, path: str, params: dict | None = None) -> list[dict]:
        """Every page of a list; past MAX_PAGES the list is refused, not cut short."""
        items: list[dict] = []
        page = self.request("GET", path, params=params)
        for _ in range(MAX_PAGES - 1):
            items.extend(page.get("value", []))
            next_link = page.get("@odata.nextLink")
            if not next_link:
                return items
            page = self.request("GET", next_link)
        items.extend(page.get("value", []))
        if not page.get("@odata.nextLink"):
            return items
        raise GraphError(0, "too_many_pages", path)

    def peek(self, path: str) -> list[dict]:
        """The first item of a list at most: the smallest read of it Graph allows."""
        try:
            page = self.request("GET", path, params={"$top": "1", "$select": "id"})
        except GraphError as exc:
            # Support of query parameters varies between operations: the first page then.
            if exc.status != 400:
                raise
            page = self.request("GET", path)
        return page.get("value", [])[:1]

    # ----------------------------------------------------------------- apps

    def win32_apps(self) -> list[dict]:
        return self.get_all("/deviceAppManagement/mobileApps", {"$filter": WIN32_FILTER})

    def list_apps(self) -> list[dict]:
        apps = self.win32_apps()
        return sorted(
            (appmodel.summarize(app) for app in apps), key=lambda app: app["name"].lower()
        )

    def peek_apps(self) -> list[dict]:
        """One app id at most; Intune answers it only to a person with an Intune role."""
        return self.peek("/deviceAppManagement/mobileApps")

    def get_app(self, app_id: str) -> dict:
        return self.request("GET", f"/deviceAppManagement/mobileApps/{app_id}")

    def app_gone(self, app_id: str) -> bool:
        """True only when Intune says the application does not exist (``app_not_found``).

        False when it is read, or hidden by the administrator's scope tags; any other
        error is raised.
        """
        try:
            self.get_app(app_id)
        except GraphError as exc:
            if app_not_found(exc):
                return True
            if exc.status == 404:
                return False
            raise
        return False

    def create_app(self, body: dict) -> dict:
        return self.request("POST", "/deviceAppManagement/mobileApps", json=body)

    def patch_app(self, app_id: str, body: dict) -> None:
        self.request("PATCH", f"/deviceAppManagement/mobileApps/{app_id}", json=body)

    def delete_app(self, app_id: str) -> None:
        self.request("DELETE", f"/deviceAppManagement/mobileApps/{app_id}")

    def assignments(self, app_id: str) -> list[dict]:
        return self.get_all(f"/deviceAppManagement/mobileApps/{app_id}/assignments")

    def assign(self, app_id: str, assignments: list[dict]) -> None:
        """Replace all the assignments of an app."""
        self.request(
            "POST",
            f"/deviceAppManagement/mobileApps/{app_id}/assign",
            json={"mobileAppAssignments": assignments},
        )

    def relationships(self, app_id: str) -> list[dict]:
        return self.get_all(f"/deviceAppManagement/mobileApps/{app_id}/relationships")

    def update_relationships(self, app_id: str, relationships: list[dict]) -> None:
        self.request(
            "POST",
            f"/deviceAppManagement/mobileApps/{app_id}/updateRelationships",
            json={"relationships": relationships},
        )

    def search_groups(self, query: str) -> list[dict]:
        query = query.replace("'", "''").strip()
        params = {"$select": "id,displayName", "$top": "20", "$orderby": "displayName"}
        if query:
            params["$filter"] = f"startswith(displayName,'{query}')"
        # $filter with $orderby is an advanced query in Entra ID: it needs both of these,
        # or Graph answers Request_UnsupportedQuery.
        params["$count"] = "true"
        result = self.request(
            "GET", "/groups", params=params, headers={"ConsistencyLevel": "eventual"}
        )
        return [{"id": g["id"], "name": g.get("displayName", "")} for g in result.get("value", [])]

    def group_name(self, group_id: str) -> str:
        result = self.request("GET", f"/groups/{group_id}", params={"$select": "displayName"})
        return result.get("displayName", "")

    def device_statuses(self, app_id: str) -> list[dict]:
        """Per-device install state of an app (used for removal results)."""
        return self.get_all(f"/deviceAppManagement/mobileApps/{app_id}/deviceStatuses")

    # ----------------------------------------------------------------- scheduled scripts

    def health_scripts(self) -> list[dict]:
        """Every script Intune runs on a schedule (detection, with or without remediation)."""
        return self.get_all("/deviceManagement/deviceHealthScripts")

    def health_script(self, script_id: str) -> dict:
        return self.request("GET", f"/deviceManagement/deviceHealthScripts/{script_id}")

    def health_script_summary(self, script_id: str) -> dict:
        return self.request("GET", f"/deviceManagement/deviceHealthScripts/{script_id}/runSummary")

    def health_script_states(self, script_id: str) -> list[dict]:
        """What each device last reported, with its name when Graph lets the device be read."""
        path = f"/deviceManagement/deviceHealthScripts/{script_id}/deviceRunStates"
        try:
            return self.get_all(
                path, {"$expand": "managedDevice($select=id,deviceName,userPrincipalName)"}
            )
        except GraphError as exc:
            # Reading the devices may need a permission the scripts do not: go without names.
            if exc.status not in (400, 403):
                raise
            return self.get_all(path)

    def health_script_assignments(self, script_id: str) -> list[dict]:
        return self.get_all(f"/deviceManagement/deviceHealthScripts/{script_id}/assignments")

    def create_health_script(self, body: dict) -> dict:
        return self.request("POST", "/deviceManagement/deviceHealthScripts", json=body)

    def patch_health_script(self, script_id: str, body: dict) -> None:
        self.request("PATCH", f"/deviceManagement/deviceHealthScripts/{script_id}", json=body)

    def delete_health_script(self, script_id: str) -> None:
        self.request("DELETE", f"/deviceManagement/deviceHealthScripts/{script_id}")

    def assign_health_script(self, script_id: str, assignments: list[dict]) -> None:
        """Replace all the assignments of a script."""
        self.request(
            "POST",
            f"/deviceManagement/deviceHealthScripts/{script_id}/assign",
            json={"deviceHealthScriptAssignments": assignments},
        )

    # ----------------------------------------------------------------- Windows builds

    def windows_update_catalog(self) -> list[dict]:
        """Quality updates of the catalog; productRevisions come inline, so the list is plain."""
        return self.get_all("/deviceManagement/windowsUpdateCatalogItems")

    def compliance_policies(self) -> list[dict]:
        return self.get_all("/deviceManagement/deviceCompliancePolicies")

    def peek_compliance_policies(self) -> list[dict]:
        """One policy id at most; Intune answers it only to a person whose role covers them."""
        return self.peek("/deviceManagement/deviceCompliancePolicies")

    def effective_permissions(self) -> dict:
        """The Intune resource actions the person's roles allow, over the whole tenant
        (``scope=''``): ``{"value": [rolePermission]}``."""
        return self.request("GET", "/deviceManagement/getEffectivePermissions(scope='')")

    def compliance_policy(self, policy_id: str) -> dict:
        path = f"/deviceManagement/deviceCompliancePolicies/{safe_id(policy_id)}"
        return self.request("GET", path)

    def create_compliance_policy(self, body: dict) -> dict:
        return self.request("POST", "/deviceManagement/deviceCompliancePolicies", json=body)

    def patch_compliance_policy(self, policy_id: str, ranges: list[dict]) -> None:
        """Change only the build ranges; a derived type needs its @odata.type in the body."""
        path = f"/deviceManagement/deviceCompliancePolicies/{safe_id(policy_id)}"
        body = {
            "@odata.type": "#microsoft.graph.windows10CompliancePolicy",
            "validOperatingSystemBuildRanges": list(ranges),
        }
        self.request("PATCH", path, json=body)

    def compliance_policy_assignments(self, policy_id: str) -> list[dict]:
        path = f"/deviceManagement/deviceCompliancePolicies/{safe_id(policy_id)}/assignments"
        return self.get_all(path)

    def assign_compliance_policy(self, policy_id: str, assignments: list[dict]) -> None:
        """Replace all the assignments of a compliance policy."""
        path = f"/deviceManagement/deviceCompliancePolicies/{safe_id(policy_id)}/assign"
        self.request("POST", path, json={"assignments": assignments})

    # ----------------------------------------------------------------- Entra groups of devices

    def entra_device_object_id(self, azure_ad_device_id: str) -> str | None:
        """The directory object of a device, which is what a group holds as member."""
        if not re.fullmatch(
            r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", azure_ad_device_id
        ):
            return None  # not an identifier: never placed in a filter
        result = self.request(
            "GET",
            "/devices",
            params={"$filter": f"deviceId eq '{azure_ad_device_id}'", "$select": "id"},
        )
        found = result.get("value") or []
        return found[0]["id"] if found else None

    def create_security_group(self, name: str, description: str, nickname: str) -> str:
        group = self.request(
            "POST",
            "/groups",
            json={
                "displayName": name,
                "description": description,
                "mailEnabled": False,
                "mailNickname": nickname,
                "securityEnabled": True,
            },
        )
        return group["id"]

    def add_group_member(self, group_id: str, object_id: str) -> None:
        try:
            self.request(
                "POST",
                f"/groups/{group_id}/members/$ref",
                json={"@odata.id": f"{self._base}/directoryObjects/{object_id}"},
            )
        except GraphError as exc:
            # Already a member: nothing to do.
            if exc.status != 400 or "already exist" not in exc.message.lower():
                raise

    def add_group_members(self, group_id: str, object_ids: list[str]) -> None:
        """Add up to 20 members in one request (``members@odata.bind`` on the group).

        Graph adds none of them when one reference is wrong; when one is already a
        member (400), the ids go in one by one so the others still get in.
        """
        if len(object_ids) > 20:
            raise ValueError("Graph adds at most 20 members in one request")
        if not object_ids:
            return
        try:
            self.request(
                "PATCH",
                f"/groups/{group_id}",
                json={
                    "members@odata.bind": [
                        f"{self._base}/directoryObjects/{object_id}" for object_id in object_ids
                    ]
                },
            )
        except GraphError as exc:
            if exc.status != 400 or "already exist" not in exc.message.lower():
                raise
            for object_id in object_ids:
                self.add_group_member(group_id, object_id)

    def delete_group(self, group_id: str) -> None:
        self.request("DELETE", f"/groups/{group_id}")

    def group_details(self, group_id: str) -> dict:
        """What tells the tool's own groups apart: name, mail nickname, description, kind."""
        return self.request(
            "GET",
            f"/groups/{group_id}",
            params={
                "$select": "id,displayName,mailNickname,description,"
                "securityEnabled,mailEnabled,groupTypes"
            },
        )

    def group_devices(self, group_id: str) -> list[dict]:
        """The devices that are direct members of a group, with their Entra device id."""
        members = self.get_all(
            f"/groups/{group_id}/members", {"$select": "id,deviceId,displayName"}
        )
        return [item for item in members if item.get("@odata.type") == "#microsoft.graph.device"]

    # ----------------------------------------------------------------- device inventory

    def detected_apps(self) -> list[dict]:
        """Every software entry Intune discovered on the devices (all platforms)."""
        path = "/deviceManagement/detectedApps"
        try:
            # Large pages when the service accepts them: a tenant has thousands of rows.
            return self.get_all(path, {"$top": "500"})
        except GraphError as exc:
            if exc.status != 400:
                raise
            return self.get_all(path)

    def detected_app_devices(self, detected_id: str) -> list[dict]:
        return self.get_all(f"/deviceManagement/detectedApps/{detected_id}/managedDevices")

    def managed_devices(self) -> list[dict]:
        return self.get_all(
            "/deviceManagement/managedDevices",
            {
                "$filter": "operatingSystem eq 'Windows'",
                "$select": "id,deviceName,userPrincipalName,osVersion,lastSyncDateTime,"
                "manufacturer,model,azureADDeviceId,userDisplayName,emailAddress,skuFamily",
            },
        )

    def device_with_apps(self, device_id: str) -> dict:
        return self.request(
            "GET",
            f"/deviceManagement/managedDevices/{device_id}",
            params={"$expand": "detectedApps"},
        )

    # ----------------------------------------------------------------- content upload

    def _wait_file(self, file_url: str, wanted: str) -> dict:
        """Poll a content file until Intune reports ``<wanted>Success``."""
        for _ in range(120):
            info = self.request("GET", file_url)
            state = info.get("uploadState", "")
            if state == f"{wanted}Success":
                return info
            if state.endswith("Failed") or state.endswith("TimedOut"):
                raise GraphError(500, state, f"Intune reported {state}")
            self._sleep(5)
        raise GraphError(504, "timeout", f"Timed out waiting for {wanted}")

    def upload_content(
        self,
        app_id: str,
        package: Package,
        progress: Callable[[int, int], None] | None = None,
    ) -> str:
        """Send the encrypted package to Intune. Returns the content version id.

        The version still has to be committed on the app (``committedContentVersion``).
        """
        base = f"/deviceAppManagement/mobileApps/{app_id}/{CONTENT}"
        version = self.request("POST", base, json={})["id"]
        file_entry = self.request(
            "POST",
            f"{base}/{version}/files",
            json={
                "@odata.type": "#microsoft.graph.mobileAppContentFile",
                "name": "IntunePackage.intunewin",
                "size": package.unencrypted_size,
                "sizeEncrypted": package.encrypted_size,
                "manifest": None,
                "isDependency": False,
            },
        )
        file_url = f"{base}/{version}/files/{file_entry['id']}"
        sas_uri = self._wait_file(file_url, "azureStorageUriRequest")["azureStorageUri"]
        self.check_storage_uri(sas_uri)
        self._upload_blocks(package.encrypted_path, sas_uri, file_url, progress)
        self.request(
            "POST",
            f"{file_url}/commit",
            json={
                "fileEncryptionInfo": {
                    "@odata.type": "microsoft.graph.fileEncryptionInfo",
                    **package.encryption_info(),
                }
            },
        )
        self._wait_file(file_url, "commitFile")
        return version

    def _upload_blocks(
        self,
        path: Path,
        sas_uri: str,
        file_url: str,
        progress: Callable[[int, int], None] | None,
    ) -> None:
        total = path.stat().st_size
        block_ids: list[str] = []
        sent = 0
        started = time.monotonic()
        with path.open("rb") as handle:
            index = 0
            while chunk := handle.read(BLOCK_SIZE):
                if time.monotonic() - started > SAS_RENEW_SECONDS:
                    self.request("POST", f"{file_url}/renewUpload", json={})
                    sas_uri = self._wait_file(file_url, "azureStorageUriRenewal")["azureStorageUri"]
                    self.check_storage_uri(sas_uri)
                    started = time.monotonic()
                block_id = base64.b64encode(f"{index:06d}".encode()).decode()
                self._put_storage(
                    f"{sas_uri}&comp=block&blockid={quote(block_id, safe='')}",
                    chunk,
                    {"x-ms-blob-type": "BlockBlob"},
                )
                block_ids.append(block_id)
                index += 1
                sent += len(chunk)
                if progress:
                    progress(sent, total)
        body = (
            '<?xml version="1.0" encoding="utf-8"?><BlockList>'
            + "".join(f"<Latest>{block_id}</Latest>" for block_id in block_ids)
            + "</BlockList>"
        )
        self._put_storage(
            f"{sas_uri}&comp=blocklist", body.encode(), {"Content-Type": "application/xml"}
        )

    @staticmethod
    def check_storage_uri(uri: str) -> None:
        """The package goes to Azure Storage over HTTPS, and nowhere else."""
        parts = urlsplit(str(uri or ""))
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not host.endswith(STORAGE_SUFFIXES) or not parts.query:
            raise GraphError(0, "unexpected_storage", host)

    def _put_storage(self, url: str, content: bytes, headers: dict) -> None:
        for attempt in range(4):
            try:
                response = self._storage.put(url, content=content, headers=headers)
            except httpx.HTTPError:
                if attempt == 3:
                    raise
                self._sleep(2 * (attempt + 1))
                continue
            if response.status_code < 300:
                return
            if response.status_code < 500 or attempt == 3:
                raise GraphError(response.status_code, "storage", response.text[:300])
            self._sleep(2 * (attempt + 1))
