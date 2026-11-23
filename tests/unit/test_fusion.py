import numpy as np

from nvc.reconstruct.fusion import forward_z_sign
from nvc.reconstruct.monocular import normalize_depth_maps_globally


def test_forward_z_sign_for_mobile_sources() -> None:
    assert forward_z_sign("arkit") == -1.0
    assert forward_z_sign("arcore") == -1.0
    assert forward_z_sign("unknown") == 1.0


def test_normalize_depth_maps_globally_uses_shared_range() -> None:
    depths = [
        np.array([[0.0, 1.0], [2.0, 3.0]], dtype=np.float32),
        np.array([[10.0, 11.0], [12.0, 13.0]], dtype=np.float32),
    ]

    normalized = normalize_depth_maps_globally(depths)

    assert normalized[0].min() == 0.0
    assert normalized[1].max() == 1.0
    assert normalized[0].max() < normalized[1].min()
