from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from nvc.constants import COLLISION_TRIANGLE_RATIO, VISUAL_TRIANGLE_BUDGET


class PipelineConfig(BaseModel):
    """Pipeline parameters for video → map transformation."""

    max_triangles: int = Field(default=VISUAL_TRIANGLE_BUDGET, ge=1000)
    collision_triangle_ratio: float = Field(default=COLLISION_TRIANGLE_RATIO, gt=0.0, le=1.0)
    min_coverage: float = Field(default=0.5, ge=0.0, le=1.0)
    keyframe_interval_sec: float = Field(default=0.5, gt=0.0)
    max_keyframes: int = Field(default=12, ge=4, le=128)
    processing_width: int = Field(default=960, ge=320, le=1920)
    depth_input_width: int = Field(default=518, ge=256, le=1024)
    depth_model: str = Field(default="depth-anything/Depth-Anything-V2-Small-hf")
    horizontal_fov_deg: float = Field(default=62.0, gt=10.0, lt=120.0)
    depth_near_m: float = Field(default=0.3, gt=0.0)
    depth_far_m: float = Field(default=6.0, gt=0.5)
    pointcloud_stride: int = Field(default=10, ge=1, le=20)
    voxel_size: float = Field(default=0.08, gt=0.01, le=0.5)
    max_pointcloud_points: int = Field(default=40_000, ge=5_000, le=200_000)
    require_poses: bool = Field(default=True)
    max_pose_timestamp_gap_sec: float = Field(default=0.25, gt=0.0, le=2.0)
    use_tsdf: bool = Field(default=False)
    use_carving: bool = Field(default=True)
    small_zone_capture: bool = Field(default=False)
    mesh_method: str = Field(default="auto")

    use_metric_depth: bool = Field(default=True)
    depth_confidence_min: int = Field(default=1, ge=0, le=2)
    metric_depth_stride: int = Field(default=2, ge=1, le=8)
    max_depth_timestamp_gap_sec: float = Field(default=0.2, gt=0.0, le=2.0)
    floor_y_m: float | None = Field(default=None)
    floor_clip_margin_m: float = Field(default=0.03, ge=0.0, le=0.5)
    zone_center_m: list[float] | None = Field(default=None, min_length=3, max_length=3)

    bridge_mesh_gaps: bool = Field(default=True)
    max_bridge_gap_m: float = Field(default=0.15, gt=0.0, le=0.5)
    min_bridge_gap_m: float = Field(default=0.02, ge=0.0, le=0.2)
    voxel_closing_iterations: int = Field(default=1, ge=0, le=6)
    depth_inpaint_holes: bool = Field(default=True)
    min_component_face_ratio: float = Field(default=0.05, ge=0.01, le=0.5)
    metric_min_consistent_views: int = Field(default=2, ge=1, le=8)
    safety_square: bool = Field(
        default=True,
        description="White square under the map. Turn off from the capture app.",
    )
    invisible_walls: bool = Field(
        default=True,
        description="Invisible walls on the edges of the map zone, in collision.glb only, so a "
        "character stops at the edge. Turn off from the capture app.",
    )
    colour_from_frames: bool = Field(
        default=True,
        description="Colour the finished map again from the full-size video frames; "
        "off, it keeps the colours of the depth fusion.",
    )


class PipelineInput(BaseModel):
    """Input bundle accepted by the pipeline."""

    video: Path
    poses: Path | None = None
    metadata: Path | None = None
    config: PipelineConfig = Field(default_factory=PipelineConfig)

    model_config = {"arbitrary_types_allowed": True}
