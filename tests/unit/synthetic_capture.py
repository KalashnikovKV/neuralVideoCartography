"""A capture as the phone app writes it, of a scene whose geometry is known exactly.

A box of 20 × 10 × 20 cm stands on a floor at y = 0 in the middle of the map zone. The camera
orbits it once, 0.5 m away and 0.45 m above the floor, looking at it, as a person does with the
app. Every depth frame is ray-cast from the camera's pose, so the depth, the poses and the zone
agree to the millimetre, like on a LiDAR iPhone: what the pipeline builds can be checked against
the scene. Conventions are ARKit's: Y up, the camera looks along its -Z, depth is along the
camera's view axis in metres, little-endian float32.

The video is noise, or with ``painted`` the scene in known colours: the floor a checkerboard
of 5 cm red and blue cells, the box green.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

BOX_MIN = np.array([-0.10, 0.0, -0.10])
BOX_MAX = np.array([0.10, 0.10, 0.10])
ZONE_CENTER = (0.0, 0.0, 0.0)

FPS = 10
SECONDS = 4
VIDEO_SIZE = (320, 240)
DEPTH_SIZE = (256, 192)  # the size of ARKit scene depth
FIELD_OF_VIEW_DEG = 60.0
ORBIT_RADIUS_M = 0.5
ORBIT_HEIGHT_M = 0.45
FLOOR_CELL_M = 0.05
FLOOR_COLOURS = ((220, 50, 50), (50, 50, 220))  # RGB of the even and the odd cells
BOX_COLOUR = (50, 200, 50)


@dataclass(frozen=True)
class SyntheticCapture:
    folder: Path
    video: Path
    poses: Path
    metadata: Path


def _focal(width: int) -> float:
    return width / (2.0 * np.tan(np.radians(FIELD_OF_VIEW_DEG) / 2.0))


def camera_to_world(angle: float) -> np.ndarray:
    """The pose of the camera on the orbit, looking at the box (ARKit axes)."""
    eye = np.array([ORBIT_RADIUS_M * np.cos(angle), ORBIT_HEIGHT_M, ORBIT_RADIUS_M * np.sin(angle)])
    forward = np.array([0.0, 0.03, 0.0]) - eye
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, [0.0, 1.0, 0.0])
    right /= np.linalg.norm(right)
    up = np.cross(right, forward)
    pose = np.eye(4)
    pose[:3, :3] = np.column_stack([right, up, -forward])
    pose[:3, 3] = eye
    return pose


def floor_colour(x: np.ndarray, z: np.ndarray) -> np.ndarray:
    """RGB of the floor at (x, z): the checkerboard."""
    odd = (np.floor(x / FLOOR_CELL_M) + np.floor(z / FLOOR_CELL_M)) % 2 == 1
    return np.where(odd[..., None], FLOOR_COLOURS[1], FLOOR_COLOURS[0]).astype(np.uint8)


def render_colour(pose: np.ndarray, width: int, height: int) -> np.ndarray:
    """RGB per pixel of the painted scene, black where nothing is hit."""
    depth, directions = _cast(pose, width, height)
    hit_box = depth[1] < depth[0]
    distance = np.where(hit_box, depth[1], depth[0])
    points = pose[:3, 3] + directions * np.where(np.isfinite(distance), distance, 0.0)[..., None]
    image = floor_colour(points[..., 0], points[..., 2])
    image[hit_box & np.isfinite(depth[1])] = BOX_COLOUR
    image[~np.isfinite(distance)] = 0
    return image


def render_depth(pose: np.ndarray, width: int, height: int) -> np.ndarray:
    """Depth along the view axis to the floor or the box, per pixel; 0 where nothing is hit."""
    (floor, box), _ = _cast(pose, width, height)
    depth = np.minimum(floor, box)
    return np.where(np.isfinite(depth), depth, 0.0).astype("<f4")


def _cast(pose: np.ndarray, width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    """Depth to the floor and to the box per pixel (inf where missed), and the ray of every
    pixel in world axes, scaled so that the depth along it is the distance along the view."""
    focal = _focal(width)
    u, v = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    # A ray per pixel in camera axes, scaled so that its forward component is 1: the distance
    # along it is then the depth ARKit reports.
    rays = np.stack([(u - width / 2) / focal, -(v - height / 2) / focal, -np.ones_like(u)], -1)
    directions = rays @ pose[:3, :3].T
    eye = pose[:3, 3]

    with np.errstate(divide="ignore", invalid="ignore"):
        floor = np.where(directions[..., 1] < 0, -eye[1] / directions[..., 1], np.inf)
        near = (BOX_MIN - eye) / directions
        far = (BOX_MAX - eye) / directions
    enter = np.minimum(near, far).max(axis=-1)
    leave = np.maximum(near, far).min(axis=-1)
    box = np.where((enter <= leave) & (enter > 0), enter, np.inf)
    return np.stack([floor, box]), directions


def write_capture(folder: Path, *, painted: bool = False) -> SyntheticCapture:
    """video.mp4, poses.json, metadata.json and depth/ in ``folder``, as the app writes them."""
    import cv2

    folder.mkdir(parents=True, exist_ok=True)
    (folder / "depth").mkdir(exist_ok=True)
    count = FPS * SECONDS
    times = [index / FPS for index in range(count)]
    poses = [camera_to_world(2.0 * np.pi * index / count) for index in range(count)]

    video = folder / "video.mp4"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter.fourcc(*"mp4v"), FPS, VIDEO_SIZE)
    noise = np.random.default_rng(7)
    for pose in poses:
        if painted:
            writer.write(np.ascontiguousarray(render_colour(pose, *VIDEO_SIZE)[:, :, ::-1]))
        else:
            noise_frame = noise.integers(60, 200, (VIDEO_SIZE[1], VIDEO_SIZE[0], 3), dtype=np.uint8)
            writer.write(noise_frame)
    writer.release()

    depth_width, depth_height = DEPTH_SIZE
    frames = []
    for index, (moment, pose) in enumerate(zip(times, poses)):
        name = f"depth/{index:06d}.f32"
        render_depth(pose, depth_width, depth_height).tofile(folder / name)
        frames.append({"timestamp_sec": moment, "depth_file": name})
    depth_focal = _focal(depth_width)
    (folder / "depth" / "index.json").write_text(
        json.dumps(
            {
                "format": "float32_le",
                "units": "meters",
                "source": "arkit_scene_depth",
                "width": depth_width,
                "height": depth_height,
                "intrinsics": {
                    "fx": depth_focal,
                    "fy": depth_focal,
                    "cx": depth_width / 2,
                    "cy": depth_height / 2,
                },
                "frames": frames,
            }
        )
    )

    (folder / "poses.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "coordinate_system": {
                    "up_axis": "Y",
                    "units": "meters",
                    "convention": "camera_to_world",
                },
                "source": "arkit",
                "frames": [
                    {"timestamp_sec": moment, "transform": pose.tolist()}
                    for moment, pose in zip(times, poses)
                ],
            }
        )
    )

    video_focal = _focal(VIDEO_SIZE[0])
    (folder / "metadata.json").write_text(
        json.dumps(
            {
                "capture_mode": "map_zone",
                "duration_sec": SECONDS,
                "video_width": VIDEO_SIZE[0],
                "video_height": VIDEO_SIZE[1],
                "camera_intrinsics": {
                    "fx": video_focal,
                    "fy": video_focal,
                    "cx": VIDEO_SIZE[0] / 2,
                    "cy": VIDEO_SIZE[1] / 2,
                    "width": VIDEO_SIZE[0],
                    "height": VIDEO_SIZE[1],
                },
                "floor_plane": {"y": 0.0},
                "depth": {
                    "available": True,
                    "source": "arkit_scene_depth",
                    "width": depth_width,
                    "height": depth_height,
                    "frame_count": count,
                    "index": "depth/index.json",
                },
                "zone_anchor": {"size_m": 0.8, "center": list(ZONE_CENTER)},
            }
        )
    )
    return SyntheticCapture(folder, video, folder / "poses.json", folder / "metadata.json")
