import numpy as np

from nvc.reconstruct.fusion import _inpaint_depth_holes


def test_inpaint_depth_holes_fills_invalid_pixels() -> None:
    depth = np.ones((5, 5), dtype=np.float32)
    depth[2, 2] = 0.0
    depth[2, 3] = np.nan
    confidence = np.full((5, 5), 2, dtype=np.uint8)
    confidence[2, 2] = 0
    confidence[2, 3] = 0

    filled = _inpaint_depth_holes(depth, confidence, min_confidence=1)

    assert np.isfinite(filled[2, 2])
    assert filled[2, 2] > 0.0
    assert np.isfinite(filled[2, 3])
    assert filled[2, 3] > 0.0
