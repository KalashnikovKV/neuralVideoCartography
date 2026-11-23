"""Open3D capability flags (platform-specific workarounds)."""

from __future__ import annotations

import sys

from nvc.platform.modules import modules_available


def is_open3d_tsdf_enabled() -> bool:
    """TSDF fusion segfaults on macOS with some Open3D builds."""
    return sys.platform != "darwin"


def is_open3d_mesh_cleanup_enabled() -> bool:
    """Poisson smoothing / outlier removal can crash Open3D on macOS."""
    return sys.platform != "darwin"


def open3d_tsdf_usable() -> bool:
    """Open3D is installed and its TSDF integration is safe on this platform."""
    return modules_available("open3d") and is_open3d_tsdf_enabled()


def open3d_mesh_cleanup_usable() -> bool:
    """Open3D is installed and its point-cloud operations are safe on this platform."""
    return modules_available("open3d") and is_open3d_mesh_cleanup_enabled()
