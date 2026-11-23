from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation, Slerp

from nvc.errors import BAD_POSES, NO_POSES, CaptureError
from nvc.ingest.frames import VideoFrame


class PosesRequiredError(CaptureError, ValueError):
    """Raised when accurate camera poses are required but not provided."""

    code = NO_POSES


class PoseValidationError(CaptureError, ValueError):
    """Raised when poses.json is invalid or cannot be matched to video frames."""

    code = BAD_POSES


@dataclass(frozen=True)
class PoseFrame:
    timestamp_sec: float
    transform: np.ndarray


@dataclass(frozen=True)
class PoseBundle:
    schema_version: str
    source: str
    frames: tuple[PoseFrame, ...]

    @property
    def timestamps(self) -> np.ndarray:
        return np.array([frame.timestamp_sec for frame in self.frames], dtype=np.float64)

    @property
    def transforms(self) -> list[np.ndarray]:
        return [frame.transform for frame in self.frames]


def load_pose_bundle(path: Path) -> PoseBundle:
    """Load platform-neutral camera poses from JSON."""
    try:
        payload = json.loads(path.expanduser().resolve().read_text(encoding="utf-8"))
    except ValueError as exc:  # not JSON, or not UTF-8
        raise PoseValidationError(f"poses.json is not valid JSON: {exc}") from exc

    if not isinstance(payload, dict):
        msg = "poses.json must be an object with schema_version and frames"
        raise PoseValidationError(msg)

    schema_version = payload.get("schema_version")
    if schema_version != "1.0.0":
        msg = f"Unsupported poses schema_version: {schema_version!r}"
        raise PoseValidationError(msg)

    coordinate_system = payload.get("coordinate_system", {})
    if not isinstance(coordinate_system, dict) or (
        coordinate_system.get("convention") != "camera_to_world"
    ):
        msg = "poses.json must use camera_to_world convention"
        raise PoseValidationError(msg)

    raw_frames = payload.get("frames")
    if not isinstance(raw_frames, list) or len(raw_frames) < 2:
        msg = "poses.json must contain at least 2 timestamped frames"
        raise PoseValidationError(msg)

    frames: list[PoseFrame] = []
    for index, entry in enumerate(raw_frames):
        try:
            timestamp = float(entry["timestamp_sec"])
            matrix = np.asarray(entry["transform"], dtype=np.float64)
        except (KeyError, TypeError, ValueError) as exc:
            msg = f"Pose frame {index} is malformed: {exc!r}"
            raise PoseValidationError(msg) from exc
        if matrix.shape != (4, 4):
            msg = f"Pose frame {index} transform must be 4x4, got {matrix.shape}"
            raise PoseValidationError(msg)
        frames.append(PoseFrame(timestamp_sec=timestamp, transform=matrix))

    frames.sort(key=lambda item: item.timestamp_sec)
    timestamps = [frame.timestamp_sec for frame in frames]
    if len(set(timestamps)) != len(timestamps):
        msg = "poses.json timestamps must be unique"
        raise PoseValidationError(msg)

    return PoseBundle(
        schema_version=schema_version,
        source=str(payload.get("source", "unknown")),
        frames=tuple(frames),
    )


def resolve_poses_for_frames(
    bundle: PoseBundle,
    video_frames: list[VideoFrame],
    *,
    max_timestamp_gap_sec: float,
) -> list[np.ndarray]:
    """Match each video keyframe to an interpolated camera-to-world pose."""
    if not video_frames:
        msg = "No video frames available for pose alignment"
        raise PoseValidationError(msg)

    pose_times = bundle.timestamps
    pose_mats = bundle.transforms
    resolved: list[np.ndarray] = []

    for frame in video_frames:
        timestamp = frame.timestamp_sec
        gap = _nearest_pose_gap(timestamp, pose_times)
        if gap > max_timestamp_gap_sec:
            msg = (
                f"No pose within {max_timestamp_gap_sec:.2f}s for video frame "
                f"at {timestamp:.3f}s (nearest gap {gap:.3f}s)"
            )
            raise PoseValidationError(msg)
        resolved.append(_interpolate_pose(timestamp, pose_times, pose_mats))

    return resolved


def pose_at(bundle: PoseBundle, timestamp_sec: float) -> np.ndarray:
    """Camera-to-world pose at a moment of the video, interpolated between the nearest poses."""
    return _interpolate_pose(timestamp_sec, bundle.timestamps, bundle.transforms)


def _nearest_pose_gap(timestamp: float, pose_times: np.ndarray) -> float:
    if timestamp <= pose_times[0]:
        return float(pose_times[0] - timestamp)
    if timestamp >= pose_times[-1]:
        return float(timestamp - pose_times[-1])
    return 0.0


def _interpolate_pose(
    timestamp: float,
    pose_times: np.ndarray,
    pose_mats: list[np.ndarray],
) -> np.ndarray:
    if timestamp <= pose_times[0]:
        return pose_mats[0].copy()
    if timestamp >= pose_times[-1]:
        return pose_mats[-1].copy()

    index = int(np.searchsorted(pose_times, timestamp, side="right"))
    previous = pose_mats[index - 1]
    nxt = pose_mats[index]
    t0 = pose_times[index - 1]
    t1 = pose_times[index]
    alpha = float((timestamp - t0) / (t1 - t0))

    rotations = Rotation.from_matrix([previous[:3, :3], nxt[:3, :3]])
    slerp = Slerp([0.0, 1.0], rotations)
    rotation = slerp(alpha).as_matrix()

    translation = (1.0 - alpha) * previous[:3, 3] + alpha * nxt[:3, 3]

    transform = np.eye(4, dtype=np.float64)
    transform[:3, :3] = rotation
    transform[:3, 3] = translation
    return transform
