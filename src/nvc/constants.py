"""Shared capture and pipeline constants."""

from __future__ import annotations

# Horizontal map footprint (meters).
DEFAULT_ZONE_SIZE_M = 0.8
# Edge of the cube the depth is fused in around the zone centre: the map reaches half of it
# above the centre.
TSDF_CUBE_SIZE_M = DEFAULT_ZONE_SIZE_M + 0.5
# The invisible walls of the collision mesh stand on the edges of the zone square and reach this
# far above its floor: higher than anything the map keeps.
INVISIBLE_WALL_HEIGHT_M = 1.0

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

# Acceptance budgets for a successful map package (TZ §7, pipeline-side).
VISUAL_TRIANGLE_BUDGET = 50_000
COLLISION_TRIANGLE_RATIO = 0.25
COLLISION_FACE_MINIMUM = 100
MAP_GLB_MAX_BYTES = 25 * 1024 * 1024
COLLISION_GLB_MAX_BYTES = 8 * 1024 * 1024
CENTERED_CENTROID_TOLERANCE_M = 1e-4
