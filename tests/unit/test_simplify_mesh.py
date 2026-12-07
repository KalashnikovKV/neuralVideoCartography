"""Mesh simplification behavior."""

from __future__ import annotations

import numpy as np
import pytest
import trimesh

from nvc.reconstruct.meshing import zone_walls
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


def test_the_invisible_walls_are_in_the_collision_budget_and_not_in_the_visual_mesh() -> None:
    mesh = trimesh.creation.icosphere(subdivisions=4)  # radius 1, 5,120 faces
    walls = zone_walls(center=np.zeros(3), size_m=2.4, bottom_y=-1.0, top_y=2.0)
    config = PipelineConfig(max_triangles=10_000, collision_triangle_ratio=0.25)

    result = simplify_mesh(mesh, config, walls=walls)

    visual_faces = len(result.visual_mesh.faces)
    assert visual_faces == len(mesh.faces)
    assert result.visual_mesh.bounds[1, 1] == pytest.approx(1.0)
    # The walls are in the collision mesh, which stays within its budget with them.
    assert len(result.collision_mesh.faces) <= int(visual_faces * config.collision_triangle_ratio)
    assert result.collision_mesh.bounds[1, 1] == pytest.approx(2.0)
    assert result.collision_mesh.extents[[0, 2]] == pytest.approx([2.4, 2.4])
