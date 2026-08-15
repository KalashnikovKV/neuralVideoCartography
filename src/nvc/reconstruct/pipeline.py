from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh

from nvc.ingest.depth_bundle import (
    DepthBundleError,
    load_depth_bundle,
    read_depth_frame,
    resolve_depth_for_timestamps,
)
from nvc.ingest.frames import FrameBatch, extract_keyframes
from nvc.ingest.video import IngestResult
from nvc.reconstruct.depth import DepthEstimator
from nvc.reconstruct.fusion import (
    MetricDepthFrames,
    estimate_depth_maps,
    fuse_frames_to_mesh,
    fuse_metric_frames_to_mesh,
)
from nvc.reconstruct.meshing import cleanup_mesh
from nvc.reconstruct.poses import (
    PoseValidationError,
    PosesRequiredError,
    load_pose_bundle,
    resolve_poses_for_frames,
)
from nvc.types.config import PipelineConfig


@dataclass(frozen=True)
class ReconstructResult:
    mesh: trimesh.Trimesh
    coverage: float
    method: str
    warnings: list[str]


def reconstruct_geometry(
    ingest: IngestResult,
    config: PipelineConfig,
    *,
    frames: FrameBatch | None = None,
    poses_path: Path | None = None,
    depth_index_path: Path | None = None,
) -> ReconstructResult:
    """Build coarse geometry from ingested video."""
    warnings: list[str] = []

    if config.require_poses and poses_path is None:
        msg = "Camera poses are required. Provide --poses poses.json from ARKit/ARCore capture."
        raise PosesRequiredError(msg)

    if frames is None:
        frames = extract_keyframes(ingest.video_path, config)

    if frames is None or not frames.frames:
        warnings.append("Could not extract frames from video; using placeholder geometry.")
        return ReconstructResult(
            mesh=_placeholder_room_mesh(),
            coverage=_estimate_coverage(ingest, 0),
            method="placeholder",
            warnings=warnings,
        )

    if not _ml_deps_available():
        warnings.append(
            "ML dependencies missing. Install with: pip install -e \".[full]\""
        )
        return ReconstructResult(
            mesh=_placeholder_room_mesh(),
            coverage=_estimate_coverage(ingest, len(frames.frames)),
            method="placeholder",
            warnings=warnings,
        )

    try:
        mesh, method = _reconstruct_from_frames(frames, config, poses_path, depth_index_path)
    except (PoseValidationError, PosesRequiredError):
        raise
    except Exception as exc:
        warnings.append(f"Depth reconstruction failed ({exc}); using placeholder geometry.")
        return ReconstructResult(
            mesh=_placeholder_room_mesh(),
            coverage=_estimate_coverage(ingest, len(frames.frames)),
            method="placeholder",
            warnings=warnings,
        )

    return ReconstructResult(
        mesh=mesh,
        coverage=_estimate_coverage(ingest, len(frames.frames)),
        method=method,
        warnings=warnings,
    )


def _log(message: str) -> None:
    print(message, flush=True)


def _reconstruct_from_frames(
    batch: FrameBatch,
    config: PipelineConfig,
    poses_path: Path | None,
    depth_index_path: Path | None,
) -> tuple[trimesh.Trimesh, str]:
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

    if metric is not None:
        _log(
            f"[1/4] device depth ({len(metric.depths)} frames, {metric.source}, "
            f"poses={pose_bundle.source})..."
        )
        _log("[2/4] fusing point cloud...")
        mesh = fuse_metric_frames_to_mesh(
            batch,
            metric,
            poses,
            config,
            pose_source=pose_bundle.source,
        )
        method = "metric_depth_fusion"
    else:
        _log(
            f"[1/4] depth estimation ({len(batch.frames)} frames, {config.depth_model}, "
            f"poses={pose_bundle.source})..."
        )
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

    _log(f"[2/4] point cloud mesh: {len(mesh.vertices)} verts, {len(mesh.faces)} faces")

    _log("[3/4] post-processing mesh...")
    mesh = cleanup_mesh(mesh, smooth=False, config=config)
    mesh = _center_and_scale(mesh)
    _log(f"[4/4] mesh: {len(mesh.vertices)} verts, {len(mesh.faces)} faces")
    return mesh, method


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
        depth, confidence = read_depth_frame(bundle, ref)
        depths.append(depth)
        confidences.append(confidence)

    return MetricDepthFrames(
        depths=depths,
        confidences=confidences,
        intrinsic=bundle.intrinsics,
        source=bundle.source,
    )


def _center_and_scale(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    mesh = mesh.copy()
    mesh.apply_translation(-mesh.centroid)
    extents = mesh.extents
    max_extent = float(np.max(extents)) if len(extents) else 1.0
    if max_extent > 8.0:
        mesh.apply_scale(6.0 / max_extent)
    return mesh


def _ml_deps_available() -> bool:
    try:
        import cv2  # noqa: F401
        import open3d  # noqa: F401
        import torch  # noqa: F401
        import transformers  # noqa: F401
    except ImportError:
        return False
    return True


def _placeholder_room_mesh() -> trimesh.Trimesh:
    floor = trimesh.creation.box(extents=[4.0, 0.1, 4.0])
    floor.apply_translation([0.0, -0.05, 0.0])

    ceiling = trimesh.creation.box(extents=[4.0, 0.1, 4.0])
    ceiling.apply_translation([0.0, 3.05, 0.0])

    walls = []
    wall_specs = [
        ([4.0, 3.0, 0.1], [0.0, 1.5, -2.05]),
        ([4.0, 3.0, 0.1], [0.0, 1.5, 2.05]),
        ([0.1, 3.0, 4.0], [-2.05, 1.5, 0.0]),
        ([0.1, 3.0, 4.0], [2.05, 1.5, 0.0]),
    ]
    for extents, translation in wall_specs:
        wall = trimesh.creation.box(extents=extents)
        wall.apply_translation(translation)
        walls.append(wall)

    return trimesh.util.concatenate([floor, ceiling, *walls])


def _estimate_coverage(ingest: IngestResult, extracted_frames: int) -> float:
    if ingest.duration_sec <= 0:
        return 0.0

    expected = max(int(ingest.duration_sec / 0.5), 1)
    base = min(extracted_frames / expected, 1.0)
    if ingest.has_poses:
        base = min(base + 0.15, 1.0)
    return round(base, 3)
