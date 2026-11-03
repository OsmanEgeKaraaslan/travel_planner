"""Versioned streaming AES-256-GCM backup envelope; no plaintext dump on disk."""

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, cast

from cryptography.hazmat.primitives.ciphers import (
    Cipher,
    algorithms,
    modes,
)

MAGIC = b"CTPBACKUP1\n"
BLOCK = 65536
MAX_ARCHIVE = 512 * 1024 * 1024


def cipher(key: bytes, header: bytes, tag: bytes | None = None) -> Cipher[modes.GCM]:
    if len(key) != 32 or len(header) != len(MAGIC) + 12 or not header.startswith(MAGIC):
        raise ValueError("Invalid backup key or format")
    return Cipher(algorithms.AES(key), modes.GCM(header[-12:], tag))


def encrypt(source: BinaryIO, target: BinaryIO, key: bytes) -> int:
    header = MAGIC + os.urandom(12)
    encryptor = cipher(key, header).encryptor()
    encryptor.authenticate_additional_data(header)
    target.write(header)
    count = 0
    while data := source.read(BLOCK):
        count += len(data)
        if count > MAX_ARCHIVE:
            raise ValueError("Backup size limit exceeded")
        target.write(encryptor.update(data))
    target.write(encryptor.finalize())
    target.write(encryptor.tag)
    return count


@contextmanager
def authenticated_snapshot(
    source: BinaryIO, key: bytes, directory: Path | None = None
) -> Iterator[BinaryIO]:
    """Authenticate before restore; keep an immutable private encrypted copy."""
    size = source.seek(0, os.SEEK_END)
    remaining = size - len(MAGIC) - 12 - 16
    if not 0 <= remaining <= MAX_ARCHIVE:
        raise ValueError("Invalid backup size")
    source.seek(size - 16)
    tag = source.read(16)
    source.seek(0)
    header = source.read(len(MAGIC) + 12)
    decryptor = cipher(key, header, tag).decryptor()
    decryptor.authenticate_additional_data(header)
    with tempfile.TemporaryFile(dir=directory) as snapshot:
        snapshot.write(header)
        while remaining:
            data = source.read(min(BLOCK, remaining))
            if not data:
                raise ValueError("Truncated backup")
            remaining -= len(data)
            snapshot.write(data)
            decryptor.update(data)  # Discard plaintext during authentication.
        decryptor.finalize()  # Raises InvalidTag before callers can restore anything.
        snapshot.write(tag)
        snapshot.seek(0)
        yield cast(BinaryIO, snapshot)


def plaintext(snapshot: BinaryIO, key: bytes) -> Iterator[bytes]:
    size = snapshot.seek(0, os.SEEK_END)
    snapshot.seek(size - 16)
    tag = snapshot.read(16)
    snapshot.seek(0)
    header = snapshot.read(len(MAGIC) + 12)
    decryptor = cipher(key, header, tag).decryptor()
    decryptor.authenticate_additional_data(header)
    remaining = size - len(header) - 16
    while remaining:
        data = snapshot.read(min(BLOCK, remaining))
        if not data:
            raise ValueError("Truncated authenticated snapshot")
        remaining -= len(data)
        yield decryptor.update(data)
    yield decryptor.finalize()
