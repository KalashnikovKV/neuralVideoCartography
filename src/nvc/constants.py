"""Shared capture and pipeline constants."""

from __future__ import annotations

# Horizontal map footprint (meters).
DEFAULT_ZONE_SIZE_M = 0.8
ZONE_SOFT_TOLERANCE_RATIO = 0.15

CAPTURE_MODE_MAP_ZONE = "map_zone"

# Pose travel above which a capture is treated as room-scale (without map-zone mode).
SMALL_ZONE_POSE_SPAN_M = 1.5

# Metric-depth autotune overrides.
METRIC_DEPTH_MAX_KEYFRAMES = 48
METRIC_DEPTH_VOXEL_SIZE_M = 0.015
METRIC_DEPTH_MAX_POINTS = 120_000
METRIC_DEPTH_STRIDE = 1
METRIC_DEPTH_VOXEL_CLOSING = 2
METRIC_DEPTH_FAR_M = 3.0

# Small-zone monocular autotune.
SMALL_ZONE_DEPTH_NEAR_M = 0.15
SMALL_ZONE_VOXEL_SIZE_M = 0.03
SMALL_ZONE_POINTCLOUD_STRIDE = 8
SMALL_ZONE_MIN_COVERAGE = 0.45
