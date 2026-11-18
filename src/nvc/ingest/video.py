from dataclasses import dataclass, field
from pathlib import Path

from nvc.ingest.frames import FrameBatch, extract_keyframes
from nvc.types.config import PipelineConfig, PipelineInput


@dataclass(frozen=True)
class IngestResult:
    video_path: Path
    frame_count: int
    duration_sec: float
    fps: float
    total_frame_count: int
    has_poses: bool
    has_metadata: bool
    # The keyframes read while validating the video, so reconstruction does not decode it again.
    frames: FrameBatch | None = field(default=None, compare=False, repr=False)


def ingest_video(pipeline_input: PipelineInput) -> IngestResult:
    """Validate input video and optional sidecar files."""
    video_path = pipeline_input.video.expanduser().resolve()
    if not video_path.is_file():
        msg = f"Video file not found: {video_path}"
        raise FileNotFoundError(msg)

    if pipeline_input.poses is not None and not pipeline_input.poses.is_file():
        msg = f"Poses file not found: {pipeline_input.poses}"
        raise FileNotFoundError(msg)

    if pipeline_input.metadata is not None and not pipeline_input.metadata.is_file():
        msg = f"Metadata file not found: {pipeline_input.metadata}"
        raise FileNotFoundError(msg)

    batch = extract_keyframes(video_path, pipeline_input.config)
    if batch is not None:
        return IngestResult(
            video_path=video_path,
            frame_count=len(batch.frames),
            duration_sec=batch.duration_sec,
            fps=batch.fps,
            total_frame_count=batch.total_frame_count,
            has_poses=pipeline_input.poses is not None,
            has_metadata=pipeline_input.metadata is not None,
            frames=batch,
        )

    duration_sec, frame_count, fps, total_frame_count = _estimate_video_stats(
        video_path,
        pipeline_input.config,
    )
    return IngestResult(
        video_path=video_path,
        frame_count=frame_count,
        duration_sec=duration_sec,
        fps=fps,
        total_frame_count=total_frame_count,
        has_poses=pipeline_input.poses is not None,
        has_metadata=pipeline_input.metadata is not None,
    )


def _estimate_video_stats(
    video_path: Path,
    config: PipelineConfig,
) -> tuple[float, int, float, int]:
    """Fallback when OpenCV cannot read the video."""
    size_mb = video_path.stat().st_size / (1024 * 1024)
    duration_sec = max(size_mb * 0.5, 1.0)
    fps = 30.0
    frame_count = max(int(duration_sec / config.keyframe_interval_sec), 1)
    total_frame_count = int(duration_sec * fps)
    return duration_sec, frame_count, fps, total_frame_count
