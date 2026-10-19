"""Tests for unified zone contract and helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nvc.constants import CAPTURE_MODE_MAP_ZONE, DEFAULT_ZONE_SIZE_M
from nvc.ingest.metadata import (
    CaptureMetadata,
    load_capture_metadata,
    metadata_is_map_zone,
    metadata_schema_path,
    resolve_zone_size_m,
    tune_config_for_capture,
)
from nvc.types.config import PipelineConfig


def test_metadata_schema_is_bundled() -> None:
    path = metadata_schema_path()
    assert path.is_file()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["title"] == "NVC Capture Metadata"


@pytest.mark.parametrize(
    ("capture_mode", "expected"),
    [
        (CAPTURE_MODE_MAP_ZONE, True),
        ("map_zone_1m", False),
        ("room_scan", False),
    ],
)
def test_metadata_is_map_zone_accepts_only_map_zone(capture_mode: str, expected: bool) -> None:
    metadata = CaptureMetadata(capture_mode=capture_mode)
    assert metadata_is_map_zone(metadata) is expected


def test_resolve_zone_size_ignores_anchor_size() -> None:
    metadata = CaptureMetadata.model_validate(
        {
            "capture_mode": CAPTURE_MODE_MAP_ZONE,
            "zone_anchor": {"size_m": 0.75, "center": [0, 0, 0]},
        }
    )
    assert resolve_zone_size_m(metadata) == pytest.approx(DEFAULT_ZONE_SIZE_M)


def test_resolve_zone_size_map_zone_without_anchor() -> None:
    metadata = CaptureMetadata(capture_mode=CAPTURE_MODE_MAP_ZONE)
    assert resolve_zone_size_m(metadata) == pytest.approx(DEFAULT_ZONE_SIZE_M)


def test_resolve_zone_size_without_anchor_stays_80cm() -> None:
    metadata = CaptureMetadata(capture_mode="room_scan")
    assert resolve_zone_size_m(metadata, pose_span_m=2.5) == pytest.approx(DEFAULT_ZONE_SIZE_M)


def test_tune_config_map_zone_lidar_without_anchor_uses_default_zone(
    zone_poses_path: Path,
    metadata_fixture_dir: Path,
) -> None:
    path = metadata_fixture_dir / "map_zone_lidar.json"
    metadata = load_capture_metadata(path)
    config, notes = tune_config_for_capture(
        PipelineConfig(),
        metadata=metadata,
        poses_path=zone_poses_path,
    )

    assert config.zone_size_m == pytest.approx(DEFAULT_ZONE_SIZE_M)
    assert any(f"zone crop {DEFAULT_ZONE_SIZE_M:.1f}m" in note for note in notes)


def test_tune_config_zone_anchor_wins_over_fallback(
    zone_poses_path: Path,
    metadata_fixture_dir: Path,
) -> None:
    path = metadata_fixture_dir / "lidar_zone_anchor_0_8.json"
    metadata = load_capture_metadata(path)
    config, _notes = tune_config_for_capture(
        PipelineConfig(),
        metadata=metadata,
        poses_path=zone_poses_path,
    )

    assert config.zone_size_m == pytest.approx(0.8)


def test_build_map_no_autotune_skips_small_zone_tuning(
    tmp_path: Path,
    zone_poses_path: Path,
    metadata_fixture_dir: Path,
) -> None:
    from nvc import build_map
    from nvc.reconstruct.pipeline import ReconstructionError

    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00" * 4096)
    output_dir = tmp_path / "artifact"
    metadata = metadata_fixture_dir / "map_zone_minimal.json"
    config = PipelineConfig(min_coverage=0.0, max_keyframes=4)

    with pytest.raises(ReconstructionError):
        build_map(
            video,
            output_dir,
            poses=zone_poses_path,
            metadata=metadata,
            config=config,
            autotune=False,
        )

    assert not (output_dir / "map.glb").exists()
    assert config.small_zone_capture is False
    assert config.depth_near_m == pytest.approx(0.3)
    assert config.zone_size_m is None
