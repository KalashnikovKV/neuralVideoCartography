from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from nvc.ingest.frames import FrameBatch, VideoFrame
from nvc.reconstruct.depth import DepthEstimator, depth_to_metric
from nvc.types.config import PipelineConfig


@dataclass(frozen=True)
class MetricDepthFrames:
    """Device-captured depth in meters, one entry per video keyframe."""

    depths: list[np.ndarray]
    confidences: list[Optional[np.ndarray]]
    intrinsic: np.ndarray
    source: str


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
    intrinsic = _camera_intrinsics(frame_width, frame_height, config.horizontal_fov_deg)
    z_forward_sign = _z_forward_sign(pose_source)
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


def fuse_metric_frames_to_pointcloud(
    batch: FrameBatch,
    metric: MetricDepthFrames,
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str = "unknown",
) -> tuple[np.ndarray, np.ndarray]:
    """Back-project device depth maps, which are already metric and mutually consistent."""
    import cv2

    z_forward_sign = _z_forward_sign(pose_source)
    all_points: list[np.ndarray] = []
    all_colors: list[np.ndarray] = []

    for frame, depth, confidence, pose in zip(
        batch.frames,
        metric.depths,
        metric.confidences,
        poses,
    ):
        depth_height, depth_width = depth.shape
        rgb = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2RGB)
        if rgb.shape[:2] != (depth_height, depth_width):
            rgb = cv2.resize(
                rgb,
                (depth_width, depth_height),
                interpolation=cv2.INTER_AREA,
            )

        points, colors = _backproject_metric_frame(
            depth=depth,
            confidence=confidence,
            rgb=rgb,
            intrinsic=metric.intrinsic,
            pose=pose,
            config=config,
            z_forward_sign=z_forward_sign,
        )
        if len(points) > 0:
            all_points.append(points)
            all_colors.append(colors)

    if not all_points:
        msg = "No points generated from device depth maps"
        raise RuntimeError(msg)

    points = np.vstack(all_points)
    colors = np.vstack(all_colors)
    return clip_below_floor(points, colors, config)


def clip_below_floor(
    points: np.ndarray,
    colors: np.ndarray,
    config: PipelineConfig,
) -> tuple[np.ndarray, np.ndarray]:
    """Drop points that fall under the detected floor; they are always noise."""
    if config.floor_y_m is None or len(points) == 0:
        return points, colors

    threshold = config.floor_y_m - config.floor_clip_margin_m
    keep = points[:, 1] >= threshold
    if not keep.any():
        return points, colors

    return points[keep], colors[keep]


def _backproject_metric_frame(
    *,
    depth: np.ndarray,
    confidence: Optional[np.ndarray],
    rgb: np.ndarray,
    intrinsic: np.ndarray,
    pose: np.ndarray,
    config: PipelineConfig,
    z_forward_sign: float,
) -> tuple[np.ndarray, np.ndarray]:
    depth_map = depth
    if config.depth_inpaint_holes:
        depth_map = _inpaint_depth_holes(
            depth,
            confidence,
            min_confidence=config.depth_confidence_min,
        )

    valid = np.isfinite(depth_map)
    valid &= depth_map > config.depth_near_m
    valid &= depth_map < config.depth_far_m

    if confidence is not None and config.depth_confidence_min > 0 and not config.depth_inpaint_holes:
        valid &= confidence >= config.depth_confidence_min

    step = max(config.metric_depth_stride, 1)
    if step > 1:
        stride_mask = np.zeros_like(valid)
        stride_mask[::step, ::step] = True
        valid &= stride_mask

    rows, cols = np.nonzero(valid)
    if rows.size == 0:
        return np.empty((0, 3), dtype=np.float64), np.empty((0, 3), dtype=np.float64)

    depths = depth_map[rows, cols].astype(np.float64)
    fx, fy = intrinsic[0, 0], intrinsic[1, 1]
    cx, cy = intrinsic[0, 2], intrinsic[1, 2]

    x_cam = (cols - cx) * depths / fx
    y_cam = (rows - cy) * depths / fy
    z_cam = z_forward_sign * depths

    camera_points = np.stack([x_cam, -y_cam, z_cam], axis=1)

    # Inputs are finite by construction; numpy on macOS Accelerate raises
    # spurious divide-by-zero flags for large matmuls.
    with np.errstate(divide="ignore", over="ignore", invalid="ignore"):
        world_points = camera_points @ pose[:3, :3].T + pose[:3, 3]
    colors = rgb[rows, cols].astype(np.float64) / 255.0

    return world_points, colors


def fuse_metric_frames_to_mesh(
    batch: FrameBatch,
    metric: MetricDepthFrames,
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str = "unknown",
) -> "trimesh.Trimesh":
    """Fuse device depth via TSDF when enabled, otherwise point cloud meshing."""
    from nvc.reconstruct.meshing import pointcloud_to_mesh

    if config.use_tsdf and _tsdf_stable():
        try:
            print("  using metric TSDF fusion...", flush=True)
            mesh = _fuse_metric_frames_tsdf(
                batch,
                metric,
                poses,
                config,
                pose_source=pose_source,
            )
            return mesh
        except Exception as exc:
            print(f"  metric tsdf failed ({exc}); falling back to point cloud", flush=True)

    points, colors = fuse_metric_frames_to_pointcloud(
        batch,
        metric,
        poses,
        config,
        pose_source=pose_source,
    )
    print(f"  metric depth points: {len(points)}", flush=True)

    points, colors = _restrict_to_capture_zone(
        points,
        colors,
        metric,
        poses,
        config,
        pose_source=pose_source,
    )

    if config.metric_depth_consistency and len(points) > 0:
        from nvc.reconstruct.carve import filter_metric_points_by_depth_consistency
        from nvc.reconstruct.meshing import _downsample

        points, colors = _downsample(
            points,
            colors,
            voxel_size=config.voxel_size,
            max_points=config.max_pointcloud_points,
        )
        points, colors = filter_metric_points_by_depth_consistency(
            points,
            colors,
            metric,
            poses,
            config,
            pose_source=pose_source,
        )

    return pointcloud_to_mesh(
        points,
        colors,
        voxel_size=config.voxel_size,
        max_points=config.max_pointcloud_points,
        method="marching_cubes" if config.mesh_method == "auto" else config.mesh_method,
        config=config,
    )


def _restrict_to_capture_zone(
    points: np.ndarray,
    colors: np.ndarray,
    metric: MetricDepthFrames,
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str,
) -> tuple[np.ndarray, np.ndarray]:
    """Trim the cloud to the aimed-at zone and its support surface.

    Without this the surrounding room dominates the mesh and the subject
    becomes an unnoticeable bump on a large slab.
    """
    from nvc.reconstruct.zone_crop import (
        clip_below_height,
        crop_to_zone,
        estimate_support_height,
        estimate_zone_center,
    )

    if config.zone_size_m is None:
        return points, colors

    if config.zone_center_m is not None:
        center = np.asarray(config.zone_center_m, dtype=np.float64)
    else:
        center = estimate_zone_center(
            metric.depths,
            poses,
            metric.intrinsic,
            z_forward_sign=_z_forward_sign(pose_source),
        )
    if center is None:
        return points, colors

    points, colors = crop_to_zone(points, colors, center, config.zone_size_m)
    print(
        f"  zone {config.zone_size_m:.1f}m at "
        f"({center[0]:.2f}, {center[1]:.2f}, {center[2]:.2f}): {len(points)} points",
        flush=True,
    )

    support = estimate_support_height(points)
    if support is not None:
        points, colors = clip_below_height(
            points,
            colors,
            support,
            config.support_clip_margin_m,
        )
        print(f"  support surface y={support:.3f}m: {len(points)} points", flush=True)

    return points, colors


def fuse_frames_to_mesh(
    batch: FrameBatch,
    depths: list[np.ndarray],
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str = "unknown",
) -> "trimesh.Trimesh":
    """Fuse RGB-D frames into a mesh via TSDF when enabled and stable."""
    import trimesh

    from nvc.reconstruct.meshing import pointcloud_to_mesh

    if config.use_tsdf and _tsdf_stable():
        try:
            print("  using TSDF fusion...", flush=True)
            return _fuse_frames_tsdf(
                batch,
                depths,
                poses,
                config,
                pose_source=pose_source,
            )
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


def _camera_intrinsics(width: int, height: int, horizontal_fov_deg: float) -> np.ndarray:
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


def _z_forward_sign(pose_source: str) -> float:
    if pose_source in {"arkit", "arcore"}:
        return -1.0
    return 1.0


def _opencv_c2w_from_arkit(c2w_arkit: np.ndarray) -> np.ndarray:
    """Convert ARKit/ARCore camera-to-world into OpenCV camera convention (+Z forward)."""
    converted = c2w_arkit.copy()
    converted[:3, :3] = c2w_arkit[:3, :3] @ np.diag([1.0, -1.0, -1.0])
    return converted


def _resolve_zone_center(
    metric: MetricDepthFrames,
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str,
) -> Optional[np.ndarray]:
    if config.zone_center_m is not None:
        return np.asarray(config.zone_center_m, dtype=np.float64)

    from nvc.reconstruct.zone_crop import estimate_zone_center

    return estimate_zone_center(
        metric.depths,
        poses,
        metric.intrinsic,
        z_forward_sign=_z_forward_sign(pose_source),
    )


def _inpaint_depth_holes(
    depth: np.ndarray,
    confidence: Optional[np.ndarray],
    *,
    min_confidence: int,
) -> np.ndarray:
    """Fill small invalid regions so TSDF can bridge thin surfaces."""
    import cv2

    filled = depth.astype(np.float32, copy=True)
    invalid = ~np.isfinite(filled) | (filled <= 0.0)
    if confidence is not None and min_confidence > 0:
        invalid |= confidence < min_confidence

    if not invalid.any() or not (~invalid).any():
        return filled

    valid = ~invalid
    low = float(np.percentile(filled[valid], 5.0))
    high = float(np.percentile(filled[valid], 95.0))
    span = max(high - low, 1e-4)
    normalized = np.clip((filled - low) / span, 0.0, 1.0)
    normalized = np.nan_to_num(normalized, nan=0.0, posinf=1.0, neginf=0.0)
    image_u8 = (normalized * 255.0).astype(np.uint8)
    mask_u8 = invalid.astype(np.uint8) * 255

    inpainted = cv2.inpaint(image_u8, mask_u8, inpaintRadius=3, flags=cv2.INPAINT_TELEA)
    filled[invalid] = low + (inpainted[invalid].astype(np.float32) / 255.0) * span
    return filled


def _fuse_metric_frames_tsdf(
    batch: FrameBatch,
    metric: MetricDepthFrames,
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str,
) -> "trimesh.Trimesh":
    import cv2
    import open3d as o3d
    import trimesh

    depth_height, depth_width = metric.depths[0].shape
    fx, fy = metric.intrinsic[0, 0], metric.intrinsic[1, 1]
    cx, cy = metric.intrinsic[0, 2], metric.intrinsic[1, 2]
    o3d_intrinsic = o3d.camera.PinholeCameraIntrinsic(
        depth_width,
        depth_height,
        fx,
        fy,
        cx,
        cy,
    )

    positions = np.array([pose[:3, 3] for pose in poses], dtype=np.float64)
    zone_center = _resolve_zone_center(metric, poses, config, pose_source=pose_source)

    if zone_center is not None and config.zone_size_m is not None:
        cube_length = float(config.zone_size_m) + 0.5
        origin = zone_center - cube_length * 0.5
        origin[1] = min(float(origin[1]), float(positions[:, 1].min()) - 0.15)
    else:
        lower = positions.min(axis=0) - 0.15
        upper = positions.max(axis=0) + config.depth_far_m * 0.35
        extent = upper - lower
        cube_length = float(max(np.max(extent), 0.8))
        center = (lower + upper) * 0.5
        origin = center - cube_length * 0.5

    resolution = int(min(max(int(cube_length / config.voxel_size), 64), 160))
    volume = o3d.pipelines.integration.UniformTSDFVolume(
        length=cube_length,
        resolution=resolution,
        sdf_trunc=config.voxel_size * 4.0,
        color_type=o3d.pipelines.integration.TSDFVolumeColorType.RGB8,
        origin=origin.tolist(),
    )

    use_opencv_pose = pose_source in {"arkit", "arcore"}

    for frame, depth, confidence, pose in zip(
        batch.frames,
        metric.depths,
        metric.confidences,
        poses,
    ):
        metric_depth = depth.astype(np.float32, copy=True)
        if config.depth_inpaint_holes:
            metric_depth = _inpaint_depth_holes(
                metric_depth,
                confidence,
                min_confidence=config.depth_confidence_min,
            )
        elif confidence is not None and config.depth_confidence_min > 0:
            metric_depth = metric_depth.copy()
            metric_depth[confidence < config.depth_confidence_min] = 0.0

        metric_depth[~np.isfinite(metric_depth)] = 0.0
        metric_depth[metric_depth < config.depth_near_m] = 0.0
        metric_depth[metric_depth > config.depth_far_m] = 0.0

        rgb = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2RGB)
        if rgb.shape[:2] != (depth_height, depth_width):
            rgb = cv2.resize(
                rgb,
                (depth_width, depth_height),
                interpolation=cv2.INTER_AREA,
            )

        depth_image = o3d.geometry.Image(metric_depth)
        color_image = o3d.geometry.Image(rgb)
        rgbd = o3d.geometry.RGBDImage.create_from_color_and_depth(
            color_image,
            depth_image,
            depth_scale=1.0,
            depth_trunc=config.depth_far_m,
            convert_rgb_to_intensity=False,
        )

        c2w = _opencv_c2w_from_arkit(pose) if use_opencv_pose else pose
        w2c = np.linalg.inv(c2w)
        volume.integrate(rgbd, o3d_intrinsic, w2c)

    o3d_mesh = volume.extract_triangle_mesh()
    o3d_mesh.compute_vertex_normals()

    vertices = np.asarray(o3d_mesh.vertices, dtype=np.float64)
    faces = np.asarray(o3d_mesh.triangles, dtype=np.int64)
    colors = np.asarray(o3d_mesh.vertex_colors, dtype=np.float64)

    mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=True)
    if len(colors) == len(vertices):
        rgba = np.column_stack([
            (np.clip(colors, 0.0, 1.0) * 255).astype(np.uint8),
            np.full(len(colors), 255, dtype=np.uint8),
        ])
        mesh.visual.vertex_colors = rgba

    mesh = _crop_mesh_to_capture_zone(mesh, metric, poses, config, pose_source=pose_source)

    from nvc.reconstruct.meshing import clip_mesh_below_floor

    mesh = clip_mesh_below_floor(mesh, config)
    print(
        f"  metric TSDF mesh: {len(mesh.vertices)} verts, {len(mesh.faces)} faces",
        flush=True,
    )
    return mesh


def _crop_mesh_to_capture_zone(
    mesh: "trimesh.Trimesh",
    metric: MetricDepthFrames,
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str,
) -> "trimesh.Trimesh":
    """Apply the same zone/support trimming used for point clouds."""
    from nvc.reconstruct.zone_crop import estimate_support_height

    if config.zone_size_m is None or len(mesh.vertices) == 0 or len(mesh.faces) == 0:
        return mesh

    center = _resolve_zone_center(metric, poses, config, pose_source=pose_source)
    if center is None:
        return mesh

    vertices = mesh.vertices
    half = config.zone_size_m / 2.0
    face_centroids = vertices[mesh.faces].mean(axis=1)
    in_zone = (
        (np.abs(face_centroids[:, 0] - center[0]) <= half)
        & (np.abs(face_centroids[:, 2] - center[2]) <= half)
    )

    zone_vertices = vertices[
        (np.abs(vertices[:, 0] - center[0]) <= half)
        & (np.abs(vertices[:, 2] - center[2]) <= half)
    ]
    support = estimate_support_height(zone_vertices) if len(zone_vertices) > 0 else None
    if support is not None:
        in_zone &= face_centroids[:, 1] >= support - config.support_clip_margin_m

    if config.floor_y_m is not None:
        floor_threshold = config.floor_y_m - config.floor_clip_margin_m
        in_zone &= face_centroids[:, 1] >= floor_threshold

    kept_faces = mesh.faces[in_zone]
    if len(kept_faces) == 0:
        return mesh

    print(
        f"  zone {config.zone_size_m:.1f}m at "
        f"({center[0]:.2f}, {center[1]:.2f}, {center[2]:.2f}): "
        f"{len(kept_faces)} faces",
        flush=True,
    )
    if support is not None:
        print(f"  support surface y={support:.3f}m", flush=True)

    cropped = trimesh.Trimesh(vertices=vertices, faces=kept_faces, process=True)
    if len(mesh.visual.vertex_colors) == len(vertices):
        cropped.visual.vertex_colors = np.asarray(mesh.visual.vertex_colors)
    return cropped


def _tsdf_available() -> bool:
    try:
        import open3d  # noqa: F401
    except ImportError:
        return False
    return True


def _tsdf_stable() -> bool:
    """Open3D TSDF integration segfaults on some macOS builds."""
    if not _tsdf_available():
        return False
    from nvc.platform.open3d import is_open3d_tsdf_enabled

    return is_open3d_tsdf_enabled()


def _fuse_frames_tsdf(
    batch: FrameBatch,
    depths: list[np.ndarray],
    poses: list[np.ndarray],
    config: PipelineConfig,
    *,
    pose_source: str,
) -> "trimesh.Trimesh":
    import cv2
    import open3d as o3d
    import trimesh

    frame_height, frame_width = batch.frames[0].bgr.shape[:2]
    intrinsic = _camera_intrinsics(frame_width, frame_height, config.horizontal_fov_deg)
    fx, fy = intrinsic[0, 0], intrinsic[1, 1]
    cx, cy = intrinsic[0, 2], intrinsic[1, 2]
    o3d_intrinsic = o3d.camera.PinholeCameraIntrinsic(
        frame_width,
        frame_height,
        fx,
        fy,
        cx,
        cy,
    )

    positions = np.array([pose[:3, 3] for pose in poses], dtype=np.float64)
    lower = positions.min(axis=0) - 0.15
    upper = positions.max(axis=0) + config.depth_far_m * 0.5
    extent = upper - lower
    cube_length = float(max(np.max(extent), 0.8))
    center = (lower + upper) * 0.5
    origin = center - cube_length * 0.5

    volume = o3d.pipelines.integration.UniformTSDFVolume(
        length=cube_length,
        resolution=int(min(max(int(cube_length / config.voxel_size), 64), 160)),
        sdf_trunc=config.voxel_size * 4.0,
        color_type=o3d.pipelines.integration.TSDFVolumeColorType.RGB8,
        origin=origin.tolist(),
    )

    use_opencv_pose = pose_source in {"arkit", "arcore"}

    for frame, depth_norm, pose in zip(batch.frames, depths, poses):
        metric_depth = depth_to_metric(
            depth_norm,
            near=config.depth_near_m,
            far=config.depth_far_m,
        ).astype(np.float32)

        color_rgb = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2RGB)
        depth_image = o3d.geometry.Image(metric_depth)
        color_image = o3d.geometry.Image(color_rgb)
        rgbd = o3d.geometry.RGBDImage.create_from_color_and_depth(
            color_image,
            depth_image,
            depth_scale=1.0,
            depth_trunc=config.depth_far_m,
            convert_rgb_to_intensity=False,
        )

        c2w = _opencv_c2w_from_arkit(pose) if use_opencv_pose else pose
        w2c = np.linalg.inv(c2w)
        volume.integrate(rgbd, o3d_intrinsic, w2c)

    o3d_mesh = volume.extract_triangle_mesh()
    o3d_mesh.compute_vertex_normals()

    vertices = np.asarray(o3d_mesh.vertices, dtype=np.float64)
    faces = np.asarray(o3d_mesh.triangles, dtype=np.int64)
    colors = np.asarray(o3d_mesh.vertex_colors, dtype=np.float64)

    mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=True)
    if len(colors) == len(vertices):
        rgba = np.column_stack([
            (np.clip(colors, 0.0, 1.0) * 255).astype(np.uint8),
            np.full(len(colors), 255, dtype=np.uint8),
        ])
        mesh.visual.vertex_colors = rgba
    return mesh
