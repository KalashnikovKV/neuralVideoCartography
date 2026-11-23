from dataclasses import dataclass, field
from pathlib import Path

from nvc.ingest.frames import FrameBatch, extract_keyframes
from nvc.types.config import PipelineInput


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

    has_poses = pipeline_input.poses is not None
    has_metadata = pipeline_input.metadata is not None
    batch = extract_keyframes(video_path, pipeline_input.config)
    if batch is None:
        # Nothing to count in a video OpenCV cannot decode: reconstruction rejects it.
        return IngestResult(
            video_path=video_path,
            frame_count=0,
            duration_sec=0.0,
            fps=0.0,
            total_frame_count=0,
            has_poses=has_poses,
            has_metadata=has_metadata,
        )
    return IngestResult(
        video_path=video_path,
        frame_count=len(batch.frames),
        duration_sec=batch.duration_sec,
        fps=batch.fps,
        total_frame_count=batch.total_frame_count,
        has_poses=has_poses,
        has_metadata=has_metadata,
        frames=batch,
    )
