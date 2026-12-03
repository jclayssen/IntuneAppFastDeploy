"""Who signed an installer (Authenticode), to notice when a later version is signed by
someone else.

This reads the signer's certificate from the signature: for an EXE, the security
directory of the PE file (a ``WIN_CERTIFICATE`` holding PKCS#7 SignedData); for an MSI,
the ``\\x05DigitalSignature`` stream. It does **not** verify the signature or the
certificate chain (Windows does that when it runs the file); it gives a stable identity
to pin: the subject and the SHA-256 of the public key. A file with no signature gives
None, so does one whose signature cannot be read.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

import olefile
import pefile
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, pkcs7
from cryptography.x509.oid import ExtendedKeyUsageOID

log = logging.getLogger("iafd.signature")

MAX_SIGNATURE = 1024 * 1024
_PKCS_SIGNED_DATA = 0x0002
_SECURITY = pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_SECURITY"]
MSI_STREAM = "\x05DigitalSignature"


@dataclass(frozen=True)
class Signer:
    subject: str
    issuer: str
    spki_sha256: str  # the public key: unchanged when a certificate is renewed with the same key
    not_after: str


def _is_code_signing(cert: x509.Certificate) -> bool:
    try:
        usages = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    except x509.ExtensionNotFound:
        return False
    try:
        is_ca = cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    except x509.ExtensionNotFound:
        is_ca = False
    return ExtendedKeyUsageOID.CODE_SIGNING in usages and not is_ca


def signer_of(der: bytes) -> Signer | None:
    """The code-signing certificate of a PKCS#7 SignedData: the one that is not a CA, has
    the code-signing usage, and issued no other certificate of the bag."""
    try:
        certs = pkcs7.load_der_pkcs7_certificates(der)
    except ValueError:
        return None
    signing = [cert for cert in certs if _is_code_signing(cert)]
    issuers = {cert.issuer for cert in certs}
    leaves = [cert for cert in signing if cert.subject not in issuers] or signing
    if not leaves:
        return None
    cert = leaves[0]
    key = cert.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return Signer(
        subject=cert.subject.rfc4514_string()[:500],
        issuer=cert.issuer.rfc4514_string()[:500],
        spki_sha256=hashlib.sha256(key).hexdigest(),
        not_after=cert.not_valid_after_utc.date().isoformat(),
    )


def _pe_blob(path: Path) -> bytes | None:
    try:
        pe = pefile.PE(str(path), fast_load=True)
    except pefile.PEFormatError:
        return None
    try:
        directory = pe.OPTIONAL_HEADER.DATA_DIRECTORY[_SECURITY]
        offset, size = directory.VirtualAddress, directory.Size  # a file offset here
    except (AttributeError, IndexError):
        return None
    finally:
        pe.close()
    if not offset or not 8 < size <= MAX_SIGNATURE:
        return None
    with path.open("rb") as file:
        file.seek(offset)
        header = file.read(8)
        if len(header) < 8:
            return None
        length = int.from_bytes(header[:4], "little")
        kind = int.from_bytes(header[6:8], "little")
        if kind != _PKCS_SIGNED_DATA or not 8 < length <= size:
            return None
        return file.read(length - 8)


def _msi_blob(path: Path) -> bytes | None:
    try:
        if not olefile.isOleFile(str(path)):
            return None
        with olefile.OleFileIO(str(path)) as ole:
            if not ole.exists(MSI_STREAM) or ole.get_size(MSI_STREAM) > MAX_SIGNATURE:
                return None
            return ole.openstream(MSI_STREAM).read(MAX_SIGNATURE)
    except OSError:
        return None


def signer(path: Path, kind: str) -> Signer | None:
    """The signer of an ``msi`` or ``exe`` file, or None (unsigned or unreadable)."""
    try:
        blob = _msi_blob(path) if kind == "msi" else _pe_blob(path)
    except (OSError, ValueError) as exc:
        log.warning("signature of %s not read: %s", path.name, type(exc).__name__)
        return None
    return signer_of(blob) if blob else None
