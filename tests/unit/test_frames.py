import numpy as np
import pytest

from nvc.ingest.frames import extract_keyframes
from nvc.types.config import PipelineConfig


def write_video(path, *, frame_count: int, fps: float = 10.0):
    try:
        import cv2
    except ImportError:
        pytest.skip("opencv not installed")

    writer = cv2.VideoWriter(
        str(path),
        cv2.VideoWriter.fourcc(*"mp4v"),
        fps,
        (640, 480),
    )
    for index in range(frame_count):
        frame = np.full((480, 640, 3), index % 256, dtype=np.uint8)
        writer.write(frame)
    writer.release()
    return path


@pytest.fixture
def sample_video(tmp_path):
    return write_video(tmp_path / "sample.mp4", frame_count=10)


@pytest.fixture
def long_video(tmp_path):
    return write_video(tmp_path / "long.mp4", frame_count=200)


def test_extract_keyframes(sample_video) -> None:
    batch = extract_keyframes(sample_video, PipelineConfig(max_keyframes=5))
    assert batch is not None
    assert len(batch.frames) <= 5
    assert batch.frames[0].bgr.shape[1] <= 960


def test_keyframes_span_whole_video(long_video) -> None:
    config = PipelineConfig(max_keyframes=8, keyframe_interval_sec=0.5)
    batch = extract_keyframes(long_video, config)

    assert batch is not None
    assert len(batch.frames) <= 8

    # An orbit is only reconstructable if keyframes reach the end of the clip.
    last_timestamp = batch.frames[-1].timestamp_sec
    assert last_timestamp >= batch.duration_sec * 0.8


def test_keyframe_interval_is_never_below_requested(long_video) -> None:
    config = PipelineConfig(max_keyframes=128, keyframe_interval_sec=0.5)
    batch = extract_keyframes(long_video, config)

    assert batch is not None
    gaps = [
        batch.frames[index].timestamp_sec - batch.frames[index - 1].timestamp_sec
        for index in range(1, len(batch.frames))
    ]
    assert all(gap >= 0.5 - 1e-6 for gap in gaps)
