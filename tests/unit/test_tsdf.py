import numpy as np
import pytest

from nvc.reconstruct.tsdf import _extract_surface, _integrate_frame


def _looking_down(height: float) -> np.ndarray:
    pose = np.eye(4)
    pose[:3, :3] = np.array(
        [
            [1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0],
            [0.0, -1.0, 0.0],
        ]
    )
    pose[:3, 3] = [0.0, height, 0.0]
    return pose


def _fuse(depths: list[float], *, min_weight: float) -> np.ndarray:
    voxel = 0.02
    trunc = 0.08
    origin = np.array([-0.30, -0.12, -0.30])
    shape = (31, 16, 31)
    tsdf = np.ones(shape, dtype=np.float32)
    weight = np.zeros(shape, dtype=np.float32)
    color = np.zeros((*shape, 3), dtype=np.float32)
    intrinsic = np.array([[80.0, 0.0, 16.0], [0.0, 80.0, 16.0], [0.0, 0.0, 1.0]])
    rgb = np.full((32, 32, 3), 0.8, dtype=np.float32)
    for depth in depths:
        _integrate_frame(
            tsdf,
            weight,
            color,
            origin=origin,
            voxel=voxel,
            trunc=trunc,
            depth=np.full((32, 32), depth, dtype=np.float32),
            rgb=rgb,
            intrinsic=intrinsic,
            pose=_looking_down(1.0),
            z_sign=-1.0,
            near=0.1,
            far=3.0,
        )
    mesh = _extract_surface(tsdf, weight, color, origin, voxel, min_weight)
    return mesh.vertices[:, 1]


def test_one_depth_plane_is_a_single_sheet() -> None:
    heights = _fuse([1.0], min_weight=1.0)

    assert len(heights) > 20
    assert abs(float(np.median(heights))) < 0.02
    assert float(np.ptp(heights)) < 0.03


def test_two_close_depths_stay_one_sheet() -> None:
    heights = _fuse([1.0, 1.03], min_weight=1.0)

    assert float(np.ptp(heights)) < 0.04
    assert abs(float(np.median(heights)) + 0.015) < 0.02


def test_a_single_view_is_not_enough_when_two_are_required() -> None:
    with pytest.raises(RuntimeError):
        _fuse([1.0], min_weight=2.0)
