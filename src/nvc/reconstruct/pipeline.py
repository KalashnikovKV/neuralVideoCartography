from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh

from nvc.constants import DEFAULT_ZONE_SIZE_M, INVISIBLE_WALL_HEIGHT_M
from nvc.errors import NO_SURFACE, CaptureError
from nvc.ingest.depth_bundle import (
    DepthBundleError,
    load_depth_bundle,
    read_depth_frame,
    resolve_depth_for_timestamps,
)
from nvc.ingest.frames import FrameBatch, extract_keyframes
from nvc.ingest.video import IngestResult
from nvc.platform.modules import modules_available
from nvc.reconstruct.depth import DepthEstimator
from nvc.reconstruct.fusion import MetricDepthFrames
from nvc.reconstruct.hole_capping import cap_straight_holes, fill_gap_above_square
from nvc.reconstruct.meshing import (
    append_zone_floor_square,
    cleanup_mesh,
    clip_mesh_above,
    dominant_floor_y,
    drop_downward_faces,
    drop_floor_underside,
    scene_clip_y,
    smooth_above_floor,
    zone_square_y,
    zone_walls,
)
from nvc.reconstruct.metric_fusion import fuse_metric_frames_to_mesh
from nvc.reconstruct.monocular import estimate_depth_maps, fuse_frames_to_mesh
from nvc.reconstruct.poses import (
    PosesRequiredError,
    PoseValidationError,
    load_pose_bundle,
    resolve_poses_for_frames,
)
from nvc.reconstruct.zone_crop import (
    ZoneCropError,
    clip_mesh_to_zone,
    horizontal_span_m,
)
from nvc.types.config import PipelineConfig


@dataclass(frozen=True)
class ReconstructResult:
    mesh: trimesh.Trimesh
    coverage: float
    method: str
    warnings: list[str]
    # Added to capture (ARKit world) coordinates to get map coordinates: the map is centred.
    capture_offset_m: tuple[float, float, float] = (0.0, 0.0, 0.0)
    # Centre of the map zone in capture coordinates: the configured one, or the one fusion
    # estimated without it; None when neither is known.
    zone_center_m: tuple[float, float, float] | None = None
    # Invisible walls on the edges of the zone, in map coordinates, for the collision mesh only;
    # None when they are off.
    collision_walls: trimesh.Trimesh | None = None


class ReconstructionError(CaptureError, RuntimeError):
    """The capture did not produce an 80×80 cm map."""

    code = NO_SURFACE


def reconstruct_geometry(
    ingest: IngestResult,
    config: PipelineConfig,
    *,
    frames: FrameBatch | None = None,
    poses_path: Path | None = None,
    depth_index_path: Path | None = None,
) -> ReconstructResult:
    """Build coarse geometry from ingested video."""
    if config.require_poses and poses_path is None:
        msg = "Camera poses are required. Provide --poses poses.json from ARKit/ARCore capture."
        raise PosesRequiredError(msg)

    if frames is None:
        frames = extract_keyframes(ingest.video_path, config)

    if frames is None or not frames.frames:
        raise ReconstructionError("Could not extract frames from the video.")

    # OpenCV and Open3D: enough for captures with device (LiDAR) depth.
    if not modules_available("cv2", "open3d"):
        msg = 'Geometry dependencies missing. Install with: pip install -e ".[worker]"'
        raise ReconstructionError(msg)

    try:
        mesh, method, zone_center, walls = _reconstruct_from_frames(
            frames, config, poses_path, depth_index_path
        )
    except (
        PoseValidationError,
        PosesRequiredError,
        ZoneCropError,
        ReconstructionError,
        DepthBundleError,
    ):
        raise
    except Exception as exc:
        raise ReconstructionError(f"Depth reconstruction failed ({exc}).") from exc

    offset = -np.asarray(mesh.centroid, dtype=np.float64)
    mesh = center_mesh(mesh)
    if walls is not None:
        walls = walls.copy()
        walls.apply_translation(offset)
    return ReconstructResult(
        mesh=mesh,
        coverage=_estimate_coverage(ingest, len(frames.frames)),
        method=method,
        warnings=[],
        capture_offset_m=(float(offset[0]), float(offset[1]), float(offset[2])),
        zone_center_m=None
        if zone_center is None
        else (float(zone_center[0]), float(zone_center[1]), float(zone_center[2])),
        collision_walls=walls,
    )


def _log(message: str) -> None:
    print(message, flush=True)


def _reconstruct_from_frames(
    batch: FrameBatch,
    config: PipelineConfig,
    poses_path: Path | None,
    depth_index_path: Path | None,
) -> tuple[trimesh.Trimesh, str, np.ndarray | None, trimesh.Trimesh | None]:
    if poses_path is None:
        msg = "Camera poses are required for depth fusion."
        raise PosesRequiredError(msg)

    pose_bundle = load_pose_bundle(poses_path)
    poses = resolve_poses_for_frames(
        pose_bundle,
        batch.frames,
        max_timestamp_gap_sec=config.max_pose_timestamp_gap_sec,
    )

    metric = _load_metric_depth(batch, config, depth_index_path)
    zone_center = (
        None if config.zone_center_m is None else np.asarray(config.zone_center_m, dtype=np.float64)
    )

    if metric is not None:
        _log(
            f"[1/4] device depth ({len(metric.depths)} frames, {metric.source}, "
            f"poses={pose_bundle.source})..."
        )
        _log("[2/4] fusing depth...")
        mesh, fused_center = fuse_metric_frames_to_mesh(
            batch,
            metric,
            poses,
            config,
            pose_source=pose_bundle.source,
        )
        if zone_center is None:
            zone_center = fused_center
        method = "metric_depth_fusion"
        fused_tsdf = True
    else:
        _log(
            f"[1/4] depth estimation ({len(batch.frames)} frames, {config.depth_model}, "
            f"poses={pose_bundle.source})..."
        )
        # PyTorch and transformers estimate depth when the capture has none.
        if not modules_available("torch", "transformers"):
            msg = 'No device depth and no depth model. Install with: pip install -e ".[full]"'
            raise ReconstructionError(msg)
        estimator = DepthEstimator(model_name=config.depth_model)
        depth_maps = estimate_depth_maps(batch, estimator, config)

        _log("[2/4] fusing point cloud...")
        mesh = fuse_frames_to_mesh(
            batch,
            depth_maps,
            poses,
            config,
            pose_source=pose_bundle.source,
        )
        method = "depth_fusion"
        fused_tsdf = False

    _log(f"[2/4] mesh: {len(mesh.vertices)} verts, {len(mesh.faces)} faces")

    _log("[3/4] post-processing mesh...")
    if fused_tsdf:
        mesh = cleanup_mesh(mesh, config=config, bridge=False)
        _log("  TSDF surface kept")
    else:
        mesh = cleanup_mesh(mesh, config=config)
        before = len(mesh.faces)
        floor_level = dominant_floor_y(mesh)
        if floor_level is None:
            mesh = drop_downward_faces(mesh)
            _log(f"  dropped underside: {before} -> {len(mesh.faces)} faces")
        else:
            mesh = drop_floor_underside(mesh, floor_level)
            # Smoothing uses the floor of the mesh after the underside is gone, as before.
            floor_after = dominant_floor_y(mesh)
            mesh = smooth_above_floor(mesh, floor_level if floor_after is None else floor_after)
            _log(f"  floor underside removed, object smoothed: {before} -> {len(mesh.faces)} faces")
    floor_y = dominant_floor_y(mesh)
    mesh = _clip_to_map_zone(mesh, zone_center)
    clip_y = scene_clip_y(mesh, floor_y)
    before = len(mesh.faces)
    mesh = clip_mesh_above(mesh, clip_y)
    _log(f"  cut below the scene: {before} -> {len(mesh.faces)} faces")
    before = len(mesh.faces)
    mesh = cap_straight_holes(mesh)
    _log(f"  straight hole caps: {before} -> {len(mesh.faces)} faces")
    floor_level = floor_y if floor_y is not None else clip_y
    mesh = _lay_zone_floor(mesh, config, floor_level, zone_center)
    walls = _zone_walls(mesh, config, floor_level, zone_center)
    _log(f"[4/4] mesh: {len(mesh.vertices)} verts, {len(mesh.faces)} faces")
    return mesh, method, zone_center, walls


def _load_metric_depth(
    batch: FrameBatch,
    config: PipelineConfig,
    depth_index_path: Path | None,
) -> MetricDepthFrames | None:
    """Match device depth maps to keyframes; falls back to None when unusable."""
    if not config.use_metric_depth or depth_index_path is None:
        return None

    try:
        bundle = load_depth_bundle(depth_index_path)
    except DepthBundleError as exc:
        _log(f"  device depth unusable ({exc}); falling back to monocular depth")
        return None

    if bundle is None:
        return None

    timestamps = [frame.timestamp_sec for frame in batch.frames]
    refs = resolve_depth_for_timestamps(
        bundle,
        timestamps,
        max_gap_sec=config.max_depth_timestamp_gap_sec,
    )

    missing = sum(1 for ref in refs if ref is None)
    if missing:
        _log(f"  {missing}/{len(refs)} keyframes have no device depth; using monocular depth")
        return None

    depths: list[np.ndarray] = []
    confidences: list[np.ndarray | None] = []
    for ref in refs:
        assert ref is not None  # refs without depth returned None above
        depth, confidence = read_depth_frame(bundle, ref)
        depths.append(depth)
        confidences.append(confidence)

    return MetricDepthFrames(
        depths=depths,
        confidences=confidences,
        intrinsic=bundle.intrinsics,
        source=bundle.source,
    )


def _lay_zone_floor(
    mesh: trimesh.Trimesh,
    config: PipelineConfig,
    floor_y: float | None,
    zone_center: np.ndarray | None,
) -> trimesh.Trimesh:
    """Put the capture-zone square under the scene and close the gap above it."""
    if len(mesh.faces) == 0 or not config.safety_square:
        if not config.safety_square:
            _log("  zone floor square off")
        return mesh
    if floor_y is None:
        floor_y = float(mesh.bounds[0, 1])
    center = _zone_square_center(mesh, zone_center)
    size_m = DEFAULT_ZONE_SIZE_M
    square_y = zone_square_y(mesh, floor_y)
    before = len(mesh.faces)
    mesh = fill_gap_above_square(mesh, square_y)
    _log(f"  gap down to the square: {before} -> {len(mesh.faces)} faces")
    _log(f"  zone floor square {size_m:.2f} m")
    return append_zone_floor_square(
        mesh,
        center=center,
        size_m=size_m,
        floor_y=floor_y,
        square_y=square_y,
    )


def _zone_square_center(mesh: trimesh.Trimesh, zone_center: np.ndarray | None) -> np.ndarray:
    """Centre of the zone square: the zone centre, or the middle of the map without one."""
    if zone_center is not None:
        return zone_center
    bounds = mesh.bounds
    return np.array([(bounds[0, 0] + bounds[1, 0]) / 2.0, 0.0, (bounds[0, 2] + bounds[1, 2]) / 2.0])


def _zone_walls(
    mesh: trimesh.Trimesh,
    config: PipelineConfig,
    floor_y: float | None,
    zone_center: np.ndarray | None,
) -> trimesh.Trimesh | None:
    """Invisible walls on the edges of the same square the map is cut to and the safety square
    covers, from the bottom of the map to INVISIBLE_WALL_HEIGHT_M above its floor."""
    if len(mesh.faces) == 0 or not config.invisible_walls:
        if not config.invisible_walls:
            _log("  invisible walls off")
        return None
    if floor_y is None:
        floor_y = float(mesh.bounds[0, 1])
    size_m = DEFAULT_ZONE_SIZE_M
    walls = zone_walls(
        center=_zone_square_center(mesh, zone_center),
        size_m=size_m,
        bottom_y=float(mesh.bounds[0, 1]),
        top_y=float(floor_y) + INVISIBLE_WALL_HEIGHT_M,
    )
    _log(f"  invisible walls on the {size_m:.2f} m square, {INVISIBLE_WALL_HEIGHT_M:.2f} m high")
    return walls


def _clip_to_map_zone(mesh: trimesh.Trimesh, zone_center: np.ndarray | None) -> trimesh.Trimesh:
    """Cut the finished map to the 80×80 cm square."""
    size_m = DEFAULT_ZONE_SIZE_M
    if zone_center is not None:
        mesh = clip_mesh_to_zone(mesh, zone_center, size_m)
    if horizontal_span_m(mesh) <= size_m + 1e-3:
        return mesh
    raise ZoneCropError(
        f"The mesh is {horizontal_span_m(mesh):.2f} m across. "
        f"A map must be {size_m:.2f}×{size_m:.2f} m."
    )


def center_mesh(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Move the centroid to the origin. Extents stay in sensor meters."""
    centered = mesh.copy()
    centered.apply_translation(-centered.centroid)
    return centered


def _estimate_coverage(ingest: IngestResult, extracted_frames: int) -> float:
    if ingest.duration_sec <= 0:
        return 0.0

    expected = max(int(ingest.duration_sec / 0.5), 1)
    base = min(extracted_frames / expected, 1.0)
    if ingest.has_poses:
        base = min(base + 0.15, 1.0)
    return round(base, 3)
