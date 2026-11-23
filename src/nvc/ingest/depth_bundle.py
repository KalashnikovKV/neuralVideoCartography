from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from nvc.errors import BAD_DEPTH, CaptureError


class DepthBundleError(CaptureError, ValueError):
    """Raised when depth/index.json exists but cannot be used."""

    code = BAD_DEPTH


@dataclass(frozen=True)
class DepthFrameRef:
    timestamp_sec: float
    depth_path: Path
    confidence_path: Path | None


@dataclass(frozen=True)
class DepthBundle:
    """Metric depth captured by the device, aligned to the recorded video."""

    source: str
    width: int
    height: int
    intrinsics: np.ndarray
    frames: tuple[DepthFrameRef, ...]

    @property
    def timestamps(self) -> np.ndarray:
        return np.array([frame.timestamp_sec for frame in self.frames], dtype=np.float64)


def load_depth_bundle(index_path: Path | str | None) -> DepthBundle | None:
    """Load depth/index.json written by nvc-capture; returns None when absent."""
    if index_path is None:
        return None

    path = Path(index_path).expanduser().resolve()
    if not path.is_file():
        return None

    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return None

    if payload.get("format") != "float32_le":
        msg = f"Unsupported depth format: {payload.get('format')!r}"
        raise DepthBundleError(msg)
    if payload.get("units") != "meters":
        msg = f"Depth must be in meters, got {payload.get('units')!r}"
        raise DepthBundleError(msg)

    width = int(payload.get("width", 0))
    height = int(payload.get("height", 0))
    if width <= 0 or height <= 0:
        msg = f"Invalid depth dimensions: {width}x{height}"
        raise DepthBundleError(msg)

    raw_frames = payload.get("frames")
    if not isinstance(raw_frames, list) or not raw_frames:
        return None

    # Paths in the index are relative to the capture directory, one level above depth/.
    capture_dir = path.parent.parent
    root = capture_dir.resolve()

    def inside(relative: object) -> bool:
        # The index comes with the upload: it may not point at files outside the capture.
        target = (capture_dir / str(relative)).resolve()
        return target == root or root in target.parents

    frames: list[DepthFrameRef] = []
    for entry in raw_frames:
        depth_path = capture_dir / str(entry["depth_file"])
        if not inside(entry["depth_file"]) or not depth_path.is_file():
            continue

        confidence_file = entry.get("confidence_file")
        confidence_path = capture_dir / str(confidence_file) if confidence_file else None
        if confidence_path is not None and (
            not inside(confidence_file) or not confidence_path.is_file()
        ):
            confidence_path = None

        frames.append(
            DepthFrameRef(
                timestamp_sec=float(entry["timestamp_sec"]),
                depth_path=depth_path,
                confidence_path=confidence_path,
            )
        )

    if not frames:
        return None

    frames.sort(key=lambda item: item.timestamp_sec)

    return DepthBundle(
        source=str(payload.get("source", "arkit_scene_depth")),
        width=width,
        height=height,
        intrinsics=_intrinsics_matrix(payload.get("intrinsics"), width, height),
        frames=tuple(frames),
    )


def read_depth_frame(
    bundle: DepthBundle,
    ref: DepthFrameRef,
) -> tuple[np.ndarray, np.ndarray | None]:
    """Read one depth map in meters plus its per-pixel confidence, when present."""
    expected = bundle.width * bundle.height

    depth = np.fromfile(ref.depth_path, dtype="<f4")
    if depth.size != expected:
        msg = f"{ref.depth_path.name}: expected {expected} depth samples, got {depth.size}"
        raise DepthBundleError(msg)
    depth = depth.reshape(bundle.height, bundle.width).astype(np.float32)

    confidence: np.ndarray | None = None
    if ref.confidence_path is not None:
        raw = np.fromfile(ref.confidence_path, dtype=np.uint8)
        if raw.size == expected:
            confidence = raw.reshape(bundle.height, bundle.width)

    return depth, confidence


def resolve_depth_for_timestamps(
    bundle: DepthBundle,
    timestamps: list[float],
    *,
    max_gap_sec: float,
) -> list[DepthFrameRef | None]:
    """Pick the nearest depth frame for each video keyframe timestamp."""
    depth_times = bundle.timestamps
    resolved: list[DepthFrameRef | None] = []

    for timestamp in timestamps:
        index = int(np.argmin(np.abs(depth_times - timestamp)))
        gap = float(abs(depth_times[index] - timestamp))
        resolved.append(bundle.frames[index] if gap <= max_gap_sec else None)

    return resolved


def _intrinsics_matrix(payload: object, width: int, height: int) -> np.ndarray:
    if isinstance(payload, dict):
        fx = float(payload.get("fx", 0.0))
        fy = float(payload.get("fy", 0.0))
        if fx > 0.0 and fy > 0.0:
            return np.array(
                [
                    [fx, 0.0, float(payload.get("cx", width / 2.0))],
                    [0.0, fy, float(payload.get("cy", height / 2.0))],
                    [0.0, 0.0, 1.0],
                ],
                dtype=np.float64,
            )

    # ARKit depth maps share the camera's ~60 degree horizontal field of view.
    fallback_fx = width / (2.0 * np.tan(np.radians(60.0) / 2.0))
    return np.array(
        [
            [fallback_fx, 0.0, width / 2.0],
            [0.0, fallback_fx, height / 2.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
