"""Capture bundle as a zip: video, poses, metadata and LiDAR depth frames.

The zip may hold the files at its root or inside one folder, as macOS "Compress"
produces. The browser runs the same composition check before upload.
"""

from __future__ import annotations

import json
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

MAX_ENTRIES = 5_000
MAX_METADATA_BYTES = 1024 * 1024
MAX_UNPACKED_BYTES = 2 * 1024**3
# The central directory is read before anything else. A macOS archive doubles its entries
# with __MACOSX/ files, so the raw count may be well above MAX_ENTRIES; these bounds only
# stop a file made of nothing but directory entries.
MAX_RAW_ENTRIES = 4 * MAX_ENTRIES
MAX_DIRECTORY_BYTES = 8 * 1024 * 1024
# zipfile's own reader of the end record (ZIP64 included) and the positions of the entry count
# and the directory size in what it returns. They are not public, so a test checks that the
# Python in use still has them.
_end_record_of = getattr(zipfile, "_EndRecData")
_END_ENTRIES = getattr(zipfile, "_ECD_ENTRIES_TOTAL")
_END_DIRECTORY_SIZE = getattr(zipfile, "_ECD_SIZE")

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


def _check_directory(path: Path) -> None:
    """Refuse a zip whose central directory alone is huge, before zipfile reads it.

    zipfile makes one object per entry before the entries can be counted, so a 400 MB file of
    nothing but directory entries would take gigabytes of memory. zipfile reads exactly as many
    directory bytes as its end record states, so that record is taken from zipfile's own parser:
    a second end record hidden in the file or a ZIP64 record cannot show this check other
    numbers than the ones zipfile then uses. A file without an end record is left for zipfile
    to refuse.
    """
    with path.open("rb") as handle:
        try:
            end = _end_record_of(handle)
        except OSError:
            return
    if not end:
        return
    if end[_END_ENTRIES] > MAX_RAW_ENTRIES or end[_END_DIRECTORY_SIZE] > MAX_DIRECTORY_BYTES:
        raise BundleError(f"The capture has more than {MAX_ENTRIES} files.")


def _open(path: Path) -> zipfile.ZipFile:
    _check_directory(path)
    return zipfile.ZipFile(path)


def _checked_entries(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """Entries to unpack, refusing zip bombs before a single byte is written."""
    entries = [info for info in archive.infolist() if not info.filename.startswith("__MACOSX/")]
    if len(entries) > MAX_ENTRIES:
        raise BundleError(f"The capture has more than {MAX_ENTRIES} files.")
    if sum(info.file_size for info in entries) > MAX_UNPACKED_BYTES:
        raise BundleError("The unpacked capture is larger than 2 GB.")
    return entries


@dataclass(frozen=True)
class Contents:
    """What a bundle holds, from one read of its central directory."""

    names: list[str]
    # What the database keeps about the capture: video length and size, depth files.
    info: dict[str, float | int | None]

    @property
    def missing(self) -> list[str]:
        return missing_parts(self.names)


def _check_names(names: list[str]) -> None:
    """Every file stays inside the bundle, as ``extract`` will require: no absolute path, no "..".
    Checked on upload, so such a zip is refused at once instead of failing in the worker."""
    for name in names:
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts:
            raise BundleError("The capture has a file that points outside it.")


def read_bundle(path: Path) -> Contents:
    """Entry names of a bundle within the size limits and what the database keeps about it;
    BundleError for anything that is not such a bundle."""
    try:
        with _open(path) as archive:
            entries = _checked_entries(archive)
            names = [info.filename for info in entries]
            _check_names(names)
            return Contents(names, _capture_info(archive, entries))
    except (
        zipfile.BadZipFile,
        # A name marked UTF-8 that is not, or a "version needed" zipfile does not know.
        UnicodeDecodeError,
        NotImplementedError,
    ) as exc:
        raise BundleError("This file is not a zip archive.") from exc


def extract(path: Path, destination: Path) -> BundleFiles:
    """Unpack the bundle and return the pipeline inputs inside it."""
    with _open(path) as archive:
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


def _capture_info(
    archive: zipfile.ZipFile, entries: list[zipfile.ZipInfo]
) -> dict[str, float | int | None]:
    """Video length and size, number of depth files.

    Read from ``metadata.json`` inside the zip; a value the bundle does not state, or a
    metadata file that cannot be read, is None.
    """
    names = [info.filename for info in entries if not info.is_dir()]
    base = _base(names)
    try:
        entry = archive.getinfo(f"{base}metadata.json")
        # A few KB from the phone; a huge file is not read into memory.
        raw = archive.read(entry) if entry.file_size <= MAX_METADATA_BYTES else b"{}"
        metadata = json.loads(raw)
    except (
        KeyError,
        ValueError,
        zipfile.BadZipFile,
        # An unknown compression method, an encrypted entry, a broken deflate stream, JSON
        # nested deeper than the parser goes: the values stay unknown, as for a missing file.
        NotImplementedError,
        RuntimeError,
        EOFError,
        zlib.error,
    ):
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
