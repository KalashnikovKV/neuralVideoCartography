"""Detect and bridge small gaps between disconnected reconstruction parts.

LiDAR depth often leaves holes on thin geometry (e.g. a plush trunk). Marching
cubes then produces separate voxel islands. We bridge only pairs that look like
a vertical attachment: an upper fragment sitting above a lower one within a
metric gap band.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

import numpy as np
import trimesh
from scipy import ndimage
from scipy.spatial import KDTree

from nvc.reconstruct.visuals import set_vertex_colors, vertex_colors


def bridge_voxel_gaps(
    volume: np.ndarray,
    *,
    max_gap_voxels: int,
    min_gap_voxels: int = 2,
    min_component_voxels: int = 8,
    max_bridge_pairs: int = 4,
) -> np.ndarray:
    """Connect nearby voxel components along straight bridges."""
    bridged = bridge_vertical_column_gaps(
        volume,
        max_gap_voxels=max_gap_voxels,
        min_gap_voxels=min_gap_voxels,
    )

    labeled, count = _label(bridged)
    if count <= 1:
        return bridged

    components = _voxel_components(labeled, count)
    substantial = [c for c in components if c.size >= min_component_voxels]
    if len(substantial) <= 1:
        return bridged

    substantial.sort(key=lambda item: item.centroid[1])

    bridges = 0
    for upper in reversed(substantial):
        if bridges >= max_bridge_pairs:
            break

        lower_candidates = [
            cand
            for cand in substantial
            if cand.label != upper.label and cand.centroid[1] < upper.centroid[1] - 0.5
        ]
        if not lower_candidates:
            continue

        best_lower = None
        best_gap = None
        best_pair: tuple[np.ndarray, np.ndarray] | None = None

        for lower in lower_candidates:
            gap, near_upper, near_lower = _component_surface_gap(
                labeled,
                upper.label,
                lower.label,
            )
            if gap is None or near_upper is None or near_lower is None:
                continue
            if gap < min_gap_voxels or gap > max_gap_voxels:
                continue
            if best_gap is None or gap < best_gap:
                best_gap = gap
                best_lower = lower
                best_pair = (near_upper, near_lower)

        if best_lower is None or best_pair is None:
            continue

        start, end = best_pair
        for idx in voxels_on_segment(start, end):
            bridged[idx[0], idx[1], idx[2]] = True
        bridges += 1

    return bridged


def bridge_vertical_column_gaps(
    volume: np.ndarray,
    *,
    max_gap_voxels: int,
    min_gap_voxels: int = 2,
) -> np.ndarray:
    """Fill short empty runs along Y columns (trunk above body on same X/Z)."""
    bridged = volume.copy()
    size_x, _, size_z = bridged.shape

    for x in range(size_x):
        for z in range(size_z):
            column = bridged[x, :, z]
            runs = _true_runs(column)
            if len(runs) < 2:
                continue

            for (bottom_start, bottom_end), (top_start, _top_end) in zip(runs[:-1], runs[1:]):
                gap = top_start - bottom_end - 1
                if gap < min_gap_voxels or gap > max_gap_voxels:
                    continue
                bridged[x, bottom_end + 1 : top_start, z] = True

    return bridged


def _true_runs(column: np.ndarray) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for index, value in enumerate(column):
        if value and start is None:
            start = index
        elif not value and start is not None:
            runs.append((start, index - 1))
            start = None
    if start is not None:
        runs.append((start, len(column) - 1))
    return runs


def bridge_mesh_gaps(
    mesh: trimesh.Trimesh,
    *,
    max_gap_m: float,
    min_gap_m: float = 0.02,
    min_face_ratio: float = 0.03,
    bridge_radius_m: float | None = None,
) -> trimesh.Trimesh:
    """Add short bridge geometry between vertically stacked mesh islands."""
    if mesh.body_count <= 1:
        return mesh

    parts = mesh.split(only_watertight=False)
    if len(parts) <= 1:
        return mesh

    largest_faces = max(len(part.faces) for part in parts)
    threshold = max(int(largest_faces * min_face_ratio), 1)
    substantial = [part for part in parts if len(part.faces) >= threshold]
    if len(substantial) <= 1:
        return mesh

    substantial.sort(key=lambda part: float(part.centroid[1]))
    radius = bridge_radius_m
    if radius is None:
        radius = max(max_gap_m * 0.35, 0.012)

    bridges: list[trimesh.Trimesh] = []
    for upper in reversed(substantial):
        lowers = [
            part
            for part in substantial
            if part is not upper and float(part.centroid[1]) < float(upper.centroid[1]) - 0.01
        ]
        if not lowers:
            continue

        best_lower = None
        best_gap = None
        best_points: tuple[np.ndarray, np.ndarray] | None = None

        upper_vertices = upper.vertices
        for lower in lowers:
            gap, point_upper, point_lower = _mesh_surface_gap(upper_vertices, lower.vertices)
            if gap < min_gap_m or gap > max_gap_m:
                continue
            if best_gap is None or gap < best_gap:
                best_gap = gap
                best_lower = lower
                best_points = (point_upper, point_lower)

        if best_lower is None or best_points is None:
            continue

        start, end = best_points
        bridges.append(_bridge_cylinder(start, end, radius=radius, color=_sample_color(upper)))

    if not bridges:
        return mesh

    return cast(trimesh.Trimesh, trimesh.util.concatenate([mesh, *bridges]))


@dataclass(frozen=True)
class _Component:
    label: int
    size: int
    centroid: np.ndarray
    coords: np.ndarray


def _label(volume: np.ndarray) -> tuple[np.ndarray, int]:
    """scipy declares label() loosely; it returns the labeled array and the component count."""
    labeled, count = cast("tuple[np.ndarray, int]", ndimage.label(volume))
    return labeled, int(count)


def _voxel_components(labeled: np.ndarray, count: int) -> list[_Component]:
    components: list[_Component] = []
    for label in range(1, count + 1):
        coords = np.argwhere(labeled == label)
        if len(coords) == 0:
            continue
        components.append(_Component(label, len(coords), coords.mean(axis=0), coords))
    return components


def _component_surface_gap(
    labeled: np.ndarray,
    upper_label: int,
    lower_label: int,
) -> tuple[float | None, np.ndarray | None, np.ndarray | None]:
    upper_coords = np.argwhere(labeled == upper_label)
    lower_coords = np.argwhere(labeled == lower_label)
    if len(upper_coords) == 0 or len(lower_coords) == 0:
        return None, None, None

    tree = KDTree(lower_coords)
    distances, found = tree.query(upper_coords, k=1)
    indices = np.asarray(found)
    nearest = int(np.argmin(distances))
    gap = float(distances[nearest])
    return gap, upper_coords[nearest], lower_coords[int(indices[nearest])]


def _mesh_surface_gap(
    upper_vertices: np.ndarray,
    lower_vertices: np.ndarray,
) -> tuple[float, np.ndarray, np.ndarray]:
    tree = KDTree(lower_vertices)
    distances, found = tree.query(upper_vertices, k=1)
    indices = np.asarray(found)
    nearest = int(np.argmin(distances))
    return (
        float(distances[nearest]),
        upper_vertices[nearest],
        lower_vertices[int(indices[nearest])],
    )


def voxels_on_segment(
    start: Sequence[int] | np.ndarray | None,
    end: Sequence[int] | np.ndarray | None,
) -> list[tuple[int, int, int]]:
    """Voxels on the straight line from ``start`` to ``end``, both ends included, one per step
    along the longest axis (a point gives itself twice). A missing end gives none."""
    if start is None or end is None:
        return []
    x0, y0, z0 = (int(value) for value in start)
    x1, y1, z1 = (int(value) for value in end)
    steps = max(abs(x1 - x0), abs(y1 - y0), abs(z1 - z0), 1)
    voxels: list[tuple[int, int, int]] = []
    for step in range(steps + 1):
        t = step / steps
        voxels.append(
            (
                int(round(x0 + (x1 - x0) * t)),
                int(round(y0 + (y1 - y0) * t)),
                int(round(z0 + (z1 - z0) * t)),
            )
        )
    return voxels


def _bridge_cylinder(
    start: np.ndarray,
    end: np.ndarray,
    *,
    radius: float,
    color: np.ndarray,
) -> trimesh.Trimesh:
    direction = end - start
    height = float(np.linalg.norm(direction))
    if height < 1e-6:
        sphere = trimesh.creation.icosphere(radius=radius)
        sphere.apply_translation(start)
        _paint_mesh(sphere, color)
        return sphere

    cylinder = trimesh.creation.cylinder(radius=radius, height=height, sections=10)
    direction /= height
    z_axis = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    rotation = trimesh.geometry.align_vectors(z_axis, direction)
    if rotation is not None:
        cylinder.apply_transform(rotation)
    midpoint = (start + end) * 0.5
    cylinder.apply_translation(midpoint)
    _paint_mesh(cylinder, color)
    return cylinder


def _sample_color(mesh: trimesh.Trimesh) -> np.ndarray:
    colors = vertex_colors(mesh)
    if colors is None or len(colors) == 0:
        return np.array([200, 200, 200, 255], dtype=np.uint8)
    return colors[len(colors) // 2]


def _paint_mesh(mesh: trimesh.Trimesh, color: np.ndarray) -> None:
    rgba = np.tile(color, (len(mesh.vertices), 1))
    set_vertex_colors(mesh, rgba)
