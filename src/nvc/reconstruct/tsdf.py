"""TSDF fusion for one capture zone, without Open3D.

Phone depth is noisy, so a point cloud wrapped by marching cubes becomes a
closed crust: a second floor and a second wall around the object. A truncated
signed distance averages the frames into one zero crossing. Triangles are
emitted only where every corner of the cube was actually observed, which
drops the extra crossing at the truncation boundary.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
import trimesh
from skimage.measure import marching_cubes

from nvc.constants import DEFAULT_ZONE_SIZE_M
from nvc.reconstruct.visuals import set_vertex_colors

if TYPE_CHECKING:
    from nvc.ingest.frames import FrameBatch
    from nvc.reconstruct.fusion import MetricDepthFrames
    from nvc.types.config import PipelineConfig


def fuse_metric_depth_tsdf(
    batch: FrameBatch,
    metric: MetricDepthFrames,
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str,
) -> trimesh.Trimesh:
    """Fuse device depth into one surface and crop it to the map zone."""
    import cv2

    from nvc.reconstruct.fusion import (
        _inpaint_depth_holes,
        _resolve_zone_center,
        _z_forward_sign,
    )
    from nvc.reconstruct.meshing import clip_mesh_below_floor
    from nvc.reconstruct.zone_crop import ZoneCropError, clip_mesh_to_zone

    center = _resolve_zone_center(metric, poses, config, pose_source=pose_source)
    if center is None:
        raise ZoneCropError("Map zone center is missing; cannot fuse the 80 cm square.")

    voxel = float(config.voxel_size)
    trunc = voxel * 4.0
    origin, shape = _volume_grid(center, voxel, trunc)
    tsdf = np.ones(shape, dtype=np.float32)
    weight = np.zeros(shape, dtype=np.float32)
    color = np.zeros((*shape, 3), dtype=np.float32)
    z_sign = _z_forward_sign(pose_source)
    grid = _voxel_centers(origin, shape, voxel)
    min_weight = float(max(config.metric_min_consistent_views, 1))

    for frame, depth, confidence, pose in zip(
        batch.frames,
        metric.depths,
        metric.confidences,
        poses,
    ):
        depth_map = depth.astype(np.float32, copy=True)
        if config.depth_inpaint_holes:
            depth_map = _inpaint_depth_holes(
                depth_map,
                confidence,
                min_confidence=config.depth_confidence_min,
            )
        elif confidence is not None and config.depth_confidence_min > 0:
            depth_map = depth_map.copy()
            depth_map[confidence < config.depth_confidence_min] = 0.0
        depth_map[~np.isfinite(depth_map)] = 0.0

        rgb = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2RGB)
        if rgb.shape[:2] != depth_map.shape:
            rgb = cv2.resize(
                rgb,
                (depth_map.shape[1], depth_map.shape[0]),
                interpolation=cv2.INTER_AREA,
            )
        _integrate_frame(
            tsdf,
            weight,
            color,
            origin=origin,
            voxel=voxel,
            trunc=trunc,
            depth=depth_map,
            rgb=rgb.astype(np.float32) / 255.0,
            intrinsic=metric.intrinsic,
            pose=pose,
            z_sign=z_sign,
            near=float(config.depth_near_m),
            far=float(config.depth_far_m),
            grid=grid,
        )

    mesh = _extract_surface(tsdf, weight, color, origin, voxel, min_weight)
    mesh = clip_mesh_to_zone(mesh, center, DEFAULT_ZONE_SIZE_M)
    mesh = clip_mesh_below_floor(mesh, config)
    if len(mesh.faces) == 0:
        raise ZoneCropError("TSDF fusion produced an empty map.")
    return mesh


def _volume_grid(
    center: np.ndarray,
    voxel: float,
    trunc: float,
) -> tuple[np.ndarray, tuple[int, int, int]]:
    half = DEFAULT_ZONE_SIZE_M / 2.0 + trunc
    y0 = float(center[1]) - 0.15
    y1 = float(center[1]) + 0.40
    origin = np.array([float(center[0]) - half, y0, float(center[2]) - half])
    shape = (
        int(np.ceil((2.0 * half) / voxel)) + 1,
        int(np.ceil((y1 - y0) / voxel)) + 1,
        int(np.ceil((2.0 * half) / voxel)) + 1,
    )
    return origin, shape


def _voxel_centers(origin: np.ndarray, shape: tuple[int, ...], voxel: float) -> np.ndarray:
    """World position of every voxel, flattened: the same for every frame of a capture."""
    axes = [origin[axis] + np.arange(shape[axis]) * voxel for axis in range(3)]
    return np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)


def _integrate_frame(
    tsdf: np.ndarray,
    weight: np.ndarray,
    color: np.ndarray,
    *,
    origin: np.ndarray,
    voxel: float,
    trunc: float,
    depth: np.ndarray,
    rgb: np.ndarray,
    intrinsic: np.ndarray,
    pose: np.ndarray,
    z_sign: float,
    near: float,
    far: float,
    grid: np.ndarray | None = None,
) -> None:
    from scipy.ndimage import map_coordinates

    if grid is None:
        grid = _voxel_centers(origin, tsdf.shape, voxel)
    rotation = pose[:3, :3]
    with np.errstate(divide="ignore", over="ignore", invalid="ignore"):
        camera = (grid - pose[:3, 3]) @ rotation
    view_depth = camera[:, 2] / z_sign
    valid = (view_depth > near) & (view_depth < far)
    if not np.any(valid):
        return

    fx, fy = float(intrinsic[0, 0]), float(intrinsic[1, 1])
    cx, cy = float(intrinsic[0, 2]), float(intrinsic[1, 2])
    cols = np.full(len(grid), -1.0)
    rows = np.full(len(grid), -1.0)
    cols[valid] = cx + camera[valid, 0] * fx / view_depth[valid]
    rows[valid] = cy - camera[valid, 1] * fy / view_depth[valid]
    height, width = depth.shape
    valid &= (cols >= 0.0) & (cols <= width - 1.0) & (rows >= 0.0) & (rows <= height - 1.0)
    if not np.any(valid):
        return

    sampled = map_coordinates(
        depth,
        np.vstack([rows[valid], cols[valid]]),
        order=1,
        mode="constant",
        cval=0.0,
    )
    measured = np.zeros(len(grid), dtype=np.float32)
    measured[valid] = sampled
    valid &= (measured > near) & (measured < far)
    sdf = np.zeros(len(grid), dtype=np.float32)
    sdf[valid] = measured[valid] - view_depth[valid].astype(np.float32)
    valid &= sdf >= -trunc
    if not np.any(valid):
        return

    sampled_color = np.stack(
        [
            map_coordinates(
                rgb[:, :, channel],
                np.vstack([rows[valid], cols[valid]]),
                order=1,
                mode="constant",
                cval=0.0,
            )
            for channel in range(3)
        ],
        axis=1,
    )
    update = np.clip(sdf[valid] / trunc, -1.0, 1.0).astype(np.float32)
    flat_weight = weight.ravel()
    flat_tsdf = tsdf.ravel()
    flat_color = color.reshape(-1, 3)
    chosen = np.flatnonzero(valid)
    previous = flat_weight[chosen]
    merged = previous + 1.0
    flat_tsdf[chosen] = (flat_tsdf[chosen] * previous + update) / merged
    flat_color[chosen] = (flat_color[chosen] * previous[:, None] + sampled_color) / merged[:, None]
    flat_weight[chosen] = merged


def _extract_surface(
    tsdf: np.ndarray,
    weight: np.ndarray,
    color: np.ndarray,
    origin: np.ndarray,
    voxel: float,
    min_weight: float,
) -> trimesh.Trimesh:
    field = np.where(weight >= min_weight, tsdf, 1.0).astype(np.float32)
    try:
        verts, faces, _, _ = marching_cubes(field, level=0.0, spacing=(voxel, voxel, voxel))
    except ValueError as exc:
        raise RuntimeError("TSDF did not contain a surface") from exc

    centers = verts[faces].mean(axis=1)
    cube = np.floor(centers / voxel).astype(np.int32)
    limit = np.array(weight.shape, dtype=np.int32) - 2
    cube = np.clip(cube, 0, limit)
    observed = np.ones(len(faces), dtype=bool)
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                observed &= weight[cube[:, 0] + dx, cube[:, 1] + dy, cube[:, 2] + dz] >= min_weight
    faces = faces[observed]
    if len(faces) == 0:
        raise RuntimeError("TSDF surface had no fully observed cubes")

    verts = verts + origin
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    nearest = np.rint((verts - origin) / voxel).astype(np.int32)
    for axis in range(3):
        nearest[:, axis] = np.clip(nearest[:, axis], 0, color.shape[axis] - 1)
    rgb = color[nearest[:, 0], nearest[:, 1], nearest[:, 2]]
    rgba = np.column_stack(
        [
            np.clip(np.rint(rgb * 255.0), 0, 255).astype(np.uint8),
            np.full(len(verts), 255, dtype=np.uint8),
        ]
    )
    set_vertex_colors(mesh, rgba)
    mesh.remove_unreferenced_vertices()
    return mesh
