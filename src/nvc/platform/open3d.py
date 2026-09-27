"""Open3D capability flags (platform-specific workarounds)."""

from __future__ import annotations

import sys


def is_open3d_tsdf_enabled() -> bool:
    """TSDF fusion segfaults on macOS with some Open3D builds."""
    return sys.platform != "darwin"


def is_open3d_mesh_cleanup_enabled() -> bool:
    """Poisson smoothing / outlier removal can crash Open3D on macOS."""
    return sys.platform != "darwin"
