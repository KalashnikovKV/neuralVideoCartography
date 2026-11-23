from __future__ import annotations

from pathlib import Path

from nvc.export.writer import export_artifact
from nvc.ingest.metadata import (
    load_capture_metadata,
    resolve_depth_index_path,
    tune_config_for_capture,
)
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
    autotune: bool = True,
) -> MapArtifact:
    """Transform a video file into a game-ready map artifact."""
    base_config = config or PipelineConfig()
    capture_metadata = load_capture_metadata(metadata)
    if autotune:
        tuned_config, tuning_notes = tune_config_for_capture(
            base_config,
            metadata=capture_metadata,
            poses_path=poses,
        )
    else:
        tuned_config = base_config
        tuning_notes = []
    for note in tuning_notes:
        print(f"auto-tune: {note}", flush=True)

    pipeline_input = PipelineInput(
        video=Path(video),
        poses=Path(poses) if poses is not None else None,
        metadata=Path(metadata) if metadata is not None else None,
        config=tuned_config,
    )

    depth_index_path = resolve_depth_index_path(metadata, capture_metadata)
    if depth_index_path is not None:
        print(f"device depth: {depth_index_path}", flush=True)

    ingest = ingest_video(pipeline_input)
    reconstructed = reconstruct_geometry(
        ingest,
        pipeline_input.config,
        frames=ingest.frames,
        poses_path=pipeline_input.poses,
        depth_index_path=depth_index_path,
    )
    simplified = simplify_mesh(reconstructed.mesh, pipeline_input.config)
    if pipeline_input.config.zone_center_m is None and reconstructed.zone_center_m is not None:
        # The manifest records the zone fusion estimated, as it records a configured one.
        recorded = pipeline_input.config.model_copy(
            update={"zone_center_m": list(reconstructed.zone_center_m)}
        )
        pipeline_input = pipeline_input.model_copy(update={"config": recorded})

    return export_artifact(
        output_dir=Path(output_dir),
        pipeline_input=pipeline_input,
        simplify_result=simplified,
        coverage=reconstructed.coverage,
        frame_count=ingest.frame_count,
        reconstruction_method=reconstructed.method,
        reconstruction_warnings=reconstructed.warnings,
        capture_offset_m=reconstructed.capture_offset_m,
    )
