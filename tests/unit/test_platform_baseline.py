"""Lock Open3D platform guard behavior."""

from __future__ import annotations

import sys

from nvc.platform.open3d import is_open3d_mesh_cleanup_enabled, is_open3d_tsdf_enabled
from nvc.reconstruct.fusion import _tsdf_stable
from nvc.reconstruct.meshing import _open3d_stable


def test_platform_module_matches_darwin_guard() -> None:
    expected = sys.platform != "darwin"
    assert is_open3d_tsdf_enabled() is expected
    assert is_open3d_mesh_cleanup_enabled() is expected


def test_tsdf_and_open3d_stable_match_platform_module() -> None:
    assert _tsdf_stable() == is_open3d_tsdf_enabled()
    assert _open3d_stable() == is_open3d_mesh_cleanup_enabled()
