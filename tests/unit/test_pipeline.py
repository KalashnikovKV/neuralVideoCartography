import json
from pathlib import Path

import pytest
import trimesh

from nvc import build_map
from nvc.cli import main
from nvc.reconstruct.pipeline import ReconstructionError
from nvc.reconstruct.poses import PosesRequiredError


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
            {
                "timestamp_sec": 0.0,
                "transform": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
            },
            {
                "timestamp_sec": 1.0,
                "transform": [[1, 0, 0, 0.1], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
            },
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_build_map_rejects_unreadable_video(
    dummy_video: Path, dummy_poses: Path, tmp_path: Path
) -> None:
    output_dir = tmp_path / "artifact"

    with pytest.raises(ReconstructionError):
        build_map(
            dummy_video,
            output_dir,
            poses=dummy_poses,
            config=_permissive_config(),
        )

    assert not (output_dir / "map.glb").exists()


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

    assert code == 1
    assert not (output_dir / "manifest.json").exists()


def test_cli_validate_rejects_placeholder(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    output_dir = tmp_path / "artifact"
    output_dir.mkdir()
    room = trimesh.creation.box(extents=[6.0, 3.0, 6.0])
    glb = room.export(file_type="glb")
    assert isinstance(glb, bytes)
    (output_dir / "map.glb").write_bytes(glb)
    (output_dir / "collision.glb").write_bytes(glb)
    (output_dir / "bounds.json").write_text("{}", encoding="utf-8")
    (output_dir / "report.json").write_text('{"status": "success"}', encoding="utf-8")
    (output_dir / "manifest.json").write_text(
        json.dumps(
            {
                "reconstruction_method": "placeholder",
                "files": {
                    "map": "map.glb",
                    "collision": "collision.glb",
                    "bounds": "bounds.json",
                    "report": "report.json",
                },
            }
        ),
        encoding="utf-8",
    )

    code = main(["validate", str(output_dir)])
    captured = capsys.readouterr()

    assert code == 1
    assert "Q1" in captured.err
    assert "placeholder" in captured.err


def test_missing_video_raises(tmp_path: Path, dummy_poses: Path) -> None:
    with pytest.raises(FileNotFoundError):
        build_map(tmp_path / "missing.mp4", tmp_path / "out", poses=dummy_poses)


def _permissive_config():
    from nvc.types.config import PipelineConfig

    return PipelineConfig(min_coverage=0.0, max_keyframes=4)
