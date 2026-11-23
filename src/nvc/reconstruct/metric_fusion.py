"""Fusion of device (LiDAR) depth: the acceptance path.

Open3D TSDF where it is stable, otherwise the numpy TSDF of ``tsdf.py``; either way the surface
is cut to the 80 cm map zone.
"""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
import trimesh

from nvc.constants import DEFAULT_ZONE_SIZE_M
from nvc.ingest.frames import FrameBatch
from nvc.platform.open3d import open3d_tsdf_usable
from nvc.reconstruct.fusion import (
    MetricDepthFrames,
    forward_z_sign,
    open3d_tsdf_mesh,
    prepare_metric_frame,
)
from nvc.reconstruct.meshing import clip_mesh_below_floor
from nvc.reconstruct.tsdf import fuse_metric_depth_tsdf
from nvc.reconstruct.zone_crop import ZoneCropError, clip_mesh_to_zone, estimate_zone_center
from nvc.types.config import PipelineConfig


def fuse_metric_frames_to_mesh(
    batch: FrameBatch,
    metric: MetricDepthFrames,
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str = "unknown",
) -> tuple[trimesh.Trimesh, np.ndarray | None]:
    """Fuse device depth into one surface cut to the map zone. Open3D TSDF is used only where
    it is stable.

    Also returns the zone centre the Open3D path cut to (the configured one, or the one it
    estimated without it). The numpy TSDF returns None: a capture without a zone anchor has
    never had its estimated centre carried past fusion on that path.
    """
    zone_center = resolve_zone_center(metric, poses, config, pose_source=pose_source)
    if config.use_tsdf and open3d_tsdf_usable():
        try:
            print("  using metric TSDF fusion...", flush=True)
            mesh = _fuse_metric_frames_open3d(
                batch,
                metric,
                poses,
                config,
                pose_source=pose_source,
                zone_center=zone_center,
            )
            return mesh, zone_center
        except ZoneCropError:
            raise
        except Exception as exc:
            print(f"  metric tsdf failed ({exc}); falling back to numpy TSDF", flush=True)

    print("  fusing numpy TSDF...", flush=True)
    mesh = fuse_metric_depth_tsdf(
        batch,
        metric,
        poses,
        config,
        pose_source=pose_source,
        zone_center=zone_center,
    )
    print(f"  numpy TSDF mesh: {len(mesh.vertices)} verts, {len(mesh.faces)} faces", flush=True)
    return mesh, None


def resolve_zone_center(
    metric: MetricDepthFrames,
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str,
) -> np.ndarray | None:
    if config.zone_center_m is not None:
        return np.asarray(config.zone_center_m, dtype=np.float64)

    return estimate_zone_center(
        metric.depths,
        poses,
        metric.intrinsic,
        z_forward_sign=forward_z_sign(pose_source),
    )


def _fuse_metric_frames_open3d(
    batch: FrameBatch,
    metric: MetricDepthFrames,
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str,
    zone_center: np.ndarray | None,
) -> trimesh.Trimesh:
    depth_height, depth_width = metric.depths[0].shape
    positions = np.array([pose[:3, 3] for pose in poses], dtype=np.float64)

    if zone_center is not None:
        cube_length = DEFAULT_ZONE_SIZE_M + 0.5
        origin = zone_center - cube_length * 0.5
        origin[1] = min(float(origin[1]), float(positions[:, 1].min()) - 0.15)
    else:
        lower = positions.min(axis=0) - 0.15
        upper = positions.max(axis=0) + config.depth_far_m * 0.35
        extent = upper - lower
        cube_length = float(max(np.max(extent), 0.8))
        center = (lower + upper) * 0.5
        origin = center - cube_length * 0.5

    def frames() -> Iterator[tuple[np.ndarray, np.ndarray, np.ndarray]]:
        for frame, depth, confidence, pose in zip(
            batch.frames, metric.depths, metric.confidences, poses
        ):
            metres, rgb = prepare_metric_frame(frame, depth, confidence, config)
            metres[metres < config.depth_near_m] = 0.0
            metres[metres > config.depth_far_m] = 0.0
            yield metres, rgb, pose

    mesh = open3d_tsdf_mesh(
        frames(),
        intrinsic=metric.intrinsic,
        image_size=(depth_width, depth_height),
        origin=origin,
        cube_length=cube_length,
        config=config,
        pose_source=pose_source,
    )
    mesh = _crop_mesh_to_capture_zone(mesh, zone_center)

    mesh = clip_mesh_below_floor(mesh, config)
    print(
        f"  metric TSDF mesh: {len(mesh.vertices)} verts, {len(mesh.faces)} faces",
        flush=True,
    )
    return mesh


def _crop_mesh_to_capture_zone(
    mesh: trimesh.Trimesh,
    center: np.ndarray | None,
) -> trimesh.Trimesh:
    """Cut the mesh down to the map square. The surrounding room is discarded."""
    if len(mesh.vertices) == 0 or len(mesh.faces) == 0:
        raise ZoneCropError("Reconstruction produced an empty mesh.")

    size_m = DEFAULT_ZONE_SIZE_M
    if center is None:
        raise ZoneCropError("Map zone center is missing; cannot crop to the 80 cm square.")

    cropped = clip_mesh_to_zone(mesh, center, size_m)
    print(
        f"  zone {size_m:.2f}m at "
        f"({center[0]:.2f}, {center[1]:.2f}, {center[2]:.2f}): "
        f"{len(cropped.faces)} faces",
        flush=True,
    )
    return cropped
