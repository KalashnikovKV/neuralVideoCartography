"""Fallback for a capture without device depth: depth estimated per frame by a model, fused by
Open3D TSDF, space carving or a point cloud."""

from __future__ import annotations

import numpy as np
import trimesh

from nvc.ingest.frames import FrameBatch, VideoFrame
from nvc.platform.open3d import open3d_tsdf_usable
from nvc.reconstruct.depth import DepthEstimator, depth_to_metric
from nvc.reconstruct.fusion import forward_z_sign, open3d_tsdf_mesh
from nvc.reconstruct.zone_crop import ZoneCropError
from nvc.types.config import PipelineConfig


def estimate_depth_maps(
    batch: FrameBatch,
    estimator: DepthEstimator,
    config: PipelineConfig,
) -> list[np.ndarray]:
    raw_depths: list[np.ndarray] = []
    total = len(batch.frames)
    for index, frame in enumerate(batch.frames, start=1):
        print(f"  depth frame {index}/{total}...", flush=True)
        raw_depths.append(
            estimator.estimate(
                frame.bgr,
                max_width=config.depth_input_width,
                normalize=False,
            )
        )
    return normalize_depth_maps_globally(raw_depths)


def normalize_depth_maps_globally(depths: list[np.ndarray]) -> list[np.ndarray]:
    """Use one shared depth range for all frames to keep multi-view scale consistent."""
    if not depths:
        return []

    stacked = np.concatenate([depth.ravel() for depth in depths])
    low = float(np.percentile(stacked, 2.0))
    high = float(np.percentile(stacked, 98.0))
    span = max(high - low, 1e-8)

    normalized: list[np.ndarray] = []
    for depth in depths:
        scaled = np.clip((depth.astype(np.float64) - low) / span, 0.0, 1.0)
        normalized.append(scaled.astype(np.float32))
    return normalized


def fuse_frames_to_mesh(
    batch: FrameBatch,
    depths: list[np.ndarray],
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str = "unknown",
) -> trimesh.Trimesh:
    """Fuse RGB-D frames into a mesh via TSDF when enabled and stable."""

    from nvc.reconstruct.meshing import pointcloud_to_mesh

    if config.use_tsdf and open3d_tsdf_usable():
        try:
            print("  using TSDF fusion...", flush=True)
            return _fuse_frames_open3d(
                batch,
                depths,
                poses,
                config,
                pose_source=pose_source,
            )
        except ZoneCropError:
            raise
        except Exception as exc:
            print(f"  tsdf fusion failed ({exc}); falling back", flush=True)

    if config.use_carving:
        try:
            from nvc.reconstruct.carve import carved_volume_mesh

            print("  using space carving...", flush=True)
            return carved_volume_mesh(
                batch,
                depths,
                poses,
                config,
                pose_source=pose_source,
            )
        except ZoneCropError:
            raise
        except Exception as exc:
            print(f"  carving failed ({exc}); falling back to point cloud", flush=True)

    points, colors = fuse_frames_to_pointcloud(
        batch,
        depths,
        poses,
        config,
        pose_source=pose_source,
    )

    if config.use_carving:
        try:
            from nvc.reconstruct.carve import filter_points_by_depth_consistency

            points, colors = filter_points_by_depth_consistency(
                points,
                colors,
                batch,
                depths,
                poses,
                config,
                pose_source=pose_source,
            )
        except Exception:
            pass

    return pointcloud_to_mesh(
        points,
        colors,
        voxel_size=config.voxel_size,
        max_points=config.max_pointcloud_points,
        method="marching_cubes" if config.mesh_method == "auto" else config.mesh_method,
        config=config,
    )


def fuse_frames_to_pointcloud(
    batch: FrameBatch,
    depths: list[np.ndarray],
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str = "unknown",
) -> tuple[np.ndarray, np.ndarray]:
    """Back-project depth maps into a colored world-space point cloud."""
    frame_height, frame_width = batch.frames[0].bgr.shape[:2]
    intrinsic = camera_intrinsics(frame_width, frame_height, config.horizontal_fov_deg)
    z_forward_sign = forward_z_sign(pose_source)
    all_points: list[np.ndarray] = []
    all_colors: list[np.ndarray] = []

    for frame, depth_norm, pose in zip(batch.frames, depths, poses):
        points, colors = _backproject_frame(
            frame=frame,
            depth_norm=depth_norm,
            intrinsic=intrinsic,
            pose=pose,
            config=config,
            z_forward_sign=z_forward_sign,
        )
        if len(points) > 0:
            all_points.append(points)
            all_colors.append(colors)

    if not all_points:
        msg = "No points generated from depth maps"
        raise RuntimeError(msg)

    return np.vstack(all_points), np.vstack(all_colors)


def camera_intrinsics(width: int, height: int, horizontal_fov_deg: float) -> np.ndarray:
    fx = width / (2.0 * np.tan(np.radians(horizontal_fov_deg) / 2.0))
    fy = fx
    cx = width / 2.0
    cy = height / 2.0
    return np.array([[fx, 0.0, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]], dtype=np.float64)


def _backproject_frame(
    *,
    frame: VideoFrame,
    depth_norm: np.ndarray,
    intrinsic: np.ndarray,
    pose: np.ndarray,
    config: PipelineConfig,
    z_forward_sign: float,
) -> tuple[np.ndarray, np.ndarray]:
    metric_depth = depth_to_metric(
        depth_norm,
        near=config.depth_near_m,
        far=config.depth_far_m,
    )

    step = config.pointcloud_stride
    height, width = metric_depth.shape
    points: list[np.ndarray] = []
    colors: list[np.ndarray] = []

    fx, fy = intrinsic[0, 0], intrinsic[1, 1]
    cx, cy = intrinsic[0, 2], intrinsic[1, 2]
    rotation = pose[:3, :3]
    translation = pose[:3, 3]

    bgr = frame.bgr
    for v in range(0, height, step):
        for u in range(0, width, step):
            depth_value = float(metric_depth[v, u])
            if depth_value <= config.depth_near_m or depth_value >= config.depth_far_m:
                continue

            x_cam = (u - cx) * depth_value / fx
            y_cam = (v - cy) * depth_value / fy
            z_cam = z_forward_sign * depth_value
            camera_point = np.array([x_cam, -y_cam, z_cam], dtype=np.float64)

            world_point = rotation @ camera_point + translation
            points.append(world_point)

            b, g, r = bgr[v, u]
            colors.append(np.array([r, g, b], dtype=np.float64) / 255.0)

    if not points:
        return np.empty((0, 3), dtype=np.float64), np.empty((0, 3), dtype=np.float64)

    return np.asarray(points, dtype=np.float64), np.asarray(colors, dtype=np.float64)


def _fuse_frames_open3d(
    batch: FrameBatch,
    depths: list[np.ndarray],
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str,
) -> trimesh.Trimesh:
    import cv2

    frame_height, frame_width = batch.frames[0].bgr.shape[:2]
    intrinsic = camera_intrinsics(frame_width, frame_height, config.horizontal_fov_deg)
    positions = np.array([pose[:3, 3] for pose in poses], dtype=np.float64)
    lower = positions.min(axis=0) - 0.15
    upper = positions.max(axis=0) + config.depth_far_m * 0.5
    extent = upper - lower
    cube_length = float(max(np.max(extent), 0.8))
    center = (lower + upper) * 0.5
    origin = center - cube_length * 0.5

    frames = (
        (
            depth_to_metric(depth_norm, near=config.depth_near_m, far=config.depth_far_m).astype(
                np.float32
            ),
            cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2RGB),
            pose,
        )
        for frame, depth_norm, pose in zip(batch.frames, depths, poses)
    )
    return open3d_tsdf_mesh(
        frames,
        intrinsic=intrinsic,
        image_size=(frame_width, frame_height),
        origin=origin,
        cube_length=cube_length,
        config=config,
        pose_source=pose_source,
    )
