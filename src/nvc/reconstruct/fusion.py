"""Depth frames and camera conventions shared by the metric (LiDAR) and monocular fusion paths."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from nvc.ingest.frames import VideoFrame
from nvc.reconstruct.visuals import set_vertex_colors
from nvc.types.config import PipelineConfig

if TYPE_CHECKING:
    import trimesh


@dataclass(frozen=True)
class MetricDepthFrames:
    """Device-captured depth in meters, one entry per video keyframe."""

    depths: list[np.ndarray]
    confidences: list[np.ndarray | None]
    intrinsic: np.ndarray
    source: str


def forward_z_sign(pose_source: str) -> float:
    if pose_source in {"arkit", "arcore"}:
        return -1.0
    return 1.0


def opencv_c2w_from_arkit(c2w_arkit: np.ndarray) -> np.ndarray:
    """Convert ARKit/ARCore camera-to-world into OpenCV camera convention (+Z forward)."""
    converted = c2w_arkit.copy()
    converted[:3, :3] = c2w_arkit[:3, :3] @ np.diag([1.0, -1.0, -1.0])
    return converted


def inpaint_depth_holes(
    depth: np.ndarray,
    confidence: np.ndarray | None,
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


def prepare_metric_frame(
    frame: VideoFrame,
    depth: np.ndarray,
    confidence: np.ndarray | None,
    config: PipelineConfig,
) -> tuple[np.ndarray, np.ndarray]:
    """One keyframe for TSDF fusion: depth in metres and the RGB image at the depth size.

    The depth is a new float32 array: holes filled when ``depth_inpaint_holes`` is on, otherwise
    samples under ``depth_confidence_min`` set to 0; samples that are not finite are 0.
    """
    import cv2

    if config.depth_inpaint_holes:
        metres = inpaint_depth_holes(depth, confidence, min_confidence=config.depth_confidence_min)
    else:
        metres = depth.astype(np.float32, copy=True)
        if confidence is not None and config.depth_confidence_min > 0:
            metres[confidence < config.depth_confidence_min] = 0.0
    metres[~np.isfinite(metres)] = 0.0

    rgb = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2RGB)
    if rgb.shape[:2] != metres.shape:
        rgb = cv2.resize(rgb, (metres.shape[1], metres.shape[0]), interpolation=cv2.INTER_AREA)
    return metres, rgb


def open3d_tsdf_mesh(
    frames: Iterable[tuple[np.ndarray, np.ndarray, np.ndarray]],
    *,
    intrinsic: np.ndarray,
    image_size: tuple[int, int],
    origin: np.ndarray,
    cube_length: float,
    config: PipelineConfig,
    pose_source: str,
) -> trimesh.Trimesh:
    """Integrate (depth in metres, RGB, camera-to-world) frames in an Open3D TSDF cube and
    extract its coloured surface. ``image_size`` is (width, height)."""
    import open3d as o3d
    import trimesh

    width, height = image_size
    fx, fy = intrinsic[0, 0], intrinsic[1, 1]
    cx, cy = intrinsic[0, 2], intrinsic[1, 2]
    o3d_intrinsic = o3d.camera.PinholeCameraIntrinsic(width, height, fx, fy, cx, cy)
    volume = o3d.pipelines.integration.UniformTSDFVolume(
        length=cube_length,
        resolution=int(min(max(int(cube_length / config.voxel_size), 64), 160)),
        sdf_trunc=config.voxel_size * 4.0,
        color_type=o3d.pipelines.integration.TSDFVolumeColorType.RGB8,
        origin=origin.tolist(),
    )

    use_opencv_pose = pose_source in {"arkit", "arcore"}
    for depth, rgb, pose in frames:
        depth_image = o3d.geometry.Image(depth)
        color_image = o3d.geometry.Image(rgb)
        rgbd = o3d.geometry.RGBDImage.create_from_color_and_depth(
            color_image,
            depth_image,
            depth_scale=1.0,
            depth_trunc=config.depth_far_m,
            convert_rgb_to_intensity=False,
        )
        c2w = opencv_c2w_from_arkit(pose) if use_opencv_pose else pose
        volume.integrate(rgbd, o3d_intrinsic, np.linalg.inv(c2w))

    o3d_mesh = volume.extract_triangle_mesh()
    o3d_mesh.compute_vertex_normals()

    vertices = np.asarray(o3d_mesh.vertices, dtype=np.float64)
    faces = np.asarray(o3d_mesh.triangles, dtype=np.int64)
    colors = np.asarray(o3d_mesh.vertex_colors, dtype=np.float64)

    mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=True)
    if len(colors) == len(vertices):
        rgba = np.column_stack(
            [
                (np.clip(colors, 0.0, 1.0) * 255).astype(np.uint8),
                np.full(len(colors), 255, dtype=np.uint8),
            ]
        )
        set_vertex_colors(mesh, rgba)
    return mesh
