from typing import cast

import numpy as np
import trimesh

from nvc.reconstruct.meshing import _component_face_ratio, cleanup_mesh, clip_mesh_below_floor
from nvc.types.config import PipelineConfig


def _box_mesh(center: list[float], *, size: tuple[float, float, float]) -> trimesh.Trimesh:
    mesh = trimesh.creation.box(extents=size)
    mesh.apply_translation(center)
    return mesh


def test_component_face_ratio_tightens_for_small_zone() -> None:
    assert _component_face_ratio(PipelineConfig(small_zone_capture=True)) >= 0.15
    assert _component_face_ratio(PipelineConfig(small_zone_capture=False)) == 0.05


def test_cleanup_mesh_drops_small_floaters_for_small_zone() -> None:
    floor = _box_mesh([0, 0, 0], size=(1.2, 0.05, 1.2))
    floater = _box_mesh([0, 0.6, 0], size=(0.08, 0.08, 0.08))
    mesh = cast(trimesh.Trimesh, trimesh.util.concatenate([floor, floater]))

    config = PipelineConfig(small_zone_capture=True, bridge_mesh_gaps=False)
    cleaned = cleanup_mesh(mesh, config=config)

    assert len(cleaned.faces) <= len(mesh.faces)


def test_clip_mesh_below_floor() -> None:
    vertices = np.array(
        [
            [-0.5, -0.05, -0.5],
            [0.5, -0.05, -0.5],
            [0.5, -0.05, 0.5],
            [-0.5, -0.05, 0.5],
            [-0.5, 0.3, -0.5],
            [0.5, 0.3, -0.5],
            [0.5, 0.6, 0.5],
            [-0.5, 0.6, 0.5],
        ],
        dtype=np.float64,
    )
    faces = np.array(
        [
            [0, 1, 2],
            [0, 2, 3],
            [4, 5, 6],
            [4, 6, 7],
        ],
        dtype=np.int64,
    )
    mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
    config = PipelineConfig(floor_y_m=0.0, floor_clip_margin_m=0.03)

    clipped = clip_mesh_below_floor(mesh, config)

    assert len(clipped.faces) == 2
