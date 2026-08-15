import numpy as np
import pytest

from nvc.ingest.frames import FrameBatch, VideoFrame
from nvc.reconstruct.fusion import (
    MetricDepthFrames,
    clip_below_floor,
    fuse_metric_frames_to_pointcloud,
)
from nvc.types.config import PipelineConfig

WIDTH = 4
HEIGHT = 3
INTRINSIC = np.array(
    [[100.0, 0.0, 2.0], [0.0, 100.0, 1.5], [0.0, 0.0, 1.0]],
    dtype=np.float64,
)


def make_batch() -> FrameBatch:
    bgr = np.full((HEIGHT, WIDTH, 3), 128, dtype=np.uint8)
    frame = VideoFrame(index=0, timestamp_sec=0.0, bgr=bgr)
    return FrameBatch(
        frames=[frame],
        width=WIDTH,
        height=HEIGHT,
        fps=30.0,
        duration_sec=1.0,
        total_frame_count=30,
    )


def make_config(**overrides: object) -> PipelineConfig:
    base = {
        "depth_near_m": 0.3,
        "depth_far_m": 6.0,
        "metric_depth_stride": 1,
        "depth_confidence_min": 0,
        "depth_inpaint_holes": False,
    }
    base.update(overrides)
    return PipelineConfig(**base)


def test_backprojects_metric_depth_in_arkit_convention() -> None:
    depth = np.ones((HEIGHT, WIDTH), dtype=np.float32)
    metric = MetricDepthFrames(
        depths=[depth],
        confidences=[None],
        intrinsic=INTRINSIC,
        source="arkit_scene_depth",
    )

    points, colors = fuse_metric_frames_to_pointcloud(
        make_batch(),
        metric,
        [np.eye(4)],
        make_config(),
        pose_source="arkit",
    )

    assert len(points) == WIDTH * HEIGHT
    assert len(colors) == len(points)

    # ARKit looks down -Z, so a 1 m reading lands one meter in front of the camera.
    assert np.allclose(points[:, 2], -1.0)

    # Pixel (row=1, col=2) sits on the principal point in X and half a pixel above it in Y.
    principal = points[1 * WIDTH + 2]
    assert principal[0] == pytest.approx(0.0)
    assert principal[1] == pytest.approx(0.005)


def test_pose_translation_and_rotation_are_applied() -> None:
    depth = np.ones((HEIGHT, WIDTH), dtype=np.float32)
    metric = MetricDepthFrames(
        depths=[depth],
        confidences=[None],
        intrinsic=INTRINSIC,
        source="arkit_scene_depth",
    )

    pose = np.eye(4)
    pose[:3, 3] = [1.0, 2.0, 3.0]

    points, _ = fuse_metric_frames_to_pointcloud(
        make_batch(),
        metric,
        [pose],
        make_config(),
        pose_source="arkit",
    )

    assert np.allclose(points[:, 2], 2.0)
    assert points[1 * WIDTH + 2][0] == pytest.approx(1.0)


def test_low_confidence_samples_are_dropped() -> None:
    depth = np.ones((HEIGHT, WIDTH), dtype=np.float32)
    confidence = np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
    confidence[0, :] = 2

    metric = MetricDepthFrames(
        depths=[depth],
        confidences=[confidence],
        intrinsic=INTRINSIC,
        source="arkit_scene_depth",
    )

    points, _ = fuse_metric_frames_to_pointcloud(
        make_batch(),
        metric,
        [np.eye(4)],
        make_config(depth_confidence_min=1),
        pose_source="arkit",
    )

    assert len(points) == WIDTH


def test_out_of_range_depth_is_dropped() -> None:
    depth = np.ones((HEIGHT, WIDTH), dtype=np.float32)
    depth[0, 0] = 0.0
    depth[0, 1] = np.nan
    depth[0, 2] = 99.0

    metric = MetricDepthFrames(
        depths=[depth],
        confidences=[None],
        intrinsic=INTRINSIC,
        source="arkit_scene_depth",
    )

    points, _ = fuse_metric_frames_to_pointcloud(
        make_batch(),
        metric,
        [np.eye(4)],
        make_config(),
        pose_source="arkit",
    )

    assert len(points) == WIDTH * HEIGHT - 3


def test_clip_below_floor_removes_subfloor_noise() -> None:
    points = np.array(
        [[0.0, 0.5, 0.0], [0.0, -0.02, 0.0], [0.0, -0.9, 0.0]],
        dtype=np.float64,
    )
    colors = np.zeros_like(points)

    clipped, clipped_colors = clip_below_floor(
        points,
        colors,
        make_config(floor_y_m=0.0, floor_clip_margin_m=0.03),
    )

    assert len(clipped) == 2
    assert len(clipped_colors) == 2
    assert clipped[:, 1].min() >= -0.03


def test_clip_below_floor_is_noop_without_floor() -> None:
    points = np.array([[0.0, -5.0, 0.0]], dtype=np.float64)
    colors = np.zeros_like(points)

    clipped, _ = clip_below_floor(points, colors, make_config())

    assert len(clipped) == 1
