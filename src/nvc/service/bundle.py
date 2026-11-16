"""Capture bundle as a zip: video, poses, metadata and LiDAR depth frames.

The zip may hold the files at its root or inside one folder, as macOS "Compress"
produces. The browser runs the same composition check before upload.
"""

from __future__ import annotations

import json
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

MAX_ENTRIES = 5_000
MAX_METADATA_BYTES = 1024 * 1024
MAX_UNPACKED_BYTES = 2 * 1024**3

PARTS = {
    "video": "video",
    "poses": "camera poses",
    "metadata": "metadata",
    "depth": "LiDAR depth",
}


class BundleError(ValueError):
    """The zip cannot be a capture bundle; the message is shown to the user."""


@dataclass(frozen=True)
class BundleFiles:
    video: Path
    poses: Path
    metadata: Path


def _base(names: list[str]) -> str:
    for name in names:
        path = PurePosixPath(name)
        if path.name == "metadata.json" and len(path.parts) <= 2:
            return "" if len(path.parts) == 1 else f"{path.parent.as_posix()}/"
    return ""


def missing_parts(names: list[str]) -> list[str]:
    """Human names of the parts the zip lacks, in a fixed order."""
    names = [name for name in names if not name.startswith("__MACOSX/")]
    base = _base(names)
    inside = {name[len(base) :] for name in names if name.startswith(base)}
    found = {
        "video": any(name.endswith(".mp4") and "/" not in name for name in inside),
        "poses": "poses.json" in inside,
        "metadata": "metadata.json" in inside,
        "depth": "depth/index.json" in inside,
    }
    return [PARTS[part] for part, ok in found.items() if not ok]


def _checked_entries(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """Entries to unpack, refusing zip bombs before a single byte is written."""
    entries = [info for info in archive.infolist() if not info.filename.startswith("__MACOSX/")]
    if len(entries) > MAX_ENTRIES:
        raise BundleError(f"The capture has more than {MAX_ENTRIES} files.")
    if sum(info.file_size for info in entries) > MAX_UNPACKED_BYTES:
        raise BundleError("The unpacked capture is larger than 2 GB.")
    return entries


def zip_names(path: Path) -> list[str]:
    """Entry names of a bundle within the size limits; BundleError for anything else."""
    try:
        with zipfile.ZipFile(path) as archive:
            return [info.filename for info in _checked_entries(archive)]
    except zipfile.BadZipFile as exc:
        raise BundleError("This file is not a zip archive.") from exc


def extract(path: Path, destination: Path) -> BundleFiles:
    """Unpack the bundle and return the pipeline inputs inside it."""
    with zipfile.ZipFile(path) as archive:
        entries = _checked_entries(archive)
        names = [info.filename for info in entries]
        root = destination.resolve()
        for name in names:
            target = (root / name).resolve()
            if target != root and root not in target.parents:
                raise BundleError(f"zip entry escapes the bundle: {name}")
        archive.extractall(root, members=entries)
    base = root / _base(names)
    videos = sorted(base.glob("*.mp4"))
    if not videos:
        raise FileNotFoundError("bundle has no video")
    return BundleFiles(video=videos[0], poses=base / "poses.json", metadata=base / "metadata.json")


def _positive(value: object, limit: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0 < value < limit else None


def capture_info(path: Path) -> dict[str, float | int | None]:
    """What the database keeps about a bundle: video length and size, number of depth files.

    Read from ``metadata.json`` inside the zip; a value the bundle does not state is None.
    """
    with zipfile.ZipFile(path) as archive:
        names = [info.filename for info in _checked_entries(archive) if not info.is_dir()]
        base = _base(names)
        try:
            entry = archive.getinfo(f"{base}metadata.json")
            # A few KB from the phone; a huge file is not read into memory.
            raw = archive.read(entry) if entry.file_size <= MAX_METADATA_BYTES else b"{}"
            metadata = json.loads(raw)
        except (KeyError, ValueError):
            metadata = {}
    if not isinstance(metadata, dict):
        metadata = {}
    depth = [
        name
        for name in names
        if name.startswith(f"{base}depth/") and name != f"{base}depth/index.json"
    ]
    duration = _positive(metadata.get("duration_sec"), 9_999)  # numeric(6, 2) in captures
    width = _positive(metadata.get("video_width"), 100_000)
    height = _positive(metadata.get("video_height"), 100_000)
    return {
        "duration_sec": round(duration, 2) if duration else None,
        "video_width": int(width) if width else None,
        "video_height": int(height) if height else None,
        "depth_frames": len(depth),
    }
