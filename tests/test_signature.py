"""Who signed an installer: read from the PKCS#7 SignedData, never verified here."""

import datetime
import struct

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, pkcs7
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from iafd.signature import Signer, signer, signer_of
from iafd.sources import SourceError

NOW = datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC)


def certificate(name, key, issuer_name, issuer_key, *, ca=False, usage=None):
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
        .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_name)]))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(NOW)
        .not_valid_after(NOW + datetime.timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    )
    if usage:
        builder = builder.add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
    return builder.sign(issuer_key, hashes.SHA256())


def signed_data():
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = certificate("Test Root CA", ca_key, "Test Root CA", ca_key, ca=True)
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    leaf = certificate(
        "Vendor Ltd", leaf_key, "Test Root CA", ca_key, usage=ExtendedKeyUsageOID.CODE_SIGNING
    )
    tsa_key = ec.generate_private_key(ec.SECP256R1())
    tsa = certificate(
        "Timestamps", tsa_key, "Test Root CA", ca_key, usage=ExtendedKeyUsageOID.TIME_STAMPING
    )
    der = (
        pkcs7.PKCS7SignatureBuilder()
        .set_data(b"installer digest")
        .add_signer(leaf, leaf_key, hashes.SHA256())
        .add_certificate(ca)
        .add_certificate(tsa)
        .sign(Encoding.DER, [pkcs7.PKCS7Options.DetachedSignature])
    )
    return der, leaf


def minimal_pe(signature: bytes | None) -> bytes:
    """A PE32 file without sections, whose security directory holds ``signature``."""
    dos = b"MZ" + b"\0" * 58 + struct.pack("<I", 0x40)
    coff = struct.pack("<HHIIIHH", 0x14C, 0, 0, 0, 0, 0xE0, 0x0102)
    optional = bytearray(0xE0)
    struct.pack_into("<H", optional, 0, 0x10B)  # PE32
    struct.pack_into("<I", optional, 32, 0x1000)  # SectionAlignment
    struct.pack_into("<I", optional, 36, 0x200)  # FileAlignment
    struct.pack_into("<I", optional, 56, 0x1000)  # SizeOfImage
    struct.pack_into("<I", optional, 60, 0x200)  # SizeOfHeaders
    struct.pack_into("<I", optional, 92, 16)  # NumberOfRvaAndSizes
    body = dos + b"PE\0\0" + coff
    headers_end = len(body) + len(optional)
    padding = b"\0" * (0x200 - headers_end)
    if signature is not None:
        entry = struct.pack("<IHH", 8 + len(signature), 0x0200, 0x0002) + signature
        struct.pack_into("<II", optional, 96 + 4 * 8, 0x200, len(entry))
    else:
        entry = b""
    return body + bytes(optional) + padding + entry


def test_the_signer_is_the_code_signing_certificate_of_the_bag():
    der, leaf = signed_data()
    found = signer_of(der)
    key = leaf.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    import hashlib

    assert found == Signer(
        subject="CN=Vendor Ltd",
        issuer="CN=Test Root CA",
        spki_sha256=hashlib.sha256(key).hexdigest(),
        not_after="2027-12-01",
    )


def test_the_signer_of_a_signed_exe(tmp_path):
    der, _ = signed_data()
    path = tmp_path / "setup.exe"
    path.write_bytes(minimal_pe(der))
    assert signer(path, "exe").subject == "CN=Vendor Ltd"


def test_an_unsigned_or_broken_file_gives_none(tmp_path):
    unsigned = tmp_path / "unsigned.exe"
    unsigned.write_bytes(minimal_pe(None))
    assert signer(unsigned, "exe") is None
    garbage = tmp_path / "garbage.exe"
    garbage.write_bytes(b"MZ" + b"\xff" * 100)
    assert signer(garbage, "exe") is None
    not_ole = tmp_path / "setup.msi"
    not_ole.write_bytes(b"\0" * 100)
    assert signer(not_ole, "msi") is None


def test_a_signature_that_cannot_be_read_is_never_taken_for_unsigned(tmp_path):
    broken = tmp_path / "broken.exe"
    broken.write_bytes(minimal_pe(bytes([0x30, 0x82]) + b"garbage that is not DER"))
    with pytest.raises(SourceError) as caught:
        signer(broken, "exe")
    assert caught.value.code == "error.signature_unreadable"
    cut = tmp_path / "cut.exe"
    der, _ = signed_data()
    cut.write_bytes(minimal_pe(der)[:-50])  # the security directory runs past the end
    with pytest.raises(SourceError):
        signer(cut, "exe")


def test_a_file_signed_twice_gives_the_same_signer_whatever_the_order():
    der, _ = signed_data()
    other, _ = signed_data()
    from cryptography.hazmat.primitives.serialization import pkcs7 as p7

    first = p7.load_der_pkcs7_certificates(der)
    second = p7.load_der_pkcs7_certificates(other)
    one = signer_of(_bag(first + second))
    two = signer_of(_bag(second + first))
    assert one == two


def _bag(certs):
    from cryptography.hazmat.primitives.serialization import pkcs7 as p7

    return p7.serialize_certificates(certs, Encoding.DER)
