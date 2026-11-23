from typing import cast

import numpy as np
import trimesh

from nvc.reconstruct.gap_bridge import (
    bridge_mesh_gaps,
    bridge_vertical_column_gaps,
    bridge_voxel_gaps,
    voxels_on_segment,
)


def test_bridge_vertical_column_gaps_fills_trunk_gap() -> None:
    volume = np.zeros((10, 20, 10), dtype=bool)
    volume[4, 2:5, 4] = True
    volume[4, 10:13, 4] = True

    bridged = bridge_vertical_column_gaps(volume, max_gap_voxels=8, min_gap_voxels=2)
    assert np.all(bridged[4, 5:10, 4])


def test_bridge_voxel_gaps_connects_nearby_islands() -> None:
    volume = np.zeros((24, 24, 24), dtype=bool)
    volume[4:8, 4:8, 4:8] = True
    volume[4:8, 16:20, 4:8] = True

    bridged = bridge_voxel_gaps(
        volume,
        max_gap_voxels=12,
        min_gap_voxels=2,
    )

    labeled, count = __import__("scipy").ndimage.label(bridged)
    assert count == 1


def test_bridge_mesh_gaps_adds_geometry_between_parts() -> None:
    lower = trimesh.creation.box(extents=[0.2, 0.2, 0.2])
    lower.apply_translation([0.0, 0.0, 0.0])

    upper = trimesh.creation.box(extents=[0.12, 0.12, 0.12])
    upper.apply_translation([0.0, 0.18, 0.0])

    mesh = cast(trimesh.Trimesh, trimesh.util.concatenate([lower, upper]))
    assert mesh.body_count == 2

    bridged = bridge_mesh_gaps(mesh, max_gap_m=0.12, min_gap_m=0.01)
    assert len(bridged.faces) > len(mesh.faces)


def test_bridge_mesh_gaps_skips_distant_parts() -> None:
    lower = trimesh.creation.box(extents=[0.2, 0.2, 0.2])
    upper = trimesh.creation.box(extents=[0.1, 0.1, 0.1])
    upper.apply_translation([0.0, 0.8, 0.0])

    mesh = cast(trimesh.Trimesh, trimesh.util.concatenate([lower, upper]))
    bridged = bridge_mesh_gaps(mesh, max_gap_m=0.1, min_gap_m=0.01)
    assert len(bridged.faces) == len(mesh.faces)


def test_voxels_on_segment_includes_endpoints() -> None:
    voxels = voxels_on_segment((0, 0, 0), (3, 0, 0))
    assert voxels == [(0, 0, 0), (1, 0, 0), (2, 0, 0), (3, 0, 0)]
    assert voxels_on_segment(None, (1, 1, 1)) == []
