"""Long tasks (download, upload to Intune) run in a thread and report progress."""

from __future__ import annotations

import re
import secrets
import shutil
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .appmodel import FormError
from .auth import AuthError
from .download import DownloadError
from .graph import GraphError
from .msi import MsiError
from .removal import RemovalError
from .store import StoreError
from .updaterule import UpdateError

# Seconds a job is kept once it last did something or its owner last looked at it, and
# at most since it was created (a page left polling a review must not keep it for good).
JOB_TTL = 6 * 3600
MAX_JOB_AGE = 24 * 3600
# Each job can hold several copies of an installer on disk (see COPIES_ON_DISK).
MAX_JOBS_PER_USER = 3
# Downloads and publications running at once, all people together (MAX_BUSY_JOBS).
MAX_BUSY_JOBS = 8
MIN_FREE_BYTES = 1024**3
# Copies of an installer one job can hold on disk at once: the installer itself, the
# encrypted package for Intune, and either a second package being built (its zip and its
# encrypted copy: the one that also removes the older version) or that second package and
# the .intunewin handed out for a download.
COPIES_ON_DISK = 4
# packaging: a .intunewin is being built for a download (see web.job_intunewin).
BUSY = ("running", "publishing", "packaging")
JOB_ID = re.compile(r"^[A-Za-z0-9_-]{16}$")


class JobLimitError(Exception):
    """Too many jobs at once, or too little room left on the disk."""

    def __init__(self, code: str = "error.too_many_jobs") -> None:
        super().__init__(code)
        self.code = code
        self.detail = ""


@dataclass
class Job:
    id: str
    owner: str
    work_dir: Path
    state: str = "running"  # running | ready | publishing | done | error
    step: str = "step.download"
    steps: list[str] = field(default_factory=list)
    done_bytes: int = 0
    total_bytes: int | None = None
    error: dict | None = None
    result: dict = field(default_factory=dict)
    data: dict = field(default_factory=dict)  # server-side only, never sent to the browser
    created: float = field(default_factory=time.time)
    # Last time the job started, finished or was claimed, or its owner read it: JOB_TTL
    # counts from here, so a long publication that just ended keeps its result.
    active: float = field(default_factory=time.time)
    reserved: int = 0  # bytes of disk this job may still fill, see JobManager.reserve

    def set_step(self, step: str) -> None:
        self.step = step
        self.steps.append(step)
        self.done_bytes, self.total_bytes = 0, None

    def set_progress(self, done: int, total: int | None) -> None:
        self.done_bytes, self.total_bytes = done, total

    def public(self) -> dict:
        return {
            "id": self.id,
            "state": self.state,
            "step": self.step,
            # A copy: the list grows in the job's thread while the answer is being sent.
            "steps": list(self.steps),
            "done_bytes": self.done_bytes,
            "total_bytes": self.total_bytes,
            "error": self.error,
            "result": self.result,
        }


def describe_error(exc: Exception) -> dict:
    """Map an exception to a translation key plus technical detail."""
    if isinstance(exc, DownloadError | AuthError | JobLimitError):
        return {"code": exc.code, "detail": exc.detail}
    if isinstance(exc, RemovalError | UpdateError):
        return {"code": str(exc), "detail": exc.detail}
    if isinstance(exc, FormError):
        return {"code": str(exc), "detail": exc.detail}
    if isinstance(exc, StoreError):
        return {"code": str(exc), "detail": ""}
    if isinstance(exc, MsiError):
        return {"code": "error.bad_msi", "detail": str(exc)}
    if isinstance(exc, GraphError):
        return describe_graph_error(exc)
    # The message may name internal paths: it goes to the server log, not the browser.
    return {"code": "error.unexpected", "detail": type(exc).__name__}


def describe_graph_error(exc: GraphError) -> dict:
    """A Graph failure: its translation key, and the code and message Graph gave."""
    code = "error.graph_forbidden" if exc.status in (401, 403) else "error.graph"
    return {"code": code, "detail": f"{exc.code}: {exc.message}"}


def _expired(job: Job, now: float) -> bool:
    """Nothing done or looked at for JOB_TTL, or created MAX_JOB_AGE ago; never while busy."""
    too_old = job.active < now - JOB_TTL or job.created < now - MAX_JOB_AGE
    return too_old and job.state not in BUSY


def _disk_used(path: Path) -> int:
    """Bytes held by the files under ``path`` (0 once it is gone)."""
    try:
        return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())
    except OSError:
        return 0


class JobManager:
    def __init__(self, work_dir: Path, max_busy_jobs: int = MAX_BUSY_JOBS) -> None:
        self.work_dir = work_dir
        self.max_busy_jobs = max_busy_jobs
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._reserve_lock = threading.Lock()
        # Holds the installers and their keys: private to the account the tool runs as. Only
        # when it is created: a WORK_DIR set by mistake to a shared folder is not changed.
        work_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Remove only directories this process could have created as job workspaces.
        # Never recursively delete WORK_DIR itself: a mistaken WORK_DIR setting must
        # not erase an unrelated directory such as /config or /tmp at startup.
        for child in work_dir.iterdir():
            if JOB_ID.fullmatch(child.name) and child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
        self._stop_sweeper = threading.Event()
        self._sweeper: threading.Thread | None = None

    def start(self) -> None:
        if self._sweeper and self._sweeper.is_alive():
            return
        self._stop_sweeper.clear()
        self._sweeper = threading.Thread(
            target=self._sweep_periodically, daemon=True, name="job-sweeper"
        )
        self._sweeper.start()

    def _sweep_periodically(self) -> None:
        while not self._stop_sweeper.wait(60):
            self.purge()

    def close(self) -> None:
        self._stop_sweeper.set()

    def create(self, owner: str) -> Job:
        self.purge()
        if shutil.disk_usage(self.work_dir).free < MIN_FREE_BYTES:
            raise JobLimitError("error.disk_full")
        with self._lock:
            if sum(job.state in BUSY for job in self._jobs.values()) >= self.max_busy_jobs:
                raise JobLimitError("error.server_busy")
            mine = sorted(
                (job for job in self._jobs.values() if job.owner == owner and job.state != "done"),
                key=lambda job: job.created,
            )
            waiting = [job for job in mine if job.state not in BUSY]
            extra = len(mine) - MAX_JOBS_PER_USER + 1
            if extra > len(waiting):
                raise JobLimitError()
            # Beyond the limit, the oldest jobs nobody is waiting on make room.
            evicted = waiting[: max(extra, 0)]
            for job in evicted:
                self._jobs.pop(job.id, None)
            job_id = secrets.token_urlsafe(12)
            job = Job(id=job_id, owner=owner, work_dir=self.work_dir / job_id)
            self._jobs[job_id] = job
        for old in evicted:
            shutil.rmtree(old.work_dir, ignore_errors=True)
        job.work_dir.mkdir(parents=True, mode=0o700)
        return job

    def reserve(self, job: Job, installer_bytes: int) -> None:
        """Book the disk space ``job`` needs for an installer of ``installer_bytes``.

        Space booked by the other jobs and not filled yet counts as taken, so that
        several large downloads started together cannot fill the disk between them.
        Raises ``JobLimitError("error.disk_full")`` when the space is not there.
        """
        needed = installer_bytes * COPIES_ON_DISK
        with self._reserve_lock:
            with self._lock:
                others = [
                    other
                    for other in self._jobs.values()
                    if other is not job and (other.state in BUSY or other.state == "ready")
                ]
            booked = sum(max(0, other.reserved - _disk_used(other.work_dir)) for other in others)
            own = max(0, needed - _disk_used(job.work_dir))
            if shutil.disk_usage(self.work_dir).free - booked - own < MIN_FREE_BYTES:
                raise JobLimitError("error.disk_full")
            job.reserved = max(job.reserved, needed)

    def claim(self, job: Job, expected: str, state: str) -> bool:
        """Move a job from ``expected`` to ``state``; only one of two callers wins."""
        with self._lock:
            if job.state != expected:
                return False
            job.state = state
            job.active = time.time()
            return True

    def get(self, job_id: str, owner: str) -> Job | None:
        expired = None
        with self._lock:
            job = self._jobs.get(job_id)
            if job and job.owner == owner and _expired(job, time.time()):
                expired = self._jobs.pop(job.id)
            elif not job or job.owner != owner:
                return None
            else:
                job.active = time.time()
        if expired:
            shutil.rmtree(expired.work_dir, ignore_errors=True)
            return None
        return job

    def remove_idle(self, job: Job) -> bool:
        """Remove ``job`` unless it is busy, in one step: False when it was busy."""
        with self._lock:
            if job.state in BUSY:
                return False
            self._jobs.pop(job.id, None)
        shutil.rmtree(job.work_dir, ignore_errors=True)
        return True

    def remove(self, job: Job) -> None:
        with self._lock:
            self._jobs.pop(job.id, None)
        shutil.rmtree(job.work_dir, ignore_errors=True)

    def purge(self) -> None:
        now = time.time()
        with self._lock:
            old = [job for job in self._jobs.values() if _expired(job, now)]
            for job in old:
                self._jobs.pop(job.id, None)
        for job in old:
            shutil.rmtree(job.work_dir, ignore_errors=True)

    def run(self, job: Job, work: Callable[[Job], None], final_state: str, busy_state: str) -> None:
        """Run ``work`` in a thread; any exception becomes a readable job error."""
        job.state = busy_state
        job.error = None
        job.active = time.time()

        def target() -> None:
            try:
                work(job)
                job.state = final_state
            except Exception as exc:  # noqa: BLE001 - reported to the user
                job.error = describe_error(exc)
                if job.error["code"] == "error.unexpected":
                    traceback.print_exc()
                # A failed publish can be retried from the review screen.
                job.state = "ready" if busy_state == "publishing" else "error"
            finally:
                job.active = time.time()
                if job.state in ("done", "error"):
                    shutil.rmtree(job.work_dir, ignore_errors=True)

        threading.Thread(target=target, daemon=True, name=f"job-{job.id}").start()
