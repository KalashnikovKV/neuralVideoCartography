"""Lock Open3D platform guard behavior."""

from __future__ import annotations

import sys

from nvc.platform import modules_available
from nvc.platform.open3d import (
    is_open3d_mesh_cleanup_enabled,
    is_open3d_tsdf_enabled,
    open3d_mesh_cleanup_usable,
    open3d_tsdf_usable,
)


def test_platform_module_matches_darwin_guard() -> None:
    expected = sys.platform != "darwin"
    assert is_open3d_tsdf_enabled() is expected
    assert is_open3d_mesh_cleanup_enabled() is expected


def test_tsdf_and_open3d_stable_match_platform_module() -> None:
    assert open3d_tsdf_usable() == is_open3d_tsdf_enabled()
    assert open3d_mesh_cleanup_usable() == is_open3d_mesh_cleanup_enabled()


def test_modules_available_needs_every_module() -> None:
    assert modules_available("json", "math")
    assert not modules_available("json", "nvc_no_such_module")
