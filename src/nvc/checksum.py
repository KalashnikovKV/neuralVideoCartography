"""SHA-256 of files and streams, read in 1 MB chunks: a 400 MB capture never sits in memory."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import BinaryIO

CHUNK_BYTES = 1024 * 1024


class SizeExceeded(Exception):
    """The stream gave more than the bytes allowed."""


def sha256_stream(
    stream: BinaryIO, *, copy_to: BinaryIO | None = None, max_bytes: int | None = None
) -> tuple[str, int]:
    """Hex SHA-256 and size of what ``stream`` gives; every chunk is also written to ``copy_to``.

    Raises SizeExceeded as soon as more than ``max_bytes`` came in.
    """
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(CHUNK_BYTES):
        size += len(chunk)
        if max_bytes is not None and size > max_bytes:
            raise SizeExceeded
        digest.update(chunk)
        if copy_to is not None:
            copy_to.write(chunk)
    return digest.hexdigest(), size


def sha256_file(path: Path) -> str:
    """Hex SHA-256 of a file."""
    with path.open("rb") as handle:
        return sha256_stream(handle)[0]
