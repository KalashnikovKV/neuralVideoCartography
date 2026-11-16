from __future__ import annotations

import shutil
from pathlib import Path

from starlette.responses import FileResponse, Response


class LocalStore:
    """Object storage on a local directory (a Docker volume in compose).

    Keys look like ``captures/<job>.zip`` or ``packages/<job>/map.glb``. A hosted
    store (Supabase Storage) keeps the same methods and answers ``response`` with a
    short-lived signed URL instead of streaming the file.
    """

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise ValueError(f"storage key escapes the store: {key}")
        return path

    def put(self, key: str, source: Path) -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)

    def copy(self, source_key: str, target_key: str) -> None:
        """Copy an object inside the store, e.g. a sample capture into a reviewer's workspace."""
        self.put(target_key, self._path(source_key))

    def fetch(self, key: str, destination: Path) -> None:
        shutil.copyfile(self._path(key), destination)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete_prefix(self, prefix: str) -> None:
        path = self._path(prefix)
        if path.is_dir():
            shutil.rmtree(path)
        elif path.is_file():
            path.unlink()

    def response(self, key: str, media_type: str, download_name: str | None = None) -> Response:
        return FileResponse(self._path(key), media_type=media_type, filename=download_name)
