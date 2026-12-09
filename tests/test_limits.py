"""Bounds on what an installer, a server, a device or Graph can make the tool spend."""

import contextlib
import json
import socket
import struct
import subprocess
import sys
import threading
import time

import httpcore
import httpx
import pytest
from fastapi.testclient import TestClient

from iafd import analyze as analyze_module
from iafd import appmodel, download, exe, isolated, msi, protected, scriptoutput
from iafd.analyze import analyze
from iafd.download import DownloadError, DownloadResult
from iafd.graph import Graph, GraphError

from .demo import build

FREE = 0xFFFFFFFF
END = 0xFFFFFFFE
FAT = 0xFFFFFFFD


def minimal_ole() -> bytes:
    """An OLE compound file with only its root entry: no MSI table in it."""
    header = bytearray(512)
    header[0:8] = bytes.fromhex("D0CF11E0A1B11AE1")
    struct.pack_into("<HHHHH", header, 24, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<IIII", header, 40, 0, 1, 1, 0)  # dir sectors, FAT sectors, dir start, sig
    struct.pack_into("<IIIII", header, 56, 4096, END, 0, END, 0)
    struct.pack_into("<I", header, 76, 0)  # DIFAT[0]: the FAT is sector 0
    for index in range(1, 109):
        struct.pack_into("<I", header, 76 + 4 * index, FREE)
    fat = bytearray(struct.pack("<II", FAT, END) + struct.pack("<I", FREE) * 126)
    directory = bytearray(512)
    name = "Root Entry".encode("utf-16-le") + b"\x00\x00"
    directory[0 : len(name)] = name
    struct.pack_into("<HBB", directory, 64, len(name), 5, 1)
    struct.pack_into("<III", directory, 68, FREE, FREE, FREE)
    struct.pack_into("<III", directory, 116, END, 0, 0)
    for entry in range(1, 4):
        struct.pack_into("<III", directory, entry * 128 + 68, FREE, FREE, FREE)
    return bytes(header + fat + directory)


# ------------------------------------------- MSI: read apart from the server


def test_an_msi_is_read_in_a_process_of_its_own(tmp_path, caplog):
    """olefile loads the whole directory of a file anyone may have built: a hostile one
    stops that process, not the server with every session and job in it. What the child
    wrote is logged, never shown: the person gets a fixed message."""
    path = tmp_path / "tables.msi"
    path.write_bytes(minimal_ole())

    with caplog.at_level("WARNING", logger="iafd.analysis"):
        with pytest.raises(msi.MsiError) as refused:
            msi.read_properties(path)

    assert str(refused.value) == "the MSI could not be read"
    assert "missing MSI stream" in caplog.text
    assert str(tmp_path) not in caplog.text


def test_reading_an_msi_has_a_time_limit(tmp_path, monkeypatch):
    path = tmp_path / "slow.msi"
    path.write_bytes(minimal_ole())
    monkeypatch.setattr(msi, "PARSE_SECONDS", 0.001)

    with pytest.raises(msi.MsiError, match="too long"):
        msi.read_properties(path)


def test_the_child_process_is_given_the_memory_limit(tmp_path, monkeypatch):
    path = tmp_path / "any.msi"
    path.write_bytes(minimal_ole())
    started = []

    def run(command, seconds):
        started.append((command, seconds))
        return b'{"ProductName": "X"}'

    monkeypatch.setattr(isolated, "run", run)

    assert msi.read_properties(path) == {"ProductName": "X"}
    command, seconds = started[0]
    assert command[1:4] == ["-I", "-m", "iafd.msi"]
    assert command[-2:] == [str(path), str(msi.PARSE_MEMORY_BYTES)]
    assert seconds == msi.PARSE_SECONDS


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the limit is set on Linux")
def test_the_memory_limit_stops_an_allocation_past_it():
    """Reading a small MSI fits in what Python holds already: a large allocation shows it."""
    code = "from iafd import isolated; isolated.limit_memory(256 * 1024**2); bytearray(1024**3)"
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, check=False)

    assert done.returncode != 0
    assert b"MemoryError" in done.stderr


def test_the_properties_of_an_msi_are_clipped_and_its_upgrade_code_checked(tmp_path, monkeypatch):
    path = tmp_path / "long.msi"
    path.write_bytes(b"MSI")
    properties = {
        "ProductName": "N" * 5000,
        "Manufacturer": "M" * 5000,
        "ProductVersion": "1." + "9" * 5000,
        "UpgradeCode": "not a guid\x00",
    }
    monkeypatch.setattr(msi, "read_properties", lambda _: properties)

    result = analyze(DownloadResult(path, "long.msi", 3, "0" * 64, "test"))

    assert len(result.product_name) <= analyze_module.MAX_TEXT
    assert len(result.publisher) <= analyze_module.MAX_TEXT
    assert len(result.version) <= analyze_module.MAX_TEXT
    assert result.msi["upgrade_code"] == ""


def test_the_text_of_an_exe_loses_its_control_characters(tmp_path, monkeypatch):
    """Shown on the review screen and sent to Intune: no escape sequence or line break."""
    path = tmp_path / "setup.exe"
    path.write_bytes(b"MZ")
    info = exe.ExeInfo(
        product_name="Tool\x1b[31m\r\nInjected\x7f",
        publisher="Ac\x00me\x85",
        version="1.2\x0b.3",
    )
    monkeypatch.setattr(exe, "read_exe", lambda _: info)

    result = analyze(DownloadResult(path, "setup.exe", 2, "0" * 64, "t"))

    assert result.product_name == "Tool[31mInjected"
    assert result.publisher == "Acme"
    assert result.version == "1.2.3"


def test_the_text_of_an_msi_loses_its_control_characters_before_it_is_cut(tmp_path, monkeypatch):
    path = tmp_path / "ctl.msi"
    path.write_bytes(b"MSI")
    properties = {"Manufacturer": "\x01" * 5000 + "Acme", "ProductVersion": " 2.0\x00 "}
    monkeypatch.setattr(msi, "read_properties", lambda _: properties)

    result = analyze(DownloadResult(path, "ctl.msi", 3, "0" * 64, "t"))

    assert result.publisher == "Acme"
    assert result.version == "2.0"


def test_a_guid_upgrade_code_is_kept(tmp_path, monkeypatch):
    path = tmp_path / "ok.msi"
    path.write_bytes(b"MSI")
    code = "{23170F69-40C1-2702-0000-000001000000}"
    monkeypatch.setattr(msi, "read_properties", lambda _: {"UpgradeCode": code})

    assert analyze(DownloadResult(path, "ok.msi", 3, "0" * 64, "t")).msi["upgrade_code"] == code


# ------------------------------------------- EXE: read apart from the server


def test_an_exe_is_read_in_a_process_of_its_own(tmp_path, monkeypatch):
    path = tmp_path / "setup.exe"
    path.write_bytes(b"MZ" + b"\x00" * 64)
    started = []
    answer = b'{"product_name": "Tool", "publisher": "Acme", "version": "1.2", '
    answer += b'"architecture": "x64", "installer_type": "nsis"}'

    def run(command, seconds):
        started.append((command, seconds))
        return answer

    monkeypatch.setattr(isolated, "run", run)

    assert exe.read_exe(path) == exe.ExeInfo("Tool", "Acme", "1.2", "x64", "nsis")
    command, seconds = started[0]
    assert command[1:4] == ["-I", "-m", "iafd.exe"]
    assert command[-2:] == [str(path), str(exe.PARSE_MEMORY_BYTES)]
    assert seconds == exe.PARSE_SECONDS


def test_reading_an_exe_has_a_time_limit(tmp_path, monkeypatch):
    """The version resource is parsed in the child: a parse that never ends is stopped
    there, and the analysis goes on without version information."""
    path = tmp_path / "setup.exe"
    path.write_bytes(b"MZ" + b"\x00" * 64)
    slow = (
        "import sys, time\n"
        "from iafd import exe\n"
        "exe._read_here = lambda path: time.sleep(60)\n"
        "sys.exit(exe._child(sys.argv[1:]))\n"
    )

    def command(target):
        return [sys.executable, "-I", "-c", slow, str(target), str(exe.PARSE_MEMORY_BYTES)]

    monkeypatch.setattr(exe, "_command", command)
    monkeypatch.setattr(exe, "PARSE_SECONDS", 2)

    started = time.monotonic()
    assert exe.read_exe(path) == exe.UNREAD
    assert time.monotonic() - started < 20


@pytest.mark.parametrize(
    "answer",
    [
        isolated.ChildError("boom"),
        isolated.ChildTimeout("took too long"),
        b"not json",
        b"[1, 2]",
        b'{"product_name": 5, "architecture": "x64"}',
        b'{"architecture": "sparc"}',
        b'{"architecture": "x64", "installer_type": "evil"}',
        b'{"architecture": "x64", "installer_type": ["nsis"]}',
        b'{"architecture": "x64", "installer_type": 3}',
    ],
)
def test_an_exe_the_child_could_not_read_is_marked_unread(tmp_path, monkeypatch, caplog, answer):
    path = tmp_path / "setup.exe"
    path.write_bytes(b"MZ")

    def run(command, seconds):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(isolated, "run", run)

    with caplog.at_level("WARNING", logger="iafd.analysis"):
        info = exe.read_exe(path)

    assert info == exe.UNREAD
    assert info.unread and info.architecture == ""  # never a silent "x86"
    assert "EXE" in caplog.text and str(tmp_path) not in caplog.text


def test_the_texts_of_the_child_answer_are_cut_and_cleaned(tmp_path, monkeypatch):
    path = tmp_path / "setup.exe"
    path.write_bytes(b"MZ")
    answer = {
        "product_name": "Tool\x1b[31m" + "N" * 1000,
        "publisher": "Ac\x00me\x85",
        "version": "1.2",
        "architecture": "x64",
        "installer_type": None,
    }
    monkeypatch.setattr(isolated, "run", lambda command, seconds: json.dumps(answer).encode())

    info = exe.read_exe(path)

    assert info.product_name == ("Tool[31m" + "N" * 1000)[: exe.MAX_TEXT]
    assert info.publisher == "Acme"
    assert not info.unread


def test_an_unread_exe_is_flagged_on_the_review_screen(tmp_path, monkeypatch):
    path = tmp_path / "setup.exe"
    path.write_bytes(b"MZ")
    monkeypatch.setattr(exe, "read_exe", lambda _: exe.UNREAD)

    result = analyze(DownloadResult(path, "setup.exe", 2, "0" * 64, "t"))

    assert result.unread
    assert result.architecture == "any"  # x86 and x64, the choice left on the form
    new = appmodel.propose_form(result.to_dict(), None)
    assert "warning.exe_unread" in new["warnings"]
    assert new["architecture"] == "any"
    update = appmodel.propose_form(result.to_dict(), {"displayName": "Tool"})
    assert "warning.exe_unread" in update["warnings"]


def test_a_read_exe_is_not_flagged(tmp_path, monkeypatch):
    path = tmp_path / "setup.exe"
    path.write_bytes(b"MZ")
    monkeypatch.setattr(exe, "read_exe", lambda _: exe.ExeInfo("Tool", "Acme", "1", "x64"))

    result = analyze(DownloadResult(path, "setup.exe", 2, "0" * 64, "t"))

    assert not result.unread
    assert "warning.exe_unread" not in appmodel.propose_form(result.to_dict(), None)["warnings"]


def test_the_child_reads_a_file_that_is_not_a_pe(tmp_path):
    path = tmp_path / "empty.exe"
    path.write_bytes(b"")
    assert exe.read_exe(path) == exe.ExeInfo()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the limit is set on Linux")
def test_the_heap_limit_stops_an_allocation_but_not_a_mapped_file(tmp_path):
    """pefile maps the whole installer, which may be larger than the limit: only what the
    parse allocates counts."""
    big = tmp_path / "big.bin"
    with big.open("wb") as handle:
        handle.truncate(512 * 1024**2)
    code = (
        "import mmap, sys\n"
        "from iafd import isolated\n"
        "isolated.limit_memory(256 * 1024**2, heap_only=True)\n"
        "with open(sys.argv[1], 'rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ):\n"
        "    pass\n"
        "print('mapped', flush=True)\n"
        "bytearray(1024**3)\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, str(big)], capture_output=True, check=False
    )

    assert b"mapped" in done.stdout
    assert done.returncode != 0
    assert b"MemoryError" in done.stderr


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_a_child_that_writes_too_much_is_stopped(stream):
    code = (
        f"import sys, time; sys.{stream}.write('x' * 10**7); sys.{stream}.flush(); time.sleep(30)"
    )
    started = time.monotonic()
    with pytest.raises(isolated.ChildError) as refused:
        isolated.run([sys.executable, "-I", "-c", code], 20)
    assert not isinstance(refused.value, isolated.ChildTimeout)
    assert len(str(refused.value)) <= 200
    assert time.monotonic() - started < 15


def test_a_child_gets_a_minimal_environment(monkeypatch):
    monkeypatch.setenv("IAFD_TEST_SECRET", "not for the child")
    code = "import json, os; print(json.dumps(sorted(os.environ)))"

    names = json.loads(isolated.run([sys.executable, "-I", "-c", code], 30))

    assert "IAFD_TEST_SECRET" not in names
    assert set(names) <= {"PATH", "SYSTEMROOT", "TEMP", "TMP", "LC_CTYPE"}


def test_a_child_that_cannot_start_is_a_child_error(tmp_path):
    with pytest.raises(isolated.ChildError):
        isolated.run([str(tmp_path / "missing-program")], 5)


def test_a_child_that_runs_too_long_is_stopped():
    started = time.monotonic()
    with pytest.raises(isolated.ChildTimeout):
        isolated.run([sys.executable, "-I", "-c", "import time; time.sleep(60)"], 1)
    assert time.monotonic() - started < 20


# ------------------------------------------- EXE


def test_the_type_of_an_exe_is_looked_for_at_its_start_and_its_end_only(tmp_path, monkeypatch):
    """Every byte of an installer of several GB, once per signature, held the server."""
    monkeypatch.setattr(exe, "HEAD_BYTES", 1024)
    monkeypatch.setattr(exe, "TAIL_BYTES", 1024)
    pe = type("PE", (), {"sections": []})()
    path = tmp_path / "setup.exe"
    filler = b"\x00" * 5000

    path.write_bytes(b"MZ" + b"NullsoftInst" + filler)
    assert exe._detect_type(path, pe) == "nsis"
    path.write_bytes(b"MZ" + filler + b"NullsoftInst")
    assert exe._detect_type(path, pe) == "nsis"
    path.write_bytes(b"MZ" + filler + b"NullsoftInst" + filler)
    assert exe._detect_type(path, pe) is None


def test_the_type_of_an_exe_keeps_its_order_whatever_comes_first_in_the_file(tmp_path):
    path = tmp_path / "setup.exe"
    pe = type("PE", (), {"sections": []})()
    for content in (
        b"NullsoftInst....Inno Setup Setup Data",
        b"Inno Setup Setup Data..NullsoftInst",
    ):
        path.write_bytes(b"MZ" + content)
        assert exe._detect_type(path, pe) == "inno"


# ------------------------------------------- download from a server that drips


def test_a_download_that_drips_is_stopped_at_its_deadline(tmp_path, monkeypatch):
    """The deadline was checked once per MiB: a byte every few minutes never reached it."""
    pieces = []

    def drip():
        yield b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
        while True:
            pieces.append(1)
            yield b"x"

    def handler(request):
        return httpx.Response(200, content=drip())

    clock = iter(range(0, 10**9, 10))
    monkeypatch.setattr(download.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(download, "DEADLINE_SECONDS", 100)

    with pytest.raises(DownloadError) as refused:
        download.download(
            "https://example.test/a.msi", tmp_path, 10**9, transport=httpx.MockTransport(handler)
        )

    assert refused.value.code == "error.download_slow"
    assert len(pieces) < 100


def test_a_download_in_small_pieces_still_reads_its_first_bytes_whole(tmp_path):
    def pieces():
        for byte in b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"rest":
            yield bytes([byte])

    def handler(request):
        return httpx.Response(200, content=pieces())

    result = download.download(
        "https://example.test/a.msi", tmp_path, 10**6, transport=httpx.MockTransport(handler)
    )

    assert result.file_name.endswith(".msi") and result.size == 12


@contextlib.contextmanager
def interim_server(lifetime: float):
    """A local server that answers ``102 Processing`` again and again, never the headers."""
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(lifetime)
    stop = threading.Event()

    def serve():
        try:
            conn, _ = listener.accept()
        except OSError:
            return
        with conn:
            try:
                conn.recv(65536)
                end = time.monotonic() + lifetime
                while not stop.is_set() and time.monotonic() < end:
                    conn.sendall(b"HTTP/1.1 102 Processing\r\n\r\n")
                    stop.wait(0.05)
            except OSError:
                pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield listener.getsockname()[1]
    finally:
        stop.set()
        thread.join(5)
        listener.close()


def test_the_deadline_covers_the_wait_for_the_headers(tmp_path, monkeypatch):
    """Interim answers each start a new read timeout: only the deadline ends the wait."""
    monkeypatch.setattr(download, "DEADLINE_SECONDS", 0.5)

    with interim_server(lifetime=15) as port:
        started = time.monotonic()
        with pytest.raises(DownloadError) as refused:
            download.download(
                f"http://127.0.0.1:{port}/a.exe",
                tmp_path,
                10**6,
                allowed_networks=["127.0.0.1/32"],
            )
        elapsed = time.monotonic() - started

    assert refused.value.code == "error.download_slow"
    assert elapsed < 5
    assert not list(tmp_path.glob("*"))


@contextlib.contextmanager
def dripping_server(lifetime: float):
    """A local server that sends its headers, then one byte of the body now and then."""
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(lifetime)
    stop = threading.Event()

    def serve():
        try:
            conn, _ = listener.accept()
        except OSError:
            return
        with conn:
            try:
                conn.recv(65536)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\nMZ")
                end = time.monotonic() + lifetime
                while not stop.is_set() and time.monotonic() < end:
                    conn.sendall(b"x")
                    stop.wait(0.05)
            except OSError:
                pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield listener.getsockname()[1]
    finally:
        stop.set()
        thread.join(5)
        listener.close()


def test_a_body_that_drips_over_the_network_is_stopped_at_the_deadline(tmp_path, monkeypatch):
    monkeypatch.setattr(download, "DEADLINE_SECONDS", 0.5)

    with dripping_server(lifetime=15) as port:
        started = time.monotonic()
        with pytest.raises(DownloadError) as refused:
            download.download(
                f"http://127.0.0.1:{port}/a.exe",
                tmp_path,
                10**6,
                allowed_networks=["127.0.0.1/32"],
            )
        elapsed = time.monotonic() - started

    assert refused.value.code == "error.download_slow"
    assert elapsed < 5
    assert not list(tmp_path.glob("*"))


class RecordingStream(httpcore.NetworkStream):
    def __init__(self):
        self.timeouts = []

    def read(self, max_bytes, timeout=None):
        self.timeouts.append(timeout)
        return b"x"

    def write(self, buffer, timeout=None):
        self.timeouts.append(timeout)

    def close(self):
        pass


def test_each_read_and_write_ends_by_the_deadline():
    inner = RecordingStream()
    stream = download._DeadlineStream(inner, time.monotonic() + 10)

    stream.read(10, timeout=120)
    stream.write(b"x", timeout=None)

    assert all(0 < timeout <= 10 for timeout in inner.timeouts)


def test_past_the_deadline_nothing_is_read_or_written():
    inner = RecordingStream()
    stream = download._DeadlineStream(inner, time.monotonic() - 1)

    with pytest.raises(httpcore.ReadTimeout):
        stream.read(10, timeout=120)
    with pytest.raises(httpcore.WriteTimeout):
        stream.write(b"x", timeout=120)
    assert inner.timeouts == []


def test_the_guarded_transport_takes_the_deadline(monkeypatch):
    seen = []

    def guarded(allowed=(), resolve=None, deadline=None):
        seen.append(deadline)
        return httpx.MockTransport(lambda request: httpx.Response(200, content=b"x"))

    monkeypatch.setattr(download, "guarded_transport", guarded)
    from iafd.sources import fetch

    monkeypatch.setattr(fetch, "guarded_transport", guarded)
    before = time.monotonic()
    fetch.Fetcher().get("https://a.example/", {"a.example"}, 10)

    assert len(seen) == 1 and seen[0] is not None
    assert before < seen[0] <= time.monotonic() + fetch.DEADLINE


# ------------------------------------------- uploads


@pytest.fixture
def client():
    with TestClient(build()) as test_client:
        test_client.headers["X-IAFD"] = "1"
        yield test_client


def chunks_recorder():
    read = []

    def chunks():
        read.append(1)
        yield b"x" * 1024

    return read, chunks


def test_an_upload_the_disk_has_no_room_for_is_refused_before_its_body_is_read(client, monkeypatch):
    read, chunks = chunks_recorder()
    monkeypatch.setattr("iafd.web.free_bytes", lambda _path: 10 * 1024**2)

    response = client.post(
        "/api/analyze/upload",
        content=chunks(),
        # Announced well above the limit of a JSON body: still a 507, not a bare 413.
        headers={
            "Content-Type": "multipart/form-data; boundary=b",
            "Content-Length": str(50 * 1024**2),
        },
    )

    assert response.status_code == 507
    assert response.json()["error"]["code"] == "error.disk_full"
    assert read == []


def test_an_upload_gives_its_place_back_when_it_is_done(client, monkeypatch):
    monkeypatch.setattr("iafd.web.UPLOADS_AT_ONCE", 1)

    for _ in range(3):
        response = client.post(
            "/api/analyze/upload", files={"file": ("setup.exe", b"MZ" + b"\x00" * 64)}, data={}
        )
        assert response.status_code == 200, response.text


def test_uploads_beyond_those_at_once_are_refused_before_their_body_is_read(client, monkeypatch):
    read, chunks = chunks_recorder()
    monkeypatch.setattr("iafd.web.UPLOADS_AT_ONCE", 0)

    response = client.post(
        "/api/analyze/upload",
        content=chunks(),
        headers={"Content-Type": "multipart/form-data; boundary=b"},
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "error.server_busy"
    assert read == []


# ------------------------------------------- Graph pages


def test_a_list_that_never_ends_is_refused_after_a_number_of_pages(monkeypatch):
    served = []

    def handler(request):
        served.append(1)
        page = len(served)
        return httpx.Response(
            200,
            json={
                "value": [{"id": str(page)}],
                "@odata.nextLink": f"https://graph.example.test/beta/x?page={page}",
            },
        )

    monkeypatch.setattr("iafd.graph.MAX_PAGES", 5)
    graph = Graph(
        lambda: "t", "https://graph.example.test/beta", transport=httpx.MockTransport(handler)
    )
    try:
        with pytest.raises(GraphError) as refused:
            graph.get_all("/x")
    finally:
        graph.close()

    assert refused.value.code == "too_many_pages"
    assert len(served) == 5


# ------------------------------------------- names and outputs reported by devices


class _CountingGraph:
    """Answers the devices of a detected app, and counts the reads."""

    def __init__(self):
        self.reads = []

    def detected_app_devices(self, detected_id):
        self.reads.append(detected_id)
        return [{"id": f"device-of-{detected_id}"}]


def _versions(count):
    return [
        {"name": "Tool", "versions": [{"id": f"v{n}", "version": f"1.{n}"} for n in range(count)]}
    ]


def test_the_devices_of_a_removal_are_read_for_a_bounded_number_of_versions():
    """A device user can make the inventory list many versions: one Graph read each."""
    from iafd import publish
    from iafd.removal import RemovalError

    graph = _CountingGraph()
    config = {"names": ["Tool"], "versions": {"mode": "any"}}
    found = publish.removal_devices(graph, _versions(publish.MAX_VERSION_READS), None, config)
    assert len(found) == len(graph.reads) == publish.MAX_VERSION_READS
    graph = _CountingGraph()
    with pytest.raises(RemovalError) as caught:
        publish.removal_devices(graph, _versions(publish.MAX_VERSION_READS + 1), None, config)
    assert str(caught.value) == "error.removal_too_many_versions"
    assert graph.reads == []  # refused before the first read


def test_versions_whose_devices_are_known_do_not_count_towards_that_bound():
    from iafd import publish

    graph = _CountingGraph()
    groups = _versions(publish.MAX_VERSION_READS + 5)
    owners = {entry["id"]: [{"id": "pc-" + entry["id"]}] for entry in groups[0]["versions"]}
    config = {"names": ["Tool"], "versions": {"mode": "any"}}
    found = publish.removal_devices(graph, groups, owners, config)
    assert len(found) == publish.MAX_VERSION_READS + 5 and graph.reads == []


def test_a_name_too_long_to_check_counts_as_protected():
    """The built-in patterns are quadratic on very long names; no real name is this long."""
    assert protected.is_protected("x" * (protected.MAX_NAME + 1))
    started = time.monotonic()
    assert protected.is_protected("intel " * 50_000)
    assert time.monotonic() - started < 1


def test_a_deeply_nested_json_output_is_kept_as_text():
    result = scriptoutput.parse("[" * 100_000 + "]" * 100_000)

    assert result["kind"] != "json"
    assert result["raw"]


def test_an_output_longer_than_intune_keeps_is_not_read_as_json():
    long = '{"a": "' + "x" * (scriptoutput.MAX_JSON_CHARS + 10) + '"}'

    assert scriptoutput.parse(long)["kind"] != "json"
