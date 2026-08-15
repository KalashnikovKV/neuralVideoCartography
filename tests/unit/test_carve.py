import numpy as np

from nvc.reconstruct.carve import _voxels_on_segment


def test_voxels_on_segment_includes_endpoints() -> None:
    voxels = _voxels_on_segment((0, 0, 0), (3, 0, 0))
    assert (0, 0, 0) in voxels
    assert (3, 0, 0) in voxels
    assert len(voxels) >= 4
