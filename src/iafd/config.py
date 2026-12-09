"""Settings, read from environment variables (see ``docker-compose.yml``)."""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .download import parse_networks

# Delegated Microsoft Graph permissions. The Entra app registration decides what the
# tool may do: sign-in asks for what was granted there, and never for a permission by
# name. A section whose permissions are not granted is shown as locked, with the reason.
BASE_PERMISSION = "DeviceManagementApps.ReadWrite.All"  # nothing works without it
FEATURE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "group_picker": ("GroupMember.Read.All",),
    "device_inventory": ("DeviceManagementManagedDevices.Read.All",),
    "device_groups": ("Group.ReadWrite.All", "Device.Read.All"),
    "scripts": ("DeviceManagementScripts.Read.All",),
    "scripts_write": ("DeviceManagementScripts.ReadWrite.All",),
    "updates": (),  # nothing of its own: it reads what the scripts and the inventory hold
    "windows_build": ("DeviceManagementConfiguration.ReadWrite.All",),
    "windows_versions": ("DeviceManagementConfiguration.Read.All",),
    # Automated Win32 applications: the base permissions publish and promote them.
    "automated_apps": (),
    # Reading the person's Intune roles, for the write proof of the settings the
    # automations replay later (``intunerole.require_write_role``). Not a section of the
    # page: without it, and without AUTOMATION_ADMINS, those settings cannot be changed.
    "write_proof": ("DeviceManagementRBAC.Read.All",),
}
# Sections that only make sense with others: they need those sections' permissions too.
FEATURE_NEEDS: dict[str, tuple[str, ...]] = {
    "device_groups": ("device_inventory",),
    "scripts_write": ("scripts",),
    "updates": ("scripts", "device_inventory"),
    "windows_build": ("device_inventory",),
    "windows_versions": ("device_inventory",),
}


def is_granted(permission: str, held: Iterable[str]) -> bool:
    """Whether a permission is held, as itself or as its ReadWrite sibling."""
    names = {name.casefold() for name in held}
    accepted = [permission]
    if permission.endswith(".Read.All"):
        accepted.append(permission.removesuffix("Read.All") + "ReadWrite.All")
    return any(name.casefold() in names for name in accepted)


def missing_permissions(feature: str, held: Iterable[str]) -> list[str]:
    """What a section still lacks, the sections it depends on included."""
    held = list(held)
    needed = dict.fromkeys(_needed_permissions(feature))
    return [permission for permission in needed if not is_granted(permission, held)]


def _needed_permissions(feature: str) -> list[str]:
    """The permissions of the sections a section depends on, then its own."""
    inherited = [
        permission
        for parent in FEATURE_NEEDS.get(feature, ())
        for permission in _needed_permissions(parent)
    ]
    return [*inherited, *FEATURE_PERMISSIONS[feature]]


def features(held: Iterable[str]) -> dict[str, dict]:
    """Each optional section: whether it can be used, and the permissions it lacks."""
    held = list(held)
    described = {}
    for name in FEATURE_PERMISSIONS:
        missing = missing_permissions(name, held)
        described[name] = {"available": not missing, "missing": missing}
    return described


@dataclass
class Settings:
    tenant_id: str = ""
    client_id: str = ""
    client_secret: str = ""
    public_url: str = "http://localhost:8080"
    config_dir: Path = Path("/config")
    work_dir: Path = Path("/tmp/iafd")  # noqa: S108 - private to the container
    max_download_mb: int = 8192
    max_busy_jobs: int = 8
    default_language: str = "en"
    allowed_users: list[str] = field(default_factory=list)
    # Sign-in names allowed to change what the automations do (``intunerole``). Empty:
    # the person's Intune roles decide, read with DeviceManagementRBAC.Read.All.
    automation_admins: list[str] = field(default_factory=list)
    session_hours: int = 12
    keep_versions: int = 2
    # Private networks a download link may reach anyway (a software share), as CIDR.
    download_allowed_networks: tuple[str, ...] = ()
    authority_host: str = "https://login.microsoftonline.com"
    graph_url: str = "https://graph.microsoft.com/beta"

    @classmethod
    def from_env(cls) -> Settings:
        env = os.environ.get
        return cls(
            tenant_id=env("TENANT_ID", "").strip(),
            client_id=env("CLIENT_ID", "").strip(),
            client_secret=env("CLIENT_SECRET", "").strip(),
            public_url=env("PUBLIC_URL", "http://localhost:8080").strip().rstrip("/"),
            config_dir=Path(env("CONFIG_DIR", "/config")),
            work_dir=Path(env("WORK_DIR", "/tmp/iafd")),  # noqa: S108
            max_download_mb=int(env("MAX_DOWNLOAD_MB", "8192")),
            max_busy_jobs=max(1, int(env("MAX_BUSY_JOBS", "8"))),
            default_language=env("DEFAULT_LANGUAGE", "en").strip().lower() or "en",
            allowed_users=[
                user.strip().lower() for user in env("ALLOWED_USERS", "").split(",") if user.strip()
            ],
            automation_admins=[
                user.strip().lower()
                for user in env("AUTOMATION_ADMINS", "").split(",")
                if user.strip()
            ],
            session_hours=int(env("SESSION_HOURS", "12")),
            download_allowed_networks=tuple(
                str(network) for network in parse_networks(env("DOWNLOAD_ALLOWED_NETWORKS", ""))
            ),
            authority_host=env("AUTHORITY_HOST", "https://login.microsoftonline.com").rstrip("/"),
            graph_url=env("GRAPH_URL", "https://graph.microsoft.com/beta").rstrip("/"),
        )

    @property
    def configured(self) -> bool:
        return bool(self.tenant_id and self.client_id)

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def scopes(self) -> list[str]:
        """What sign-in asks for: the permissions consented on the app registration.

        ``.default`` names no permission. A token then carries what an administrator
        granted in Entra, so a missing optional permission cannot make sign-in fail.
        """
        return [f"{self.resource}/.default"]

    @property
    def resource(self) -> str:
        """Microsoft Graph as Entra names it: https://graph.microsoft.com."""
        return "/".join(self.graph_url.split("/")[:3])
