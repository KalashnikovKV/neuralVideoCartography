from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    import numpy as np

from pydantic import BaseModel, Field

from nvc.reconstruct.poses import load_pose_bundle
from nvc.types.config import PipelineConfig


class CameraIntrinsicsMetadata(BaseModel):
    """Pinhole intrinsics in pixels, as reported by ARKit/ARCore."""

    fx: float = Field(gt=0.0)
    fy: float = Field(gt=0.0)
    cx: float
    cy: float
    width: int = Field(gt=0)
    height: int = Field(gt=0)

    @property
    def horizontal_fov_deg(self) -> float:
        return float(2.0 * math.degrees(math.atan(self.width / (2.0 * self.fx))))

    def matrix_for(self, width: int, height: int) -> "np.ndarray":
        """Rescale intrinsics to a different image resolution."""
        import numpy as np

        scale_x = width / self.width
        scale_y = height / self.height
        return np.array(
            [
                [self.fx * scale_x, 0.0, self.cx * scale_x],
                [0.0, self.fy * scale_y, self.cy * scale_y],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )


class FloorPlaneMetadata(BaseModel):
    """Dominant horizontal plane detected on device."""

    y: float
    normal: Optional[list[float]] = None
    center: Optional[list[float]] = None
    extent: Optional[list[float]] = None
    classification: Optional[str] = None
    source: Optional[str] = None


class DepthMetadata(BaseModel):
    """Availability and layout of device-captured metric depth."""

    available: bool = False
    source: Optional[str] = None
    width: Optional[int] = Field(default=None, gt=0)
    height: Optional[int] = Field(default=None, gt=0)
    frame_count: Optional[int] = Field(default=None, ge=0)
    index: Optional[str] = None


class ZoneAnchorMetadata(BaseModel):
    """1×1 m zone locked when the operator tapped Record (green AR square)."""

    size_m: float = Field(default=1.0, gt=0.0)
    center: list[float]
    transform: Optional[list[list[float]]] = None
    source: Optional[str] = None
    locked_at_recording_start: Optional[bool] = None


class CaptureMetadata(BaseModel):
    """Optional fields written by nvc-capture alongside video and poses."""

    capture_mode: Optional[str] = None
    duration_sec: Optional[float] = Field(default=None, gt=0.0)
    horizontal_fov_deg: Optional[float] = Field(default=None, gt=10.0, lt=120.0)
    video_width: Optional[int] = Field(default=None, ge=320)
    video_height: Optional[int] = Field(default=None, ge=240)
    camera_intrinsics: Optional[CameraIntrinsicsMetadata] = None
    floor_plane: Optional[FloorPlaneMetadata] = None
    depth: Optional[DepthMetadata] = None
    zone_anchor: Optional[ZoneAnchorMetadata] = None

    model_config = {"extra": "ignore"}


def load_capture_metadata(path: Path | str | None) -> Optional[CaptureMetadata]:
    if path is None:
        return None

    metadata_path = Path(path).expanduser().resolve()
    if not metadata_path.is_file():
        return None

    payload = json.loads(metadata_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return None

    return CaptureMetadata.model_validate(payload)


def resolve_depth_index_path(
    metadata_path: Path | str | None,
    metadata: Optional[CaptureMetadata],
) -> Optional[Path]:
    """Locate depth/index.json relative to metadata.json."""
    if metadata_path is None or metadata is None:
        return None
    if metadata.depth is None or not metadata.depth.available:
        return None

    relative = metadata.depth.index or "depth/index.json"
    candidate = Path(metadata_path).expanduser().resolve().parent / relative
    return candidate if candidate.is_file() else None


def estimate_pose_horizontal_span_m(poses_path: Path | str | None) -> Optional[float]:
    """Largest horizontal camera travel extent from poses.json (X/Z, Y-up)."""
    if poses_path is None:
        return None

    bundle = load_pose_bundle(Path(poses_path))
    if not bundle.frames:
        return None

    xs = [frame.transform[0, 3] for frame in bundle.frames]
    zs = [frame.transform[2, 3] for frame in bundle.frames]
    span_x = float(max(xs) - min(xs))
    span_z = float(max(zs) - min(zs))
    return max(span_x, span_z)


def metadata_is_map_zone(metadata: Optional[CaptureMetadata]) -> bool:
    return metadata is not None and metadata.capture_mode == "map_zone_1m"


def is_small_zone_capture(
    metadata: Optional[CaptureMetadata],
    pose_span_m: Optional[float],
) -> bool:
    if metadata is not None and metadata.capture_mode == "map_zone_1m":
        return True
    return pose_span_m is not None and pose_span_m <= 1.5


def tune_config_for_capture(
    config: PipelineConfig,
    *,
    metadata: Optional[CaptureMetadata] = None,
    poses_path: Path | str | None = None,
) -> tuple[PipelineConfig, list[str]]:
    """Apply capture-aware defaults without overriding explicit config values."""
    updates: dict[str, Any] = {}
    notes: list[str] = []
    defaults = PipelineConfig()

    if config.horizontal_fov_deg == defaults.horizontal_fov_deg and metadata is not None:
        if metadata.camera_intrinsics is not None:
            fov = metadata.camera_intrinsics.horizontal_fov_deg
            updates["horizontal_fov_deg"] = fov
            notes.append(f"intrinsics fov={fov:.1f}deg")
        elif metadata.horizontal_fov_deg is not None:
            updates["horizontal_fov_deg"] = metadata.horizontal_fov_deg

    if metadata is not None and metadata.floor_plane is not None:
        if config.floor_y_m is None:
            updates["floor_y_m"] = metadata.floor_plane.y
            notes.append(f"floor y={metadata.floor_plane.y:.3f}m")

    if metadata is not None and metadata.zone_anchor is not None:
        anchor = metadata.zone_anchor
        if len(anchor.center) >= 3 and config.zone_center_m is None:
            updates["zone_center_m"] = anchor.center[:3]
            notes.append(
                "zone anchor "
                f"({anchor.center[0]:.2f}, {anchor.center[1]:.2f}, {anchor.center[2]:.2f})"
            )
        if config.zone_size_m is None:
            updates["zone_size_m"] = anchor.size_m
            notes.append(f"zone size {anchor.size_m:.1f}m from app")

    has_metric_depth = (
        metadata is not None and metadata.depth is not None and metadata.depth.available
    )
    if has_metric_depth:
        # Device depth needs no neural inference, so more views are nearly free.
        if config.max_keyframes == defaults.max_keyframes:
            updates["max_keyframes"] = 48
            notes.append("metric depth max_keyframes=48")
        if config.keyframe_interval_sec == defaults.keyframe_interval_sec:
            updates["keyframe_interval_sec"] = 0.25
        if config.voxel_size == defaults.voxel_size:
            updates["voxel_size"] = 0.015
            notes.append("metric depth voxel_size=0.015")
        if config.max_pointcloud_points == defaults.max_pointcloud_points:
            updates["max_pointcloud_points"] = 120_000
        if config.use_tsdf == defaults.use_tsdf and sys.platform != "darwin":
            updates["use_tsdf"] = True
            notes.append("metric depth use_tsdf=True")
        if config.metric_depth_stride == defaults.metric_depth_stride:
            updates["metric_depth_stride"] = 1
            notes.append("metric depth stride=1")
        if config.voxel_closing_iterations == defaults.voxel_closing_iterations:
            updates["voxel_closing_iterations"] = 2

    pose_span_m = estimate_pose_horizontal_span_m(poses_path)
    if not is_small_zone_capture(metadata, pose_span_m):
        if updates:
            return config.model_copy(update=updates), notes
        return config, notes

    zone_span_m = pose_span_m if pose_span_m is not None else 1.0

    if has_metric_depth:
        # Device depth is already correctly scaled, and the zone crop removes the
        # surroundings. A tight far plane here would only cut away the subject's
        # own support surface, which sits further away than the pose span.
        auto_depth_far = 3.0
        if config.zone_size_m is None:
            updates["zone_size_m"] = 1.0 if metadata_is_map_zone(metadata) else max(1.0, zone_span_m + 0.5)
            notes.append(f"zone crop {updates['zone_size_m']:.1f}m")
    else:
        auto_depth_far = min(2.0, max(1.0, zone_span_m * 1.2 + 0.25))

    if config.depth_far_m == defaults.depth_far_m:
        updates["depth_far_m"] = auto_depth_far
        notes.append(f"small-zone depth_far_m={auto_depth_far:.2f}")
    if config.depth_near_m == defaults.depth_near_m:
        updates["depth_near_m"] = 0.15
        notes.append("small-zone depth_near_m=0.15")
    if not has_metric_depth and config.voxel_size == defaults.voxel_size:
        updates["voxel_size"] = 0.03
        notes.append("small-zone voxel_size=0.03")
    if config.pointcloud_stride == defaults.pointcloud_stride:
        updates["pointcloud_stride"] = 8
    if config.min_coverage == defaults.min_coverage:
        updates["min_coverage"] = 0.45
    updates["small_zone_capture"] = True

    return config.model_copy(update=updates), notes
