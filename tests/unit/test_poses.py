import json

import numpy as np
import pytest

from nvc.ingest.frames import VideoFrame
from nvc.reconstruct.poses import (
    PoseValidationError,
    load_pose_bundle,
    resolve_poses_for_frames,
)


def _make_poses_file(path, timestamps: list[float]) -> None:
    frames = []
    for index, timestamp in enumerate(timestamps):
        translation = [float(index) * 0.1, 0.0, 0.0]
        transform = np.eye(4).tolist()
        transform[0][3] = translation[0]
        frames.append({"timestamp_sec": timestamp, "transform": transform})

    payload = {
        "schema_version": "1.0.0",
        "coordinate_system": {
            "up_axis": "Y",
            "units": "meters",
            "convention": "camera_to_world",
        },
        "source": "arkit",
        "frames": frames,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_load_pose_bundle(tmp_path) -> None:
    path = tmp_path / "poses.json"
    _make_poses_file(path, [0.0, 0.5, 1.0])

    bundle = load_pose_bundle(path)
    assert bundle.schema_version == "1.0.0"
    assert len(bundle.frames) == 3


def test_resolve_poses_interpolates(tmp_path) -> None:
    path = tmp_path / "poses.json"
    _make_poses_file(path, [0.0, 1.0])

    video_frames = [
        VideoFrame(index=0, timestamp_sec=0.0, bgr=np.zeros((8, 8, 3), dtype=np.uint8)),
        VideoFrame(index=1, timestamp_sec=0.5, bgr=np.zeros((8, 8, 3), dtype=np.uint8)),
    ]

    bundle = load_pose_bundle(path)
    poses = resolve_poses_for_frames(bundle, video_frames, max_timestamp_gap_sec=0.25)

    assert len(poses) == 2
    assert np.isclose(poses[1][0, 3], 0.05, atol=1e-6)


def test_resolve_poses_rejects_large_gap(tmp_path) -> None:
    path = tmp_path / "poses.json"
    _make_poses_file(path, [0.0, 1.0])

    video_frames = [
        VideoFrame(index=0, timestamp_sec=5.0, bgr=np.zeros((8, 8, 3), dtype=np.uint8)),
    ]

    bundle = load_pose_bundle(path)
    with pytest.raises(PoseValidationError):
        resolve_poses_for_frames(bundle, video_frames, max_timestamp_gap_sec=0.25)
