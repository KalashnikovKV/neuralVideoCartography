from __future__ import annotations

import os
import shutil
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# Files on their way into the store: inside its root, so they reach their key with a rename.
INCOMING = ".incoming"


class LocalStore:
    """Object storage on a local directory (a Docker volume in compose).

    Keys look like ``captures/<job>.zip`` or ``packages/<job>/map.glb``. An object appears under
    its key whole or not at all: it is written beside the keys first and then renamed into
    place, so a crash never leaves a truncated object. Stored objects never change; a new
    version of a key is a new file renamed over it. A hosted store (Supabase Storage) keeps the
    same methods and hands out a short-lived signed URL instead of a local path.
    """

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise ValueError(f"storage key escapes the store: {key}")
        return path

    def path(self, key: str) -> Path:
        """Where the object of ``key`` is, to read it in place (never to change it)."""
        return self._path(key)

    @contextmanager
    def incoming(self) -> Iterator[Path]:
        """A path to write a new object to, on the store's volume; ``adopt`` moves it under its
        key with a rename. The file is removed if it was not adopted."""
        folder = self.root / INCOMING
        folder.mkdir(exist_ok=True)
        path = folder / uuid.uuid4().hex
        try:
            yield path
        finally:
            path.unlink(missing_ok=True)

    def sweep_incoming(self, older_than_sec: float, now: float | None = None) -> int:
        """Remove files left in ``incoming`` by a process that died while writing them.

        A file younger than ``older_than_sec`` may still be written to and stays. Returns how
        many were removed.
        """
        folder = self.root / INCOMING
        if not folder.is_dir():
            return 0
        moment = time.time() if now is None else now
        removed = 0
        for path in folder.iterdir():
            try:
                if path.is_file() and moment - path.stat().st_mtime > older_than_sec:
                    path.unlink()
                    removed += 1
            except FileNotFoundError:
                # Adopted or removed by its writer in the meantime.
                continue
        return removed

    def adopt(self, key: str, path: Path) -> None:
        """Move a file written to an ``incoming`` path under ``key``, atomically."""
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(path, target)

    def put(self, key: str, source: Path) -> None:
        """Copy a file from outside the store under ``key``, atomically."""
        with self.incoming() as path:
            shutil.copyfile(source, path)
            self.adopt(key, path)

    def copy(self, source_key: str, target_key: str) -> None:
        """An object under a second key, e.g. a sample capture in a reviewer's workspace.

        Objects never change, so the second key is a hard link to the same file; a copy only
        where the volume does not support links.
        """
        source, target = self._path(source_key), self._path(target_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(source, target)
        except OSError:
            self.put(target_key, source)

    def delete_prefix(self, prefix: str) -> None:
        path = self._path(prefix)
        if path.is_dir():
            shutil.rmtree(path)
        elif path.is_file():
            path.unlink()
