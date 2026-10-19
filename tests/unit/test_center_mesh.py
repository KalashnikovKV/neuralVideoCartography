"""Sensor-meter centering. The legacy rule scaled any mesh wider than 8 m down to 6 m."""

from __future__ import annotations

import numpy as np
import trimesh

from nvc.reconstruct.pipeline import center_mesh


def _box(extents: list[float], offset: list[float]) -> trimesh.Trimesh:
    mesh = trimesh.creation.box(extents=extents)
    mesh.apply_translation(offset)
    return mesh


def test_zone_mesh_keeps_extent_and_moves_to_origin() -> None:
    mesh = _box([0.8, 0.05, 0.8], [1.2, 0.4, -0.3])

    centered = center_mesh(mesh)

    assert np.allclose(centered.extents, [0.8, 0.05, 0.8])
    assert np.allclose(centered.centroid, 0.0, atol=1e-6)
    assert np.allclose(mesh.centroid, [1.2, 0.4, -0.3])


def test_extent_of_8m_stays_8m() -> None:
    mesh = _box([8.0, 1.0, 2.0], [3.0, 1.0, 0.0])

    centered = center_mesh(mesh)

    assert np.allclose(centered.extents, [8.0, 1.0, 2.0])
    assert np.allclose(centered.centroid, 0.0, atol=1e-6)


def test_extent_above_8m_is_not_shrunk_to_6m() -> None:
    """Before this change a 10×2×4 m mesh became 6×1.2×2.4 m."""
    mesh = _box([10.0, 2.0, 4.0], [5.0, 1.0, -2.0])

    centered = center_mesh(mesh)

    assert np.allclose(centered.extents, [10.0, 2.0, 4.0])
    assert float(np.max(centered.extents)) == 10.0
    assert np.allclose(centered.centroid, 0.0, atol=1e-6)
    assert len(centered.vertices) == len(mesh.vertices)
    assert len(centered.faces) == len(mesh.faces)
