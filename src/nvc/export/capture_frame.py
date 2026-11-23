"""The capture photo shown next to the map, and the camera that took it.

``frame.jpg`` is the middle video frame, turned upright. ``frame.json`` places the camera of
that frame in map coordinates (metres, Y up, the axes of ``map.glb``), so the browser can draw
the map from the spot the photo was taken and the two can be compared. The camera looks along
its -Z axis with +Y up and +X to the right of the upright photo, as in ARKit and three.js.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

FRAME_SCHEMA_VERSION = "1.0.0"
MAX_WIDTH_PX = 960

# Camera axes of the upright photo, as columns in the axes of the sensor-landscape frame.
_TURN_AXES = {
    None: np.eye(3),
    "180": np.diag([-1.0, -1.0, 1.0]),
    "cw": np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]),
    "ccw": np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]),
}


def upright_turn(camera_to_world: np.ndarray) -> str | None:
    """How to turn the sensor-landscape frame upright, whatever way the phone was held.

    World up projected on the camera x/y axes tells which image edge is the top.
    """
    right, up = camera_to_world[1, 0], camera_to_world[1, 1]
    if abs(up) >= abs(right):
        return None if up > 0 else "180"
    return "ccw" if right > 0 else "cw"


def camera_in_map(
    camera_to_world: np.ndarray, turn: str | None, offset_m: np.ndarray
) -> np.ndarray:
    """Camera of the upright photo, moved by the offset that centred the map."""
    camera = np.eye(4)
    camera[:3, :3] = camera_to_world[:3, :3] @ _TURN_AXES[turn]
    camera[:3, 3] = camera_to_world[:3, 3] + offset_m
    return camera


def vertical_fov_deg(fx: float, fy: float, width: float, height: float, turn: str | None) -> float:
    """Field of view along the upright photo's vertical edge."""
    half, focal = (width / 2, fx) if turn in ("cw", "ccw") else (height / 2, fy)
    return math.degrees(2 * math.atan(half / focal))


def write_capture_frame(video: Path, poses: Path, metadata: Path, out_dir: Path) -> bool:
    """Write ``frame.jpg`` and, when the pose, intrinsics and map offset are known, ``frame.json``.

    Reads the map offset from ``out_dir / "manifest.json"``. Returns False if no photo was written.
    """
    try:
        import cv2
    except ImportError:
        return False

    capture = cv2.VideoCapture(str(video))
    total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
    index = max(total // 2, 0)
    capture.set(cv2.CAP_PROP_POS_FRAMES, index)
    ok, image = capture.read()
    capture.release()
    if not ok:
        return False

    camera_to_world = _pose(poses, index / fps) if fps > 0 else None
    turn = upright_turn(camera_to_world) if camera_to_world is not None else None
    rotations = {"cw": cv2.ROTATE_90_CLOCKWISE, "ccw": cv2.ROTATE_90_COUNTERCLOCKWISE}
    rotations["180"] = cv2.ROTATE_180
    if turn is not None:
        image = cv2.rotate(image, rotations[turn])
    height, width = image.shape[:2]
    if width > MAX_WIDTH_PX:
        image = cv2.resize(image, (MAX_WIDTH_PX, round(height * MAX_WIDTH_PX / width)))
        height, width = image.shape[:2]
    if not cv2.imwrite(str(out_dir / "frame.jpg"), image, [cv2.IMWRITE_JPEG_QUALITY, 85]):
        return False

    intrinsics = _intrinsics(metadata)
    offset = _map_offset(out_dir / "manifest.json")
    if camera_to_world is None or intrinsics is None or offset is None:
        return True
    camera = {
        "schema_version": FRAME_SCHEMA_VERSION,
        "image": "frame.jpg",
        "width": width,
        "height": height,
        "vertical_fov_deg": vertical_fov_deg(*intrinsics, turn),
        "camera_to_map": camera_in_map(camera_to_world, turn, offset).tolist(),
    }
    (out_dir / "frame.json").write_text(json.dumps(camera, indent=2), encoding="utf-8")
    return True


def _pose(poses: Path, timestamp_sec: float) -> np.ndarray | None:
    from nvc.reconstruct.poses import load_pose_bundle, pose_at

    try:
        return pose_at(load_pose_bundle(poses), timestamp_sec)
    except Exception:  # noqa: BLE001 - the photo is a convenience, not part of the package
        return None


def _intrinsics(metadata: Path) -> tuple[float, float, float, float] | None:
    from nvc.ingest.metadata import load_capture_metadata

    try:
        intrinsics = load_capture_metadata(metadata).camera_intrinsics  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001
        return None
    if intrinsics is None:
        return None
    return intrinsics.fx, intrinsics.fy, float(intrinsics.width), float(intrinsics.height)


def _map_offset(manifest: Path) -> np.ndarray | None:
    try:
        offset = json.loads(manifest.read_text(encoding="utf-8"))["capture_to_map_offset_m"]
    except (OSError, ValueError, KeyError):
        return None
    return np.asarray(offset, dtype=np.float64)
