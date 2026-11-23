"""Tests for unified zone contract and helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from nvc.constants import CAPTURE_MODE_MAP_ZONE
from nvc.ingest.metadata import (
    CaptureMetadata,
    metadata_is_map_zone,
)
from nvc.types.config import PipelineConfig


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
