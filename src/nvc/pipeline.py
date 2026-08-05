from __future__ import annotations

from pathlib import Path

from nvc.export.writer import export_artifact
from nvc.ingest.video import ingest_video
from nvc.reconstruct.pipeline import reconstruct_geometry
from nvc.simplify.mesh import simplify_mesh
from nvc.types.artifact import MapArtifact
from nvc.types.config import PipelineConfig, PipelineInput


def build_map(
    video: Path | str,
    output_dir: Path | str,
    *,
    poses: Path | str | None = None,
    metadata: Path | str | None = None,
    config: PipelineConfig | None = None,
) -> MapArtifact:
    """Transform a video file into a game-ready map artifact."""
    pipeline_input = PipelineInput(
        video=Path(video),
        poses=Path(poses) if poses is not None else None,
        metadata=Path(metadata) if metadata is not None else None,
        config=config or PipelineConfig(),
    )

    ingest = ingest_video(pipeline_input)
    reconstructed = reconstruct_geometry(ingest, pipeline_input.config)
    simplified = simplify_mesh(reconstructed.mesh, pipeline_input.config)

    return export_artifact(
        output_dir=Path(output_dir),
        pipeline_input=pipeline_input,
        simplify_result=simplified,
        coverage=reconstructed.coverage,
        frame_count=ingest.frame_count,
    )
