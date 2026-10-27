"""Characterization tests for metadata helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nvc.constants import DEFAULT_ZONE_SIZE_M
from nvc.ingest.metadata import (
    CaptureMetadata,
    is_small_zone_capture,
    load_capture_metadata,
    metadata_is_map_zone,
    tune_config_for_capture,
)
from nvc.types.config import PipelineConfig


def test_load_capture_metadata_missing_file_returns_none(tmp_path: Path) -> None:
    assert load_capture_metadata(tmp_path / "missing.json") is None
    assert load_capture_metadata(None) is None


def test_load_capture_metadata_ignores_unknown_fields(metadata_fixture_dir: Path) -> None:
    path = metadata_fixture_dir / "lidar_no_anchor.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["device_model"] = "iPhone"
    payload["os_version"] = "iOS 26.6"
    path.write_text(json.dumps(payload), encoding="utf-8")

    metadata = load_capture_metadata(path)
    assert metadata is not None
    assert metadata.capture_mode == "map_zone"


@pytest.mark.parametrize(
    ("capture_mode", "expected"),
    [
        ("map_zone", True),
        ("map_zone_1m", False),
        ("room_scan", False),
        (None, False),
    ],
)
def test_metadata_is_map_zone(capture_mode: str | None, expected: bool) -> None:
    metadata = CaptureMetadata(capture_mode=capture_mode)
    assert metadata_is_map_zone(metadata) is expected
    assert metadata_is_map_zone(None) is False


def test_metadata_is_map_zone_when_zone_anchor_present() -> None:
    metadata = CaptureMetadata.model_validate(
        {"capture_mode": "room_scan", "zone_anchor": {"size_m": 0.8, "center": [0, 0, 0]}}
    )
    assert metadata_is_map_zone(metadata) is True


@pytest.mark.parametrize(
    ("capture_mode", "pose_span", "expected"),
    [
        ("map_zone", None, True),
        ("map_zone", 2.0, True),
        ("map_zone_1m", None, False),
        (None, 0.99, True),
        (None, 1.5, True),
        (None, 1.51, False),
        ("room_scan", 0.5, True),
    ],
)
def test_is_small_zone_capture(
    capture_mode: str | None,
    pose_span: float | None,
    expected: bool,
) -> None:
    metadata = CaptureMetadata(capture_mode=capture_mode) if capture_mode else None
    assert is_small_zone_capture(metadata, pose_span) is expected


def test_tune_config_map_zone_lidar_without_anchor_uses_default_zone(
    zone_poses_path: Path,
    metadata_fixture_dir: Path,
) -> None:
    path = metadata_fixture_dir / "lidar_no_anchor.json"
    metadata = load_capture_metadata(path)
    config, notes = tune_config_for_capture(
        PipelineConfig(),
        metadata=metadata,
        poses_path=zone_poses_path,
    )

    assert config.zone_size_m == pytest.approx(DEFAULT_ZONE_SIZE_M)
    assert config.depth_far_m == pytest.approx(3.0)
    assert config.max_keyframes == 48
    assert config.voxel_size == pytest.approx(0.015)
    assert config.small_zone_capture is True
    assert any(f"zone crop {DEFAULT_ZONE_SIZE_M:.1f}m" in note for note in notes)


def test_tune_config_zone_anchor_size_is_source_of_truth(
    zone_poses_path: Path,
    metadata_fixture_dir: Path,
) -> None:
    path = metadata_fixture_dir / "lidar_zone_anchor_0_8.json"
    metadata = load_capture_metadata(path)
    config, notes = tune_config_for_capture(
        PipelineConfig(),
        metadata=metadata,
        poses_path=zone_poses_path,
    )

    assert config.zone_size_m == pytest.approx(0.8)
    assert config.zone_center_m == pytest.approx([0.43, -0.71, -0.58])
    assert any("zone crop 0.8m" in note for note in notes)


def test_tune_config_map_zone_mode_is_small_zone_even_with_room_poses(
    room_poses_path: Path,
    metadata_fixture_dir: Path,
) -> None:
    path = metadata_fixture_dir / "map_zone_minimal.json"
    metadata = load_capture_metadata(path)
    config, notes = tune_config_for_capture(
        PipelineConfig(),
        metadata=metadata,
        poses_path=room_poses_path,
    )

    assert config.small_zone_capture is True
    assert config.depth_near_m == pytest.approx(0.15)
    assert any("small-zone" in note for note in notes)


def test_tune_config_no_metadata_no_poses_uses_80cm_zone() -> None:
    config, notes = tune_config_for_capture(PipelineConfig())
    assert config.zone_size_m == pytest.approx(DEFAULT_ZONE_SIZE_M)
    assert any(f"zone crop {DEFAULT_ZONE_SIZE_M:.1f}m" in note for note in notes)


def test_zone_anchor_default_size_m_is_0_8() -> None:
    anchor = CaptureMetadata.model_validate(
        {
            "zone_anchor": {
                "center": [0.0, 0.0, 0.0],
            }
        }
    ).zone_anchor
    assert anchor is not None
    assert anchor.size_m == pytest.approx(0.8)


def test_capture_can_turn_the_safety_square_off() -> None:
    tuned, notes = tune_config_for_capture(
        PipelineConfig(),
        metadata=CaptureMetadata(safety_square=False),
    )

    assert tuned.safety_square is False
    assert "safety square off" in notes


def test_missing_safety_square_keeps_the_square_on() -> None:
    tuned, _notes = tune_config_for_capture(PipelineConfig(), metadata=CaptureMetadata())

    assert tuned.safety_square is True
