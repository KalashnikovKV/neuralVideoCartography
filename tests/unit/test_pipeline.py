import json
from pathlib import Path

import pytest

from nvc import build_map
from nvc.cli import main
from nvc.types.report import ReportStatus


@pytest.fixture
def dummy_video(tmp_path: Path) -> Path:
    video = tmp_path / "sample.mp4"
    video.write_bytes(b"\x00" * 4096)
    return video


def test_build_map_writes_artifact(dummy_video: Path, tmp_path: Path) -> None:
    output_dir = tmp_path / "artifact"

    artifact = build_map(dummy_video, output_dir)

    assert artifact.exists()
    assert artifact.map_glb.name == "map.glb"
    assert artifact.report.status in {ReportStatus.SUCCESS, ReportStatus.WARNING, ReportStatus.FAIL}


def test_build_map_with_poses(dummy_video: Path, tmp_path: Path) -> None:
    poses = tmp_path / "poses.json"
    poses.write_text("[]", encoding="utf-8")
    output_dir = tmp_path / "artifact"

    artifact = build_map(dummy_video, output_dir, poses=poses)

    manifest = json.loads(artifact.manifest_json.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "1.0.0"
    assert artifact.report.warnings == []


def test_cli_build(dummy_video: Path, tmp_path: Path) -> None:
    output_dir = tmp_path / "out"
    code = main(["build", str(dummy_video), "--out", str(output_dir)])

    assert code in {0, 2}
    assert (output_dir / "manifest.json").is_file()


def test_cli_validate(tmp_path: Path, dummy_video: Path) -> None:
    output_dir = tmp_path / "artifact"
    build_map(dummy_video, output_dir)

    code = main(["validate", str(output_dir)])
    assert code == 0


def test_missing_video_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        build_map(tmp_path / "missing.mp4", tmp_path / "out")
