"""Mesh simplification behavior."""

from __future__ import annotations

import trimesh

from nvc.simplify.mesh import simplify_mesh
from nvc.types.config import PipelineConfig


def test_simplify_mesh_preserves_small_meshes() -> None:
    mesh = trimesh.creation.box(extents=[0.2, 0.2, 0.2])
    result = simplify_mesh(mesh, PipelineConfig(max_triangles=50_000))
    assert len(result.visual_mesh.faces) == len(mesh.faces)
    assert len(result.collision_mesh.faces) <= len(mesh.faces)


def test_simplify_mesh_collision_budget() -> None:
    mesh = trimesh.creation.icosphere(subdivisions=4)
    config = PipelineConfig(max_triangles=10_000, collision_triangle_ratio=0.25)
    result = simplify_mesh(mesh, config)
    visual_faces = len(result.visual_mesh.faces)
    collision_faces = len(result.collision_mesh.faces)
    assert visual_faces <= len(mesh.faces)
    assert collision_faces <= int(visual_faces * config.collision_triangle_ratio)
    assert collision_faces >= 100
