"""Isolate the 1x1 m capture zone the operator aimed at.

A capture always sees more than the zone of interest: the surrounding floor,
furniture and walls all land in the point cloud and drown the actual subject.
The camera, however, was pointed at the subject the whole time, so the centre
pixel of every keyframe is a reliable vote for where the zone is.
"""

from __future__ import annotations

from typing import Optional

import numpy as np


def estimate_zone_center(
    depths: list[np.ndarray],
    poses: list[np.ndarray],
    intrinsic: np.ndarray,
    *,
    z_forward_sign: float,
    patch_radius: int = 4,
) -> Optional[np.ndarray]:
    """Median world point under the crosshair across all keyframes."""
    fx, fy = intrinsic[0, 0], intrinsic[1, 1]
    cx, cy = intrinsic[0, 2], intrinsic[1, 2]

    aims: list[np.ndarray] = []
    for depth, pose in zip(depths, poses):
        height, width = depth.shape
        row, col = height // 2, width // 2
        patch = depth[
            max(row - patch_radius, 0) : row + patch_radius + 1,
            max(col - patch_radius, 0) : col + patch_radius + 1,
        ]
        valid = patch[np.isfinite(patch) & (patch > 0.05)]
        if valid.size == 0:
            continue

        distance = float(np.median(valid))
        x_cam = (col - cx) * distance / fx
        y_cam = (row - cy) * distance / fy
        camera_point = np.array([x_cam, -y_cam, z_forward_sign * distance])
        aims.append(pose[:3, :3] @ camera_point + pose[:3, 3])

    if not aims:
        return None

    return np.median(np.asarray(aims), axis=0)


def crop_to_zone(
    points: np.ndarray,
    colors: np.ndarray,
    center: np.ndarray,
    size_m: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Keep the square column of the given size centred on the zone."""
    half = size_m / 2.0
    inside = np.abs(points[:, 0] - center[0]) <= half
    inside &= np.abs(points[:, 2] - center[2]) <= half

    if not inside.any():
        return points, colors
    return points[inside], colors[inside]


def estimate_support_height(
    points: np.ndarray,
    *,
    bin_size_m: float = 0.02,
) -> Optional[float]:
    """Height of the surface the subject rests on.

    ARKit reports the room floor, but a subject often sits on a table or sofa.
    Inside a zone crop the support is simply the most populated height band.
    """
    if len(points) < 100:
        return None

    heights = points[:, 1]
    span = float(heights.max() - heights.min())
    if span < bin_size_m:
        return float(heights.min())

    bin_count = max(int(span / bin_size_m), 2)
    counts, edges = np.histogram(heights, bins=bin_count)
    return float(edges[int(np.argmax(counts))])


def clip_below_height(
    points: np.ndarray,
    colors: np.ndarray,
    height: float,
    margin_m: float,
) -> tuple[np.ndarray, np.ndarray]:
    keep = points[:, 1] >= height - margin_m
    if not keep.any():
        return points, colors
    return points[keep], colors[keep]
