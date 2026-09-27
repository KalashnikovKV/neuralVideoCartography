"""CLI flag coverage."""

from __future__ import annotations

import json
from pathlib import Path

from nvc.cli import main


def test_cli_build_with_metadata(
    tmp_path: Path,
    zone_poses_path: Path,
    metadata_fixture_dir: Path,
) -> None:
    video = tmp_path / "sample.mp4"
    video.write_bytes(b"\x00" * 4096)
    output_dir = tmp_path / "out"
    metadata = metadata_fixture_dir / "map_zone_minimal.json"

    code = main(
        [
            "build",
            str(video),
            "--out",
            str(output_dir),
            "--poses",
            str(zone_poses_path),
            "--metadata",
            str(metadata),
            "--min-coverage",
            "0",
        ]
    )

    assert code in {0, 2}
    assert (output_dir / "manifest.json").is_file()
    manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["config"]["small_zone_capture"] is True


def test_cli_build_no_autotune_flag(tmp_path: Path, zone_poses_path: Path) -> None:
    video = tmp_path / "sample.mp4"
    video.write_bytes(b"\x00" * 4096)
    output_dir = tmp_path / "out"

    code = main(
        [
            "build",
            str(video),
            "--out",
            str(output_dir),
            "--poses",
            str(zone_poses_path),
            "--no-autotune",
            "--min-coverage",
            "0",
        ]
    )

    assert code in {0, 2}
    manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["config"]["small_zone_capture"] is False


def test_cli_build_no_metric_depth_flag(tmp_path: Path, zone_poses_path: Path) -> None:
    video = tmp_path / "sample.mp4"
    video.write_bytes(b"\x00" * 4096)
    output_dir = tmp_path / "out"

    code = main(
        [
            "build",
            str(video),
            "--out",
            str(output_dir),
            "--poses",
            str(zone_poses_path),
            "--no-metric-depth",
            "--min-coverage",
            "0",
        ]
    )

    assert code in {0, 2}
    manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["config"]["use_metric_depth"] is False
