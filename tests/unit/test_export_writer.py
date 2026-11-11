"""Export writer artifact structure."""

from __future__ import annotations

import json
from pathlib import Path

import trimesh

from nvc.export.writer import export_artifact
from nvc.simplify.mesh import SimplifyResult
from nvc.types.config import PipelineConfig, PipelineInput
from nvc.types.report import ReportStatus


def test_export_artifact_writes_expected_files(tmp_path: Path) -> None:
    mesh = trimesh.creation.box(extents=[1.0, 0.5, 1.0])
    simplify = SimplifyResult(visual_mesh=mesh, collision_mesh=mesh)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00" * 128)

    pipeline_input = PipelineInput(
        video=video,
        poses=tmp_path / "poses.json",
        config=PipelineConfig(min_coverage=0.0),
    )
    output_dir = tmp_path / "artifact"

    artifact = export_artifact(
        output_dir=output_dir,
        pipeline_input=pipeline_input,
        simplify_result=simplify,
        coverage=0.75,
        frame_count=120,
        reconstruction_method="metric_depth_fusion",
        reconstruction_warnings=["test warning"],
        capture_offset_m=(2.3, 0.1, -3.3),
    )

    assert artifact.exists()
    manifest = json.loads(artifact.manifest_json.read_text(encoding="utf-8"))
    report = json.loads(artifact.report_json.read_text(encoding="utf-8"))
    bounds = json.loads(artifact.bounds_json.read_text(encoding="utf-8"))

    assert manifest["schema_version"] == "1.0.0"
    assert manifest["reconstruction_method"] == "metric_depth_fusion"
    assert manifest["units"] == "meters"
    assert manifest["up_axis"] == "Y"
    assert manifest["centered"] is True
    assert manifest["geometry_scale"] == 1.0
    assert manifest["capture_to_map_offset_m"] == [2.3, 0.1, -3.3]
    assert set(manifest["files"]) == {"map", "collision", "bounds", "report"}
    assert "checksums" in manifest
    assert bounds["up_axis"] == "Y"
    assert report["coverage"] == 0.75
    assert report["status"] == ReportStatus.WARNING.value
