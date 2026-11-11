import json
import math
from pathlib import Path

import numpy as np
import pytest

from nvc.service.capture_frame import camera_in_map, upright_turn, write_capture_frame


def _pose(rotation: np.ndarray, position: list[float]) -> np.ndarray:
    pose = np.eye(4)
    pose[:3, :3] = rotation
    pose[:3, 3] = position
    return pose


def test_phone_held_on_its_side_gives_an_upright_camera() -> None:
    # Sensor x points at world up: the right edge of the frame is the top of the photo.
    rotation = np.column_stack([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    pose = _pose(rotation, [2.0, 1.5, -3.0])

    turn = upright_turn(pose)
    camera = camera_in_map(pose, turn, np.array([-2.0, -1.0, 3.0]))

    assert turn == "ccw"
    assert np.allclose(camera[:3, 1], [0.0, 1.0, 0.0])  # photo up is world up
    assert np.allclose(camera[:3, 2], [0.0, 0.0, 1.0])  # still looks along the same line
    assert np.allclose(camera[:3, 3], [0.0, 0.5, 0.0])


def test_frame_json_places_the_camera_in_map_coordinates(tmp_path: Path) -> None:
    cv2 = pytest.importorskip("cv2")
    video = tmp_path / "video.mp4"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter.fourcc(*"mp4v"), 10.0, (640, 480))
    for index in range(20):
        writer.write(np.full((480, 640, 3), index * 10, dtype=np.uint8))
    writer.release()

    poses = tmp_path / "poses.json"
    frames = [
        {"timestamp_sec": t, "transform": _pose(np.eye(3), [0.0, 1.2, 0.5]).tolist()}
        for t in (0.0, 2.0)
    ]
    poses.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "source": "arkit",
                "coordinate_system": {"convention": "camera_to_world"},
                "frames": frames,
            }
        )
    )
    metadata = tmp_path / "metadata.json"
    intrinsics = {"fx": 500.0, "fy": 500.0, "cx": 320.0, "cy": 240.0, "width": 640, "height": 480}
    metadata.write_text(json.dumps({"camera_intrinsics": intrinsics}))
    (tmp_path / "manifest.json").write_text(json.dumps({"capture_to_map_offset_m": [1, -1, 0]}))

    assert write_capture_frame(video, poses, metadata, tmp_path)

    camera = json.loads((tmp_path / "frame.json").read_text())
    assert (tmp_path / "frame.jpg").is_file()
    assert (camera["width"], camera["height"]) == (640, 480)
    assert camera["vertical_fov_deg"] == pytest.approx(math.degrees(2 * math.atan(240 / 500)))
    assert np.allclose(np.asarray(camera["camera_to_map"])[:3, 3], [1.0, 0.2, 0.5])


def test_photo_without_map_offset_has_no_camera(tmp_path: Path) -> None:
    cv2 = pytest.importorskip("cv2")
    video = tmp_path / "video.mp4"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter.fourcc(*"mp4v"), 10.0, (640, 480))
    for _ in range(4):
        writer.write(np.zeros((480, 640, 3), dtype=np.uint8))
    writer.release()

    assert write_capture_frame(video, tmp_path / "none.json", tmp_path / "none.json", tmp_path)

    assert (tmp_path / "frame.jpg").is_file()
    assert not (tmp_path / "frame.json").exists()
