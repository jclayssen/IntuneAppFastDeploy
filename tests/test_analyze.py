import io
import shutil

import pytest

from iafd import exe, msi
from iafd.analyze import analyze
from iafd.download import DownloadResult, adopt_upload


def adopt(sample, name, tmp_path):
    upload = tmp_path / "upload.bin"
    shutil.copy(sample(name), upload)
    return adopt_upload(upload, name, tmp_path)


def test_decode_stream_name():
    assert msi.decode_stream_name("䡀㽿䅤䈯䅦㾲䜱") != ""
    assert msi.decode_stream_name("plain") == "plain"


def test_package_type_mapping():
    assert msi.package_type("1") == "perMachine"
    assert msi.package_type("2") == "dualPurpose"
    assert msi.package_type(None) == "perUser"


def test_architecture_from_template():
    assert msi.architecture_from_template("x64;1033") == "x64"
    assert msi.architecture_from_template("Intel;1033") == "x86"
    assert msi.architecture_from_template("Arm64;0") == "arm64"


def test_not_an_msi(tmp_path):
    path = tmp_path / "fake.msi"
    path.write_bytes(b"not an msi")
    with pytest.raises(msi.MsiError):
        msi.read_properties(path)


def test_garbage_exe_does_not_crash(tmp_path):
    path = tmp_path / "fake.exe"
    path.write_bytes(b"MZ" + b"\x00" * 64)
    assert exe.read_exe(path).version == ""


@pytest.mark.samples
def test_real_msi(sample, tmp_path):
    analysis = analyze(adopt(sample, "7z.msi", tmp_path))
    assert analysis.kind == "msi"
    assert analysis.product_name == "7-Zip 24.08 (x64 edition)"
    assert analysis.publisher == "Igor Pavlov"
    assert analysis.version == "24.08.00.0"
    assert analysis.architecture == "x64"
    assert analysis.msi["product_code"] == "{23170F69-40C1-2702-2408-000001000000}"
    assert analysis.msi["package_type"] == "dualPurpose"
    assert analysis.install_command == 'msiexec /i "7z.msi" /qn /norestart'
    assert analysis.uninstall_command.startswith('msiexec /x "{23170F69')


@pytest.mark.samples
def test_real_exe(sample, tmp_path):
    analysis = analyze(adopt(sample, "7z.exe", tmp_path))
    assert analysis.kind == "exe"
    assert analysis.product_name == "7-Zip"
    assert analysis.version == "24.08"
    assert analysis.architecture == "any"
    assert analysis.install_command == '"7z.exe"'


@pytest.mark.parametrize(
    "code",
    ['{12345678-1234-1234-1234-1234567890AB}" & calc.exe & "', "not-a-guid", ""],
)
def test_a_product_code_that_is_not_a_guid_never_reaches_a_command(tmp_path, monkeypatch, code):
    """The uninstall command runs as SYSTEM on every device: a hostile MSI must not
    write into it through its Property table."""
    path = tmp_path / "evil.msi"
    path.write_bytes(b"MSI")
    properties = {"ProductCode": code, "ProductName": "Evil", "ProductVersion": "1.0"}
    monkeypatch.setattr(msi, "read_properties", lambda _: properties)
    analysis = analyze(DownloadResult(path, "evil.msi", 3, "0" * 64, "test"))
    assert analysis.uninstall_command == ""
    assert analysis.msi["product_code"] == ""


def test_a_valid_product_code_is_kept(tmp_path, monkeypatch):
    path = tmp_path / "ok.msi"
    path.write_bytes(b"MSI")
    code = "{23170F69-40C1-2702-2409-000001000000}"
    monkeypatch.setattr(msi, "read_properties", lambda _: {"ProductCode": code})
    analysis = analyze(DownloadResult(path, "ok.msi", 3, "0" * 64, "test"))
    assert analysis.uninstall_command == f'msiexec /x "{code}" /qn /norestart'


class FakeOle:
    """An OLE file whose streams only have a declared size; reading one is a failure."""

    def __init__(self, sizes):
        self.sizes = sizes
        self.opened = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def listdir(self):
        return [[name] for name in self.sizes]

    def get_size(self, entry):
        return self.sizes[entry[0] if isinstance(entry, list) else entry]

    def openstream(self, entry):
        self.opened.append(entry[0])
        raise AssertionError("an oversized stream was read")


@pytest.mark.parametrize("name", ["!_StringPool", "!_StringData", "!Property"])
def test_an_oversized_msi_table_is_refused_unread(tmp_path, monkeypatch, name):
    sizes = {"!_StringPool": 16, "!_StringData": 16, "!Property": 16}
    sizes[name] = msi.MAX_STREAM_BYTES[name] + 1
    ole = FakeOle(sizes)
    # Only streams before the oversized one may be opened; make those reads succeed.
    ole.openstream = lambda entry: ole.opened.append(entry[0]) or io.BytesIO(b"")
    monkeypatch.setattr(msi.olefile, "isOleFile", lambda _: True)
    monkeypatch.setattr(msi.olefile, "OleFileIO", lambda _: ole)
    monkeypatch.setattr(msi, "decode_stream_name", lambda value: value)

    # The limits apply where the file is read: in the child process (read_properties).
    with pytest.raises(msi.MsiError, match="too large"):
        msi._read_properties_here(tmp_path / "big.msi")
    assert name not in ole.opened
