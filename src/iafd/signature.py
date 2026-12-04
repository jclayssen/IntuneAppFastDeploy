"""Who an installer says signed it (Authenticode).

This reads the signer's certificate from the signature: for an EXE, the security
directory of the PE file (a ``WIN_CERTIFICATE`` holding PKCS#7 SignedData); for an MSI,
the ``DigitalSignature`` stream. It gives the subject and the SHA-256 of the public key
of the code-signing certificate found there.

**It verifies nothing**: not the signature, not the file's digest, not the chain.
Certificates are public, so a tampered file can carry the vendor's own certificate and
read the same here. It notices a vendor that changes its certificate, or a file that is
not signed any more; it is not a trust gate. Trusting a file needs the SHA-256 the source
announced, or an Authenticode verification (``osslsigncode``, ``signify``), which the
automations add before they rely on a signer.

A file with no signature gives None; a signature that cannot be read raises
``error.signature_unreadable``, never "unsigned".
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

from .sources import SourceError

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
    certs = pkcs7.load_der_pkcs7_certificates(der)
    signing = [cert for cert in certs if _is_code_signing(cert)]
    issuers = {cert.issuer for cert in certs}
    leaves = [cert for cert in signing if cert.subject not in issuers] or signing
    if not leaves:
        return None
    found = [_describe(cert) for cert in leaves]
    # A file signed twice lists two leaves; the same one is picked whatever their order.
    return min(found, key=lambda item: (item.spki_sha256, item.subject))


def _describe(cert: x509.Certificate) -> Signer:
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
    if not offset or not size:
        return None  # no security directory: not signed
    if not 8 < size <= MAX_SIGNATURE:
        raise ValueError("security directory size")
    with path.open("rb") as file:
        file.seek(offset)
        header = file.read(8)
        if len(header) < 8:
            raise ValueError("security directory past the end of the file")
        length = int.from_bytes(header[:4], "little")
        kind = int.from_bytes(header[6:8], "little")
        if kind != _PKCS_SIGNED_DATA or not 8 < length <= size:
            raise ValueError("not a PKCS#7 signature")
        blob = file.read(length - 8)
        if len(blob) < length - 8:
            raise ValueError("signature cut short")
        return blob


def _msi_blob(path: Path) -> bytes | None:
    if not olefile.isOleFile(str(path)):
        return None
    with olefile.OleFileIO(str(path)) as ole:
        if not ole.exists(MSI_STREAM):
            return None
        if ole.get_size(MSI_STREAM) > MAX_SIGNATURE:
            raise ValueError("signature too large")
        return ole.openstream(MSI_STREAM).read(MAX_SIGNATURE)


def signer(path: Path, kind: str) -> Signer | None:
    """The signer of an ``msi`` or ``exe`` file, or None when it carries no signature."""
    try:
        blob = _msi_blob(path) if kind == "msi" else _pe_blob(path)
        return signer_of(blob) if blob else None
    except Exception as exc:  # pefile, olefile and cryptography each raise their own
        log.warning("signature not read: %s", type(exc).__name__)
        raise SourceError("error.signature_unreadable") from exc
