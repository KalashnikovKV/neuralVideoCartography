from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from nvc.export.writer import export_artifact
from nvc.ingest.metadata import (
    load_capture_metadata,
    resolve_depth_index_path,
    tune_config_for_capture,
)
from nvc.ingest.video import ingest_video
from nvc.reconstruct.frame_colours import colour_from_frames
from nvc.reconstruct.meshing import whiten_zone_square
from nvc.reconstruct.pipeline import reconstruct_geometry
from nvc.simplify.mesh import SimplifyResult, simplify_mesh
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
    simplified = simplify_mesh(
        reconstructed.mesh, pipeline_input.config, walls=reconstructed.collision_walls
    )
    if pipeline_input.config.zone_center_m is None and reconstructed.zone_center_m is not None:
        # The manifest records the zone fusion estimated, as it records a configured one.
        recorded = pipeline_input.config.model_copy(
            update={"zone_center_m": list(reconstructed.zone_center_m)}
        )
        pipeline_input = pipeline_input.model_copy(update={"config": recorded})

    warnings = list(reconstructed.warnings)
    simplified, colour_warning = _colour_from_frames(
        pipeline_input, simplified, reconstructed.capture_offset_m
    )
    if colour_warning is not None:
        warnings.append(colour_warning)
    if pipeline_input.config.safety_square:
        # The frames painted the corners of the square too; it is white by its definition.
        simplified = replace(simplified, visual_mesh=whiten_zone_square(simplified.visual_mesh))

    return export_artifact(
        output_dir=Path(output_dir),
        pipeline_input=pipeline_input,
        simplify_result=simplified,
        coverage=reconstructed.coverage,
        frame_count=ingest.frame_count,
        reconstruction_method=reconstructed.method,
        reconstruction_warnings=warnings,
        capture_offset_m=reconstructed.capture_offset_m,
    )


def _colour_from_frames(
    pipeline_input: PipelineInput,
    simplified: SimplifyResult,
    capture_offset_m: tuple[float, float, float],
) -> tuple[SimplifyResult, str | None]:
    """The visual mesh coloured again from the full-size frames. When that fails, the map
    keeps the colours of the depth fusion and the report says why."""
    config = pipeline_input.config
    if not config.colour_from_frames:
        return simplified, None
    try:
        coloured = colour_from_frames(
            simplified.visual_mesh,
            video=pipeline_input.video,
            poses=pipeline_input.poses,
            metadata=pipeline_input.metadata,
            capture_offset_m=capture_offset_m,
            max_pose_gap_sec=config.max_pose_timestamp_gap_sec,
        )
    except Exception as exc:  # noqa: BLE001 - the colours of the fusion still paint the map
        print(f"colours from frames skipped: {exc}", flush=True)
        return simplified, (
            f"The colours could not be taken from the video frames ({exc}); "
            "the map keeps the colours of the depth fusion."
        )
    if coloured is None:
        return simplified, None
    print(
        f"  colours from {coloured.frame_count} frames: "
        f"{coloured.coloured_share:.0%} of the vertices",
        flush=True,
    )
    return replace(simplified, visual_mesh=coloured.mesh), None
