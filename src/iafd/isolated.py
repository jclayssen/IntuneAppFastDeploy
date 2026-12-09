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
import threading
from pathlib import Path
from typing import IO

# What a child may write: its answer is a small JSON object, its error one short line.
MAX_STDOUT = 64 * 1024
MAX_STDERR = 4 * 1024
# Readers left behind by a child that hands its pipes on are not waited for longer.
JOIN_SECONDS = 5
# The child needs no setting of the server: only what Python needs to start.
_ENV_NAMES = ("PATH", "SYSTEMROOT", "TEMP", "TMP") if os.name == "nt" else ("PATH",)


class ChildError(Exception):
    """The child failed; the message is its last line on stderr (no path in it)."""


class ChildTimeout(ChildError):
    """The child did not finish in time and was stopped."""


def command(module: str, path: Path, memory_bytes: int) -> list[str]:
    return [sys.executable, "-I", "-m", module, str(path), str(memory_bytes)]


def _environment() -> dict[str, str]:
    env = {name: os.environ[name] for name in _ENV_NAMES if name in os.environ}
    if os.name != "nt":
        env["LC_CTYPE"] = "C.UTF-8"
    return env


def _drain(stream: IO[bytes], cap: int, sink: bytearray, over: threading.Event, stop) -> None:
    """Read ``stream`` into ``sink``; past ``cap`` bytes, flag it and stop the child."""
    while chunk := stream.read1(8192):
        if len(sink) + len(chunk) > cap:
            over.set()
            stop()
            return
        sink.extend(chunk)


def run(arguments: list[str], seconds: float) -> bytes:
    """Run the child, stopped past ``seconds`` or past what it may write; its standard
    output when it succeeds."""
    try:
        child = subprocess.Popen(  # noqa: S603 - our own module, the path as one argument
            arguments,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_environment(),
        )
    except OSError as exc:
        raise ChildError("the reader could not be started") from exc
    out, err, over = bytearray(), bytearray(), threading.Event()
    readers = [
        threading.Thread(target=_drain, args=(pipe, cap, sink, over, child.kill), daemon=True)
        for pipe, cap, sink in ((child.stdout, MAX_STDOUT, out), (child.stderr, MAX_STDERR, err))
    ]
    for reader in readers:
        reader.start()
    timed_out = False
    try:
        child.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()
        for reader in readers:
            reader.join(JOIN_SECONDS)
        for pipe in (child.stdout, child.stderr):
            if pipe:
                pipe.close()
    if timed_out:
        raise ChildTimeout("took too long")
    if over.is_set():
        raise ChildError("the reader wrote more than expected")
    if child.returncode != 0:
        lines = err.decode("utf-8", "replace").strip().splitlines()
        raise ChildError(lines[-1][:200] if lines else "")
    return bytes(out)


def limit_memory(limit: int, *, heap_only: bool = False) -> None:
    """Cap the memory of this process (Linux, where the tool runs).

    ``heap_only`` caps what the process allocates (``RLIMIT_DATA``), not a file it maps
    read only: an installer mapped whole may be larger than the limit.
    """
    if os.name == "posix":
        import resource

        which = resource.RLIMIT_DATA if heap_only else resource.RLIMIT_AS
        resource.setrlimit(which, (limit, limit))
