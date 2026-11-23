"""Isolate the capture zone the operator aimed at.

A capture always sees more than the zone of interest: the surrounding floor,
furniture and walls all land in the point cloud and drown the actual subject.
The camera, however, was pointed at the subject the whole time, so the centre
pixel of every keyframe is a reliable vote for where the zone is.
"""

from __future__ import annotations

import numpy as np
import trimesh

from nvc.errors import NO_ZONE, CaptureError
from nvc.reconstruct.visuals import set_vertex_colors


def estimate_zone_center(
    depths: list[np.ndarray],
    poses: list[np.ndarray],
    intrinsic: np.ndarray,
    *,
    z_forward_sign: float,
    patch_radius: int = 4,
) -> np.ndarray | None:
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


class ZoneCropError(CaptureError, RuntimeError):
    """The reconstruction does not contain the map zone."""

    code = NO_ZONE


def clip_mesh_to_zone(
    mesh: trimesh.Trimesh,
    center: np.ndarray,
    size_m: float,
) -> trimesh.Trimesh:
    """Cut the mesh to a vertical square of ``size_m`` centred on the zone.

    Height is left unchanged. An empty result is a failed map, not a reason
    to keep the surrounding room.
    """
    half = float(size_m) / 2.0
    cx = float(center[0])
    cz = float(center[2])
    planes: tuple[Plane, ...] = (
        (0, cx - half, True),
        (0, cx + half, False),
        (2, cz - half, True),
        (2, cz + half, False),
    )

    vertices = _clip_faces(_face_corners(mesh), planes)
    if len(vertices) == 0:
        raise ZoneCropError(f"Nothing remains inside the {size_m:.2f} m map zone.")

    faces = np.arange(len(vertices), dtype=np.int64).reshape(-1, 3)
    clipped = trimesh.Trimesh(vertices=vertices[:, :3], faces=faces, process=False)
    if vertices.shape[1] > 3:
        set_vertex_colors(clipped, np.clip(np.rint(vertices[:, 3:]), 0, 255).astype(np.uint8))
    clipped.merge_vertices()
    if len(clipped.faces) == 0:
        raise ZoneCropError(f"Nothing remains inside the {size_m:.2f} m map zone.")
    return clipped


Plane = tuple[int, float, bool]


def _face_corners(mesh: trimesh.Trimesh) -> np.ndarray:
    """Corners of every face as (faces, 3, 3) positions, or (faces, 3, 7) with vertex colours."""
    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.faces)
    colors = _vertex_colors(mesh)
    if colors is None:
        return vertices[faces]
    return np.concatenate([vertices[faces], colors[faces]], axis=2)


def _clip_faces(corners: np.ndarray, planes: tuple[Plane, ...]) -> np.ndarray:
    """Triangle corners left after cutting by every plane, in the order of the faces.

    Most faces of a map lie wholly inside the zone and pass through unchanged, so only the
    faces a plane really cuts go through the polygon clipper, one by one.
    """
    inside = np.ones(corners.shape[:2], dtype=bool)
    for axis, limit, keep_greater in planes:
        values = corners[:, :, axis]
        # The same tolerance as _inside_halfplane.
        inside &= values >= limit - 1e-9 if keep_greater else values <= limit + 1e-9
    whole = inside.all(axis=1)

    cut: dict[int, np.ndarray] = {}
    for index in np.flatnonzero(~whole):
        polygon = _clip_to_planes(corners[index], planes)
        if polygon is not None:
            cut[int(index)] = np.vstack(_fan_triangles(polygon))

    counts = np.where(whole, 3, 0)
    for index, rows in cut.items():
        counts[index] = len(rows)
    starts = np.concatenate([[0], np.cumsum(counts)])
    out = np.empty((int(starts[-1]), corners.shape[2]), dtype=np.float64)
    whole_rows = (starts[:-1][whole][:, None] + np.arange(3)).ravel()
    out[whole_rows] = corners[whole].reshape(-1, corners.shape[2])
    for index, rows in cut.items():
        out[starts[index] : starts[index] + len(rows)] = rows
    return out


def _clip_to_planes(polygon: np.ndarray, planes: tuple[Plane, ...]) -> np.ndarray | None:
    """One face cut by the planes in turn; None once less than a triangle is left."""
    for axis, limit, keep_greater in planes:
        polygon = _clip_polygon(polygon, axis, limit, keep_greater)
        if len(polygon) < 3:
            return None
    return polygon


def _vertex_colors(mesh: trimesh.Trimesh) -> np.ndarray | None:
    visual = getattr(mesh, "visual", None)
    if visual is None or getattr(visual, "kind", None) != "vertex":
        return None
    colors = np.asarray(visual.vertex_colors)
    if len(colors) != len(mesh.vertices):
        return None
    return colors.astype(np.float64)


def _clip_polygon(
    polygon: np.ndarray,
    axis: int,
    limit: float,
    keep_greater: bool,
) -> np.ndarray:
    if len(polygon) == 0:
        return polygon
    kept: list[np.ndarray] = []
    previous = polygon[-1]
    previous_inside = _inside_halfplane(previous, axis, limit, keep_greater)
    for current in polygon:
        current_inside = _inside_halfplane(current, axis, limit, keep_greater)
        if current_inside:
            if not previous_inside:
                kept.append(_edge_crossing(previous, current, axis, limit))
            kept.append(current)
        elif previous_inside:
            kept.append(_edge_crossing(previous, current, axis, limit))
        previous = current
        previous_inside = current_inside
    if not kept:
        return polygon[:0]
    return np.vstack(kept)


def _inside_halfplane(point: np.ndarray, axis: int, limit: float, keep_greater: bool) -> bool:
    if keep_greater:
        return float(point[axis]) >= limit - 1e-9
    return float(point[axis]) <= limit + 1e-9


def _edge_crossing(start: np.ndarray, end: np.ndarray, axis: int, limit: float) -> np.ndarray:
    delta = float(end[axis] - start[axis])
    if abs(delta) < 1e-15:
        return start.copy()
    weight = float(np.clip((limit - float(start[axis])) / delta, 0.0, 1.0))
    return start + weight * (end - start)


def _fan_triangles(polygon: np.ndarray) -> list[np.ndarray]:
    if len(polygon) < 3:
        return []
    if len(polygon) == 3:
        return [polygon]
    return [
        np.vstack([polygon[0], polygon[index], polygon[index + 1]])
        for index in range(1, len(polygon) - 1)
    ]


def horizontal_span_m(mesh: trimesh.Trimesh) -> float:
    """Largest of the X and Z extents, in meters."""
    if len(mesh.vertices) == 0:
        return 0.0
    extents = mesh.extents
    return float(max(extents[0], extents[2]))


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
        return points[:0], colors[:0]
    return points[inside], colors[inside]


def estimate_support_height(
    points: np.ndarray,
    *,
    bin_size_m: float = 0.02,
) -> float | None:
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
        return points[:0], colors[:0]
    return points[keep], colors[keep]
