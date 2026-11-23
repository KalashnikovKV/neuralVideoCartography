"""Why a capture is refused: every pipeline rejection carries its reason code."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from nvc.errors import CAPTURE_CODES, CaptureError
from nvc.ingest.depth_bundle import DepthBundleError
from nvc.ingest.frames import FrameBatch, VideoFrame
from nvc.ingest.metadata import MetadataError, load_capture_metadata
from nvc.reconstruct.pipeline import ReconstructionError
from nvc.reconstruct.poses import PosesRequiredError, PoseValidationError, load_pose_bundle
from nvc.reconstruct.zone_crop import ZoneCropError
from nvc.types.config import PipelineConfig


def test_each_rejection_names_a_known_reason() -> None:
    codes = {
        PosesRequiredError: "no_poses",
        PoseValidationError: "bad_poses",
        MetadataError: "bad_metadata",
        DepthBundleError: "bad_depth",
        ZoneCropError: "no_zone",
        ReconstructionError: "no_surface",
    }
    for error, code in codes.items():
        assert issubclass(error, CaptureError) and error.code == code
    assert set(codes.values()) == CAPTURE_CODES
    # The old bases stay, so code that catches ValueError or RuntimeError still does.
    assert issubclass(PoseValidationError, ValueError)
    assert issubclass(ZoneCropError, RuntimeError)


@pytest.mark.parametrize(
    "text",
    [
        "{not json",
        json.dumps(
            {
                "schema_version": "1.0.0",
                "coordinate_system": {"convention": "camera_to_world"},
                "frames": [{"timestamp_sec": 0.0}, {"timestamp_sec": 1.0}],
            }
        ),
        json.dumps(
            {
                "schema_version": "1.0.0",
                "coordinate_system": "camera_to_world",
                "frames": [],
            }
        ),
    ],
    ids=["not-json", "frame-without-transform", "coordinate-system-not-an-object"],
)
def test_a_malformed_poses_file_is_a_pose_error(tmp_path: Path, text: str) -> None:
    path = tmp_path / "poses.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(PoseValidationError):
        load_pose_bundle(path)


@pytest.mark.parametrize(
    "text",
    ["{not json", json.dumps({"duration_sec": -3})],
    ids=["not-json", "breaks-the-contract"],
)
def test_a_malformed_metadata_file_is_a_metadata_error(tmp_path: Path, text: str) -> None:
    path = tmp_path / "metadata.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(MetadataError, match="metadata.json"):
        load_capture_metadata(path)


def test_an_unreadable_depth_frame_is_a_depth_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from nvc.reconstruct import pipeline

    def broken_depth(*_: object, **__: object) -> None:
        raise DepthBundleError("000001.depth: expected 49152 depth samples, got 12")

    monkeypatch.setattr(pipeline, "_geometry_deps_available", lambda: True)
    monkeypatch.setattr(pipeline, "_reconstruct_from_frames", broken_depth)
    frame = VideoFrame(index=0, timestamp_sec=0.0, bgr=np.zeros((4, 4, 3), dtype=np.uint8))
    frames = FrameBatch(
        frames=[frame], width=4, height=4, fps=30.0, duration_sec=1.0, total_frame_count=30
    )

    with pytest.raises(DepthBundleError):
        pipeline.reconstruct_geometry(
            SimpleNamespace(),  # type: ignore[arg-type]
            PipelineConfig(),
            frames=frames,
            poses_path=Path("poses.json"),
        )


def test_the_cli_reports_any_rejected_capture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from nvc import cli

    def rejected(**_: object) -> None:
        raise DepthBundleError("depth frames do not match the video")

    monkeypatch.setattr(cli, "build_map", rejected)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\0")
    poses = tmp_path / "poses.json"
    poses.write_text("{}", encoding="utf-8")
    command = ["build", str(video), "--poses", str(poses), "--out", str(tmp_path / "out")]
    assert cli.main(command) == 1
    assert "depth frames do not match the video" in capsys.readouterr().err
