import json
from pathlib import Path

import pytest

from nvc import build_map
from nvc.cli import main
from nvc.reconstruct.poses import PosesRequiredError
from nvc.types.report import ReportStatus


@pytest.fixture
def dummy_video(tmp_path: Path) -> Path:
    video = tmp_path / "sample.mp4"
    video.write_bytes(b"\x00" * 4096)
    return video


@pytest.fixture
def dummy_poses(tmp_path: Path) -> Path:
    path = tmp_path / "poses.json"
    payload = {
        "schema_version": "1.0.0",
        "coordinate_system": {
            "up_axis": "Y",
            "units": "meters",
            "convention": "camera_to_world",
        },
        "source": "unknown",
        "frames": [
            {"timestamp_sec": 0.0, "transform": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]},
            {"timestamp_sec": 1.0, "transform": [[1, 0, 0, 0.1], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]},
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_build_map_writes_artifact(dummy_video: Path, dummy_poses: Path, tmp_path: Path) -> None:
    output_dir = tmp_path / "artifact"

    artifact = build_map(
        dummy_video,
        output_dir,
        poses=dummy_poses,
        config=_permissive_config(),
    )

    assert artifact.exists()
    assert artifact.map_glb.name == "map.glb"
    assert artifact.report.status in {ReportStatus.SUCCESS, ReportStatus.WARNING, ReportStatus.FAIL}


def test_build_map_requires_poses(dummy_video: Path, tmp_path: Path) -> None:
    with pytest.raises(PosesRequiredError):
        build_map(dummy_video, tmp_path / "artifact", config=_permissive_config())


def test_cli_build(dummy_video: Path, dummy_poses: Path, tmp_path: Path) -> None:
    output_dir = tmp_path / "out"
    code = main(
        [
            "build",
            str(dummy_video),
            "--out",
            str(output_dir),
            "--poses",
            str(dummy_poses),
            "--min-coverage",
            "0",
        ]
    )

    assert code in {0, 2}
    assert (output_dir / "manifest.json").is_file()


def test_cli_validate(tmp_path: Path, dummy_video: Path, dummy_poses: Path) -> None:
    output_dir = tmp_path / "artifact"
    build_map(dummy_video, output_dir, poses=dummy_poses, config=_permissive_config())

    code = main(["validate", str(output_dir)])
    assert code == 0


def test_missing_video_raises(tmp_path: Path, dummy_poses: Path) -> None:
    with pytest.raises(FileNotFoundError):
        build_map(tmp_path / "missing.mp4", tmp_path / "out", poses=dummy_poses)


def _permissive_config():
    from nvc.types.config import PipelineConfig

    return PipelineConfig(min_coverage=0.0, max_keyframes=4)
