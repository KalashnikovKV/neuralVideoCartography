"""CLI flag coverage."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from nvc.cli import default_run_dir, main
from nvc.reconstruct.pipeline import ReconstructionError


def test_default_run_dir_is_dated_under_projects() -> None:
    moment = datetime(2026, 10, 18, 14, 58, 2, tzinfo=timezone.utc)
    path = default_run_dir(moment)

    assert path.parent.name == "nvc-results"
    assert path.parent.parent == Path(__file__).resolve().parents[2]
    assert path.name == "2026-10-18_145802"


def _fail_build(**kwargs):
    raise ReconstructionError("unreadable video")


def test_cli_build_with_metadata(
    tmp_path: Path,
    zone_poses_path: Path,
    metadata_fixture_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    video = tmp_path / "sample.mp4"
    video.write_bytes(b"\x00" * 4096)
    seen: dict = {}

    def capture_build(*args, **kwargs):
        seen["metadata"] = kwargs["metadata"]
        seen["autotune"] = kwargs["autotune"]
        _fail_build()

    monkeypatch.setattr("nvc.cli.build_map", capture_build)
    metadata = metadata_fixture_dir / "map_zone_minimal.json"
    code = main(
        [
            "build",
            str(video),
            "--out",
            str(tmp_path / "out"),
            "--poses",
            str(zone_poses_path),
            "--metadata",
            str(metadata),
            "--min-coverage",
            "0",
        ]
    )

    assert code == 1
    assert seen["metadata"] == metadata
    assert seen["autotune"] is True


def test_cli_build_no_autotune_flag(
    tmp_path: Path,
    zone_poses_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    video = tmp_path / "sample.mp4"
    video.write_bytes(b"\x00" * 4096)
    seen: dict = {}

    def capture_build(*args, **kwargs):
        seen["autotune"] = kwargs["autotune"]
        _fail_build()

    monkeypatch.setattr("nvc.cli.build_map", capture_build)
    code = main(
        [
            "build",
            str(video),
            "--out",
            str(tmp_path / "out"),
            "--poses",
            str(zone_poses_path),
            "--no-autotune",
            "--min-coverage",
            "0",
        ]
    )

    assert code == 1
    assert seen["autotune"] is False


def test_cli_build_no_metric_depth_flag(
    tmp_path: Path,
    zone_poses_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    video = tmp_path / "sample.mp4"
    video.write_bytes(b"\x00" * 4096)
    seen: dict = {}

    def capture_build(*args, **kwargs):
        seen["config"] = kwargs["config"]
        _fail_build()

    monkeypatch.setattr("nvc.cli.build_map", capture_build)
    code = main(
        [
            "build",
            str(video),
            "--out",
            str(tmp_path / "out"),
            "--poses",
            str(zone_poses_path),
            "--no-metric-depth",
            "--min-coverage",
            "0",
        ]
    )

    assert code == 1
    assert seen["config"].use_metric_depth is False
