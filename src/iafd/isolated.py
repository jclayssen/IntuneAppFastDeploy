"""Read a file anyone may have built in a process of its own, with a time and memory limit.

The parsers used on installers (olefile for MSI, pefile for EXE) can take time and memory
that grow faster than the file. Run in the server, one slow file would hold a job slot,
and memory every session shares; run apart, it only ends that process. The child is
``python -I -m <module> <path> <memory bytes>``: it sets the memory limit itself (Linux,
where the tool runs), reads the file and prints its answer as JSON.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


class ChildError(Exception):
    """The child failed; the message is its last line on stderr (no path in it)."""


class ChildTimeout(ChildError):
    """The child did not finish in time and was stopped."""


def command(module: str, path: Path, memory_bytes: int) -> list[str]:
    return [sys.executable, "-I", "-m", module, str(path), str(memory_bytes)]


def run(arguments: list[str], seconds: float) -> bytes:
    """Run the child, stopped past ``seconds``; its standard output when it succeeds."""
    try:
        done = subprocess.run(  # noqa: S603 - our own module, the path as one argument
            arguments, capture_output=True, timeout=seconds, check=False
        )
    except subprocess.TimeoutExpired as exc:  # subprocess.run kills the child first
        raise ChildTimeout("took too long") from exc
    if done.returncode != 0:
        lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ChildError(lines[-1][:200] if lines else "")
    return done.stdout


def limit_memory(limit: int, *, heap_only: bool = False) -> None:
    """Cap the memory of this process (Linux, where the tool runs).

    ``heap_only`` caps what the process allocates (``RLIMIT_DATA``), not a file it maps
    read only: an installer mapped whole may be larger than the limit.
    """
    if os.name == "posix":
        import resource

        which = resource.RLIMIT_DATA if heap_only else resource.RLIMIT_AS
        resource.setrlimit(which, (limit, limit))
