from __future__ import annotations

import numpy as np
import trimesh
from skimage.measure import marching_cubes

from nvc.ingest.frames import FrameBatch
from nvc.reconstruct.depth import depth_to_metric
from nvc.reconstruct.fusion import (
    MetricDepthFrames,
    _camera_intrinsics,
    _opencv_c2w_from_arkit,
    _z_forward_sign,
    fuse_frames_to_pointcloud,
)
from nvc.reconstruct.meshing import _nearest_vertex_colors, cleanup_mesh
from nvc.reconstruct.visuals import set_vertex_colors
from nvc.types.config import PipelineConfig


def carved_volume_mesh(
    batch: FrameBatch,
    depths: list[np.ndarray],
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str = "unknown",
) -> trimesh.Trimesh:
    """Fuse frames with ray space-carving so gaps under/on the floor stay empty."""
    points, colors = fuse_frames_to_pointcloud(
        batch,
        depths,
        poses,
        config,
        pose_source=pose_source,
    )
    if len(points) < 100:
        msg = "Too few points for carved fusion"
        raise RuntimeError(msg)

    floor_y = float(np.percentile(points[:, 1], 8.0))
    origin = np.array(
        [
            float(np.percentile(points[:, 0], 1.0)) - 0.08,
            floor_y - 0.05,
            float(np.percentile(points[:, 2], 1.0)) - 0.08,
        ],
        dtype=np.float64,
    )
    upper = np.array(
        [
            float(np.percentile(points[:, 0], 99.0)) + 0.08,
            float(np.percentile(points[:, 1], 99.0)) + 0.08,
            float(np.percentile(points[:, 2], 99.0)) + 0.08,
        ],
        dtype=np.float64,
    )

    grid_shape = np.ceil((upper - origin) / config.voxel_size).astype(np.int32) + 1
    grid_shape = np.clip(grid_shape, 16, 96)

    hit = np.zeros(grid_shape, dtype=np.int16)
    empty = np.zeros(grid_shape, dtype=np.int16)
    color_sums = np.zeros((*grid_shape, 3), dtype=np.float64)
    color_counts = np.zeros(grid_shape, dtype=np.int32)

    frame_height, frame_width = batch.frames[0].bgr.shape[:2]
    intrinsic = _camera_intrinsics(frame_width, frame_height, config.horizontal_fov_deg)
    z_forward_sign = _z_forward_sign(pose_source)
    ray_stride = max(config.pointcloud_stride, 4)

    for frame, depth_norm, pose in zip(batch.frames, depths, poses):
        metric_depth = depth_to_metric(
            depth_norm,
            near=config.depth_near_m,
            far=config.depth_far_m,
        )
        cam_pos = pose[:3, 3]
        cam_vox = _world_to_voxel(cam_pos, origin, config.voxel_size, grid_shape)

        fx, fy = intrinsic[0, 0], intrinsic[1, 1]
        cx, cy = intrinsic[0, 2], intrinsic[1, 2]
        rotation = pose[:3, :3]
        translation = pose[:3, 3]
        bgr = frame.bgr

        height, width = metric_depth.shape
        for v in range(0, height, ray_stride):
            for u in range(0, width, ray_stride):
                depth_value = float(metric_depth[v, u])
                if depth_value <= config.depth_near_m or depth_value >= config.depth_far_m:
                    continue

                x_cam = (u - cx) * depth_value / fx
                y_cam = (v - cy) * depth_value / fy
                z_cam = z_forward_sign * depth_value
                world_point = rotation @ np.array([x_cam, -y_cam, z_cam]) + translation
                if world_point[1] < floor_y - 0.03:
                    continue

                end_vox = _world_to_voxel(world_point, origin, config.voxel_size, grid_shape)
                if end_vox is None:
                    continue

                for vox in _voxels_on_segment(cam_vox, end_vox)[:-1]:
                    if vox is not None:
                        empty[vox] += 1

                hit[end_vox] += 1
                b, g, r = bgr[v, u]
                color_sums[end_vox] += np.array([r, g, b], dtype=np.float64) / 255.0
                color_counts[end_vox] += 1

    floor_vox_y = max(int((floor_y - origin[1]) / config.voxel_size), 0)
    empty[:, : floor_vox_y + 1, :] = np.maximum(empty[:, : floor_vox_y + 1, :], 1)

    min_hits = 2
    solid = (hit >= min_hits) & (hit > empty)
    if int(solid.sum()) < 50:
        min_hits = 1
        solid = (hit >= min_hits) & (hit > empty)

    if int(solid.sum()) < 20:
        msg = "Carved volume has too few surface voxels"
        raise RuntimeError(msg)

    verts, faces, _, _ = marching_cubes(
        solid.astype(np.float32), level=0.5, spacing=(config.voxel_size,) * 3
    )
    verts += origin

    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=True)
    set_vertex_colors(mesh, _nearest_vertex_colors(points, colors, mesh.vertices))
    return cleanup_mesh(mesh, smooth=False)


def filter_points_by_depth_consistency(
    points: np.ndarray,
    colors: np.ndarray,
    batch: FrameBatch,
    depths: list[np.ndarray],
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str,
    tolerance_m: float = 0.05,
    min_consistent_views: int = 2,
) -> tuple[np.ndarray, np.ndarray]:
    """Drop points that float in front of observed surfaces or lack multi-view support."""
    if len(points) == 0:
        return points, colors

    frame_height, frame_width = batch.frames[0].bgr.shape[:2]
    intrinsic = _camera_intrinsics(frame_width, frame_height, config.horizontal_fov_deg)
    fx, fy = intrinsic[0, 0], intrinsic[1, 1]
    cx, cy = intrinsic[0, 2], intrinsic[1, 2]
    use_opencv = pose_source in {"arkit", "arcore"}

    consistent = np.zeros(len(points), dtype=np.int32)
    rejected = np.zeros(len(points), dtype=bool)

    for depth_norm, pose in zip(depths, poses):
        metric_depth = depth_to_metric(
            depth_norm,
            near=config.depth_near_m,
            far=config.depth_far_m,
        )
        c2w = _opencv_c2w_from_arkit(pose) if use_opencv else pose
        w2c = np.linalg.inv(c2w)
        height, width = metric_depth.shape

        for index, point in enumerate(points):
            if rejected[index]:
                continue
            hom = np.array([point[0], point[1], point[2], 1.0])
            cam = w2c @ hom
            z = float(cam[2])
            if z <= config.depth_near_m:
                continue
            u = fx * cam[0] / z + cx
            v = fy * cam[1] / z + cy
            ui = int(round(u))
            vi = int(round(v))
            if ui < 0 or vi < 0 or ui >= width or vi >= height:
                continue

            observed = float(metric_depth[vi, ui])
            if observed <= config.depth_near_m or observed >= config.depth_far_m:
                continue

            if z + tolerance_m < observed:
                rejected[index] = True
                continue
            if abs(z - observed) <= tolerance_m:
                consistent[index] += 1

    keep = (~rejected) & (consistent >= min_consistent_views)
    if int(keep.sum()) < 100:
        keep = ~rejected
    return points[keep], colors[keep]


def filter_metric_points_by_depth_consistency(
    points: np.ndarray,
    colors: np.ndarray,
    metric: MetricDepthFrames,
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str,
    tolerance_m: float | None = None,
    min_consistent_views: int | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Drop metric-depth points that float in air or lack multi-view agreement."""
    if len(points) == 0:
        return points, colors

    tolerance = config.metric_consistency_tolerance_m if tolerance_m is None else tolerance_m
    min_views = (
        config.metric_min_consistent_views if min_consistent_views is None else min_consistent_views
    )

    intrinsic = metric.intrinsic
    fx, fy = intrinsic[0, 0], intrinsic[1, 1]
    cx, cy = intrinsic[0, 2], intrinsic[1, 2]
    z_sign = _z_forward_sign(pose_source)

    consistent = np.zeros(len(points), dtype=np.int32)
    rejected = np.zeros(len(points), dtype=bool)

    for depth_map, pose in zip(metric.depths, poses):
        height, width = depth_map.shape
        rotation = pose[:3, :3]
        translation = pose[:3, 3]
        with np.errstate(divide="ignore", over="ignore", invalid="ignore"):
            cam = (points - translation) @ rotation
            depth_at_point = cam[:, 2] / z_sign
            valid = depth_at_point > config.depth_near_m
            if not valid.any():
                continue

            inv_depth = np.zeros(len(points), dtype=np.float64)
            inv_depth[valid] = z_sign / cam[valid, 2]
            u = fx * cam[:, 0] * inv_depth + cx
            v = fy * (-cam[:, 1]) * inv_depth + cy
        ui = np.rint(u).astype(np.int32)
        vi = np.rint(v).astype(np.int32)

        in_bounds = valid & (ui >= 0) & (vi >= 0) & (ui < width) & (vi < height)
        if not in_bounds.any():
            continue

        observed = depth_map[vi[in_bounds], ui[in_bounds]]
        point_depth = depth_at_point[in_bounds]
        obs_valid = (
            np.isfinite(observed)
            & (observed > config.depth_near_m)
            & (observed < config.depth_far_m)
        )
        if not obs_valid.any():
            continue

        idx = np.flatnonzero(in_bounds)
        idx = idx[obs_valid]
        obs = observed[obs_valid]
        pts = point_depth[obs_valid]

        floating = pts + tolerance < obs
        rejected[idx[floating]] = True

        matched = np.abs(pts - obs) <= tolerance
        matched_idx = idx[matched]
        consistent[matched_idx] += 1

    keep = (~rejected) & (consistent >= min_views)
    kept = int(keep.sum())
    if kept < 100:
        keep = ~rejected
        kept = int(keep.sum())

    if kept == 0:
        return points, colors

    print(
        f"  metric depth consistency: {len(points)} -> {kept} points "
        f"(>= {min_views} views, tol {tolerance:.2f} m)",
        flush=True,
    )
    return points[keep], colors[keep]


def _world_to_voxel(
    point: np.ndarray,
    origin: np.ndarray,
    voxel_size: float,
    grid_shape: np.ndarray,
) -> tuple[int, int, int] | None:
    idx = np.floor((point - origin) / voxel_size).astype(np.int32)
    if (
        np.any(idx < 0)
        or idx[0] >= grid_shape[0]
        or idx[1] >= grid_shape[1]
        or idx[2] >= grid_shape[2]
    ):
        return None
    return int(idx[0]), int(idx[1]), int(idx[2])


def _voxels_on_segment(
    start: tuple[int, int, int] | None,
    end: tuple[int, int, int] | None,
) -> list[tuple[int, int, int] | None]:
    if start is None or end is None:
        return []
    x0, y0, z0 = start
    x1, y1, z1 = end
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    dz = abs(z1 - z0)
    steps = max(dx, dy, dz, 1)
    voxels: list[tuple[int, int, int] | None] = []
    for step in range(steps + 1):
        t = step / steps
        xi = int(round(x0 + (x1 - x0) * t))
        yi = int(round(y0 + (y1 - y0) * t))
        zi = int(round(z0 + (z1 - z0) * t))
        voxels.append((xi, yi, zi))
    return voxels
