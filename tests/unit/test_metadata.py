import json
from pathlib import Path

import pytest

from nvc.ingest.metadata import (
    estimate_pose_horizontal_span_m,
    load_capture_metadata,
    resolve_depth_index_path,
    tune_config_for_capture,
)
from nvc.types.config import PipelineConfig


@pytest.fixture
def zone_poses_path(tmp_path: Path) -> Path:
    xs = [0.0, 0.25, 0.5, 0.75, 0.99]
    frames = []
    for index, x in enumerate(xs):
        frames.append(
            {
                "timestamp_sec": float(index),
                "transform": [
                    [1, 0, 0, x],
                    [0, 1, 0, 0],
                    [0, 0, 1, 0],
                    [0, 0, 0, 1],
                ],
            }
        )

    path = tmp_path / "poses.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "coordinate_system": {
                    "up_axis": "Y",
                    "units": "meters",
                    "convention": "camera_to_world",
                },
                "source": "arkit",
                "frames": frames,
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def zone_metadata_path(tmp_path: Path) -> Path:
    path = tmp_path / "metadata.json"
    path.write_text(
        json.dumps(
            {
                "capture_mode": "map_zone",
                "horizontal_fov_deg": 62,
                "duration_sec": 19.5,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_load_capture_metadata(zone_metadata_path: Path) -> None:
    metadata = load_capture_metadata(zone_metadata_path)
    assert metadata is not None
    assert metadata.capture_mode == "map_zone"
    assert metadata.horizontal_fov_deg == 62.0


def test_estimate_pose_horizontal_span(zone_poses_path: Path) -> None:
    span = estimate_pose_horizontal_span_m(zone_poses_path)
    assert span == pytest.approx(0.99)


def test_tune_config_for_small_zone_capture(
    zone_poses_path: Path,
    zone_metadata_path: Path,
) -> None:
    metadata = load_capture_metadata(zone_metadata_path)
    config, notes = tune_config_for_capture(
        PipelineConfig(),
        metadata=metadata,
        poses_path=zone_poses_path,
    )

    assert config.depth_far_m <= 2.0
    assert config.depth_near_m == 0.15
    assert config.voxel_size == 0.03
    assert config.pointcloud_stride == 8
    assert config.mesh_method == "auto"
    assert any("depth_far_m" in note for note in notes)


@pytest.fixture
def lidar_metadata_path(tmp_path: Path) -> Path:
    (tmp_path / "depth").mkdir(exist_ok=True)
    (tmp_path / "depth" / "index.json").write_text("{}", encoding="utf-8")

    path = tmp_path / "metadata.json"
    path.write_text(
        json.dumps(
            {
                "capture_mode": "map_zone",
                "duration_sec": 19.5,
                "camera_intrinsics": {
                    "fx": 1400.0,
                    "fy": 1400.0,
                    "cx": 960.0,
                    "cy": 720.0,
                    "width": 1920,
                    "height": 1440,
                },
                "floor_plane": {
                    "y": -0.82,
                    "normal": [0.0, 1.0, 0.0],
                    "classification": "floor",
                },
                "depth": {
                    "available": True,
                    "source": "arkit_smoothed_scene_depth",
                    "width": 256,
                    "height": 192,
                    "frame_count": 97,
                    "index": "depth/index.json",
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def test_load_capture_metadata_reads_device_sensors(lidar_metadata_path: Path) -> None:
    metadata = load_capture_metadata(lidar_metadata_path)

    assert metadata is not None
    assert metadata.camera_intrinsics is not None
    assert metadata.camera_intrinsics.horizontal_fov_deg == pytest.approx(68.9, abs=0.5)
    assert metadata.floor_plane is not None
    assert metadata.floor_plane.y == pytest.approx(-0.82)
    assert metadata.depth is not None
    assert metadata.depth.available


def test_resolve_depth_index_path(lidar_metadata_path: Path) -> None:
    metadata = load_capture_metadata(lidar_metadata_path)
    resolved = resolve_depth_index_path(lidar_metadata_path, metadata)

    assert resolved is not None
    assert resolved.name == "index.json"


def test_a_depth_index_outside_the_capture_counts_as_missing(
    lidar_metadata_path: Path, tmp_path: Path
) -> None:
    metadata = load_capture_metadata(lidar_metadata_path)
    assert metadata is not None and metadata.depth is not None
    capture = tmp_path / "capture"
    capture.mkdir()
    (capture / "metadata.json").write_text("{}")
    (tmp_path / "index.json").write_text("{}")  # a real file, but outside the capture
    for index in ("../index.json", str(tmp_path / "index.json"), "depth/in\x00dex.json"):
        outside = metadata.model_copy(
            update={"depth": metadata.depth.model_copy(update={"index": index})}
        )
        assert resolve_depth_index_path(capture / "metadata.json", outside) is None


def test_resolve_depth_index_path_when_unavailable(zone_metadata_path: Path) -> None:
    metadata = load_capture_metadata(zone_metadata_path)
    assert resolve_depth_index_path(zone_metadata_path, metadata) is None


def test_tune_config_uses_intrinsics_and_floor(
    zone_poses_path: Path,
    lidar_metadata_path: Path,
) -> None:
    metadata = load_capture_metadata(lidar_metadata_path)
    config, notes = tune_config_for_capture(
        PipelineConfig(),
        metadata=metadata,
        poses_path=zone_poses_path,
    )

    assert config.horizontal_fov_deg == pytest.approx(68.9, abs=0.5)
    assert config.floor_y_m == pytest.approx(-0.82)
    assert config.max_keyframes == 48
    assert config.voxel_size == pytest.approx(0.015)
    assert any("floor" in note for note in notes)


def test_tune_config_reads_zone_anchor(
    zone_poses_path: Path,
    lidar_metadata_path: Path,
) -> None:
    payload = json.loads(lidar_metadata_path.read_text(encoding="utf-8"))
    payload["zone_anchor"] = {
        "size_m": 1.0,
        "center": [0.43, -0.71, -0.58],
        "source": "arkit_raycast",
        "locked_at_recording_start": True,
    }
    path = lidar_metadata_path.parent / "metadata_with_anchor.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    metadata = load_capture_metadata(path)
    config, notes = tune_config_for_capture(
        PipelineConfig(),
        metadata=metadata,
        poses_path=zone_poses_path,
    )

    assert config.zone_center_m == pytest.approx([0.43, -0.71, -0.58])
    assert any("zone anchor" in note for note in notes)


def test_tune_config_respects_explicit_depth_far(
    zone_poses_path: Path,
    zone_metadata_path: Path,
) -> None:
    metadata = load_capture_metadata(zone_metadata_path)
    config, notes = tune_config_for_capture(
        PipelineConfig(depth_far_m=5.0),
        metadata=metadata,
        poses_path=zone_poses_path,
    )

    assert config.depth_far_m == 5.0
    assert not any("depth_far_m" in note for note in notes)
