from __future__ import annotations

from dataclasses import dataclass
from typing import cast

import numpy as np
import trimesh

from nvc.types.config import PipelineConfig


@dataclass(frozen=True)
class SimplifyResult:
    visual_mesh: trimesh.Trimesh
    collision_mesh: trimesh.Trimesh


def simplify_mesh(
    mesh: trimesh.Trimesh,
    config: PipelineConfig,
    walls: trimesh.Trimesh | None = None,
) -> SimplifyResult:
    """Reduce mesh complexity to a recognizable game-ready budget. ``walls`` (the invisible
    walls of the zone) are added to the collision mesh only."""
    visual = _decimate_to_budget(mesh, config.max_triangles)
    # Q3 compares collision with the visual mesh that was actually written; the walls count in
    # the collision budget, so the surface leaves room for them.
    collision_budget = max(int(len(visual.faces) * config.collision_triangle_ratio), 1)
    wall_faces = 0 if walls is None else len(walls.faces)
    collision = _decimate_to_budget(visual, max(collision_budget - wall_faces, 1))
    if walls is not None:
        # Two meshes joined are a mesh; trimesh types the result as any geometry.
        collision = cast(trimesh.Trimesh, trimesh.util.concatenate([collision, walls]))
    return SimplifyResult(visual_mesh=visual, collision_mesh=collision)


def _decimate_to_budget(mesh: trimesh.Trimesh, max_triangles: int) -> trimesh.Trimesh:
    if len(mesh.faces) <= max_triangles:
        return mesh.copy()

    try:
        simplified = mesh.simplify_quadric_decimation(max_triangles)
        if simplified is not None and 0 < len(simplified.faces) <= max_triangles:
            return simplified
    except (ImportError, ModuleNotFoundError, ValueError):
        pass

    return _cluster_decimate(mesh, max_triangles)


def _cluster_decimate(mesh: trimesh.Trimesh, max_triangles: int) -> trimesh.Trimesh:
    """Merge nearby vertices until the face count fits the budget.

    Used when quadric decimation is unavailable. The search keeps the finest
    grid that still lands inside the budget.
    """
    if len(mesh.faces) <= max_triangles or len(mesh.vertices) < 4:
        return mesh.copy()

    finest = float(max(np.max(mesh.extents), 1e-4))
    low = finest / 10_000.0
    high = finest
    best: trimesh.Trimesh | None = None
    for _ in range(18):
        voxel = (low + high) / 2.0
        candidate = _collapse_vertices(mesh, voxel)
        if 0 < len(candidate.faces) <= max_triangles:
            best = candidate
            high = voxel
        else:
            low = voxel
    return best if best is not None else mesh.copy()


def _collapse_vertices(mesh: trimesh.Trimesh, voxel: float) -> trimesh.Trimesh:
    if voxel <= 0.0:
        return mesh.copy()

    keys = np.round(np.asarray(mesh.vertices, dtype=np.float64) / voxel).astype(np.int64)
    unique, inverse = np.unique(keys, axis=0, return_inverse=True)
    grouped = np.zeros((len(unique), 3), dtype=np.float64)
    np.add.at(grouped, inverse, mesh.vertices)
    counts = np.bincount(inverse, minlength=len(unique))
    grouped /= counts[:, None]

    faces = inverse[np.asarray(mesh.faces)]
    keep = (
        (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])
    )
    faces = faces[keep]
    if len(faces) == 0:
        return trimesh.Trimesh()

    order = np.sort(faces, axis=1)
    _, first = np.unique(order, axis=0, return_index=True)
    faces = faces[np.sort(first)]
    collapsed = trimesh.Trimesh(vertices=grouped, faces=faces, process=False)
    collapsed.remove_unreferenced_vertices()
    return collapsed
