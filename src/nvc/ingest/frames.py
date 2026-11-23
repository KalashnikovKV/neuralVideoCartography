from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from nvc.types.config import PipelineConfig


@dataclass(frozen=True)
class VideoFrame:
    index: int
    timestamp_sec: float
    bgr: np.ndarray


@dataclass(frozen=True)
class FrameBatch:
    frames: list[VideoFrame]
    width: int
    height: int
    fps: float
    duration_sec: float
    total_frame_count: int


def extract_keyframes(video_path, config: PipelineConfig) -> FrameBatch | None:
    """Sample keyframes from a video file using OpenCV."""
    try:
        import cv2
    except ImportError:
        return None

    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        return None

    fps = float(capture.get(cv2.CAP_PROP_FPS) or 30.0)
    total_frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)

    if width <= 0 or height <= 0:
        capture.release()
        return None

    duration_sec = total_frame_count / fps if total_frame_count > 0 else 0.0
    max_frames = config.max_keyframes
    interval_frames = max(int(fps * config.keyframe_interval_sec), 1)

    # Sampling a fixed interval until max_keyframes is hit would only cover the
    # first seconds of the clip, so an orbit would be seen from one side only.
    if total_frame_count > 0:
        interval_frames = max(interval_frames, math.ceil(total_frame_count / max_frames))

    frames: list[VideoFrame] = []
    frame_index = 0

    # read() is grab() + retrieve(): only the keyframes are converted to images.
    while capture.isOpened() and len(frames) < max_frames:
        if not capture.grab():
            break

        if frame_index % interval_frames == 0:
            success, bgr = capture.retrieve()
            if not success:
                break
            frames.append(VideoFrame(index=frame_index, timestamp_sec=frame_index / fps, bgr=bgr))
        frame_index += 1

    capture.release()

    if not frames:
        return None

    frames = _maybe_downscale_frames(frames, max_width=config.processing_width)
    processed_height, processed_width = frames[0].bgr.shape[:2]

    if duration_sec <= 0.0:
        duration_sec = frames[-1].timestamp_sec

    return FrameBatch(
        frames=frames,
        width=processed_width,
        height=processed_height,
        fps=fps,
        duration_sec=duration_sec,
        total_frame_count=max(total_frame_count, frame_index),
    )


def _maybe_downscale_frames(frames: list[VideoFrame], max_width: int) -> list[VideoFrame]:
    import cv2

    if not frames or frames[0].bgr.shape[1] <= max_width:
        return frames

    scaled: list[VideoFrame] = []
    for frame in frames:
        height, width = frame.bgr.shape[:2]
        scale = max_width / width
        new_size = (max_width, int(height * scale))
        bgr = cv2.resize(frame.bgr, new_size, interpolation=cv2.INTER_AREA)
        scaled.append(
            VideoFrame(
                index=frame.index,
                timestamp_sec=frame.timestamp_sec,
                bgr=bgr,
            )
        )
    return scaled
