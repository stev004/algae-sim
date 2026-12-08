"""TLS credentials for the SiLA server, kept between restarts.

The SiLA 2 standard expects encrypted connections. The SDK can make a self-signed
certificate at start-up, but a new one every time, so every client would have to
trust a new certificate after each restart. Here the key, certificate and server
UUID are made once and kept in a directory (the device's state directory by
default), so a restarted device is the same server to its clients.

Clients trust ``server.crt``; ``server.key`` never leaves the device and is
written readable by its owner only. This is a self-signed certificate for one lab
machine, not a replacement for a lab's own certificate authority: pass
``--sila-cert``/``--sila-key`` to use real ones.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from pathlib import Path

KEY_FILE = "server.key"
CERT_FILE = "server.crt"
UUID_FILE = "server-uuid.txt"


@dataclass(frozen=True, slots=True)
class Credentials:
    private_key: bytes
    certificate: bytes  # PEM; self-signed, so it is also what clients trust
    server_uuid: str


def load_or_create(directory: Path, host: str) -> Credentials:
    """Reuse the credentials in ``directory``, or make and save them there."""
    from sila2.server.encryption import generate_self_signed_certificate

    directory = Path(directory)
    key, cert, ident = directory / KEY_FILE, directory / CERT_FILE, directory / UUID_FILE
    if key.exists() and cert.exists() and ident.exists():
        return Credentials(key.read_bytes(), cert.read_bytes(), ident.read_text().strip())
    directory.mkdir(parents=True, exist_ok=True)
    server_uuid = str(uuid.uuid4())
    private_key, certificate = generate_self_signed_certificate(uuid.UUID(server_uuid), host)
    _write(key, private_key, mode=0o600)
    _write(cert, certificate, mode=0o644)
    _write(ident, server_uuid.encode() + b"\n", mode=0o644)
    return Credentials(private_key, certificate, server_uuid)


def _write(path: Path, data: bytes, *, mode: int) -> None:
    """Create the file with its final permissions, so the key is never world-readable."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.chmod(path, mode)
