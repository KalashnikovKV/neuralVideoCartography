"""Each pipeline-side acceptance criterion, pass and fail."""

from __future__ import annotations

import json
from pathlib import Path

import trimesh

from nvc.cli import main
from nvc.constants import (
    COLLISION_FACE_MINIMUM,
    COLLISION_GLB_MAX_BYTES,
    COLLISION_TRIANGLE_RATIO,
    MAP_GLB_MAX_BYTES,
    TRIANGLE_REPRODUCIBILITY_RATIO,
    VISUAL_TRIANGLE_BUDGET,
)
from nvc.export.writer import export_artifact
from nvc.quality import SUCCESS_CRITERIA, QualityLimits, compare_runs, evaluate_package
from nvc.simplify.mesh import SimplifyResult
from nvc.types.config import PipelineConfig, PipelineInput
from nvc.types.report import ReportStatus


def test_acceptance_thresholds_match_the_spec() -> None:
    config = PipelineConfig()
    assert VISUAL_TRIANGLE_BUDGET == 50_000
    assert config.max_triangles == VISUAL_TRIANGLE_BUDGET
    assert COLLISION_TRIANGLE_RATIO == 0.25
    assert config.collision_triangle_ratio == COLLISION_TRIANGLE_RATIO
    assert COLLISION_FACE_MINIMUM == 100
    assert MAP_GLB_MAX_BYTES == 25 * 1024 * 1024
    assert COLLISION_GLB_MAX_BYTES == 8 * 1024 * 1024
    assert TRIANGLE_REPRODUCIBILITY_RATIO == 0.15


def test_compliant_package_passes_every_success_criterion(tmp_path: Path) -> None:
    artifact_dir = _export(
        tmp_path,
        visual=_icosphere(3),
        collision=_icosphere(2),
        method="metric_depth_fusion",
        coverage=1.0,
    )

    report = evaluate_package(artifact_dir)

    assert report.ok
    assert tuple(item.code for item in report.results) == SUCCESS_CRITERIA
    assert all(item.applicable and item.passed for item in report.results)


def test_cli_validate_accepts_a_package_that_meets_every_criterion(tmp_path: Path) -> None:
    artifact_dir = _export(
        tmp_path,
        visual=_icosphere(3),
        collision=_icosphere(2),
        method="metric_depth_fusion",
        coverage=1.0,
    )

    assert main(["validate", str(artifact_dir)]) == 0


def test_q1_rejects_placeholder(tmp_path: Path) -> None:
    artifact_dir = _export(
        tmp_path,
        visual=_icosphere(3),
        collision=_icosphere(2),
        method="placeholder",
        coverage=1.0,
    )

    report = evaluate_package(artifact_dir)

    assert _failed(report) == {"Q1"}
    assert "placeholder" in _detail(report, "Q1")


def test_q1_rejects_warning_status(tmp_path: Path) -> None:
    artifact_dir = _export(
        tmp_path,
        visual=_icosphere(3),
        collision=_icosphere(2),
        method="metric_depth_fusion",
        coverage=1.0,
        warnings=["capture note"],
    )

    report = evaluate_package(artifact_dir)

    assert _failed(report) == {"Q1"}
    assert "warning" in _detail(report, "Q1")


def test_q1_accepts_honest_fail_without_geometry_budgets(tmp_path: Path) -> None:
    artifact_dir = _export(
        tmp_path,
        visual=trimesh.creation.box(extents=[0.2, 0.2, 0.2]),
        collision=trimesh.creation.box(extents=[0.2, 0.2, 0.2]),
        method="metric_depth_fusion",
        coverage=0.0,
        min_coverage=0.5,
    )
    written = json.loads((artifact_dir / "report.json").read_text(encoding="utf-8"))
    assert written["status"] == ReportStatus.FAIL.value

    report = evaluate_package(artifact_dir)

    assert report.ok
    assert _detail(report, "Q1").startswith("status=fail")
    assert not any(item.applicable for item in report.results if item.code != "Q1")


def test_zone_rejects_a_room_sized_mesh(tmp_path: Path) -> None:
    artifact_dir = _export(
        tmp_path,
        visual=trimesh.creation.box(extents=[6.0, 3.0, 5.8]),
        collision=_icosphere(2),
        method="metric_depth_fusion",
        coverage=1.0,
    )

    report = evaluate_package(artifact_dir)

    assert "ZONE" in _failed(report)


def test_q2_rejects_visual_mesh_over_50000_triangles(tmp_path: Path) -> None:
    visual = _icosphere(6)
    assert len(visual.faces) > VISUAL_TRIANGLE_BUDGET
    artifact_dir = _export(
        tmp_path,
        visual=visual,
        collision=_icosphere(2),
        method="metric_depth_fusion",
        coverage=1.0,
    )

    report = evaluate_package(artifact_dir)

    assert "Q2" in _failed(report)
    assert _detail(report, "Q2").startswith("visual triangles")


def test_q3_rejects_collision_over_a_quarter_of_visual(tmp_path: Path) -> None:
    mesh = _icosphere(3)
    artifact_dir = _export(
        tmp_path,
        visual=mesh,
        collision=mesh,
        method="metric_depth_fusion",
        coverage=1.0,
    )

    report = evaluate_package(artifact_dir)

    assert "Q3" in _failed(report)
    assert "100.0%" in _detail(report, "Q3")


def test_q3_rejects_collision_under_100_faces(tmp_path: Path) -> None:
    collision = trimesh.creation.box(extents=[0.4, 0.05, 0.4])
    assert len(collision.faces) < COLLISION_FACE_MINIMUM
    artifact_dir = _export(
        tmp_path,
        visual=_icosphere(3),
        collision=collision,
        method="metric_depth_fusion",
        coverage=1.0,
    )

    report = evaluate_package(artifact_dir)

    assert "Q3" in _failed(report)


def test_q4_rejects_files_over_the_size_budget(tmp_path: Path) -> None:
    artifact_dir = _export(
        tmp_path,
        visual=_icosphere(3),
        collision=_icosphere(2),
        method="metric_depth_fusion",
        coverage=1.0,
    )

    report = evaluate_package(artifact_dir, QualityLimits(max_map_bytes=1, max_collision_bytes=1))

    assert _failed(report) == {"Q4"}


def test_q5_rejects_a_glb_that_does_not_load(tmp_path: Path) -> None:
    artifact_dir = _export(
        tmp_path,
        visual=_icosphere(3),
        collision=_icosphere(2),
        method="metric_depth_fusion",
        coverage=1.0,
    )
    (artifact_dir / "map.glb").write_bytes(b"not a glb")

    report = evaluate_package(artifact_dir)

    assert "Q5" in _failed(report)
    assert "map.glb" in _detail(report, "Q5")


def test_meters_rejects_uncentered_geometry(tmp_path: Path) -> None:
    visual = _icosphere(3)
    visual.apply_translation([1.5, 0.0, 0.0])
    collision = _icosphere(2)
    artifact_dir = _export(
        tmp_path,
        visual=visual,
        collision=collision,
        method="metric_depth_fusion",
        coverage=1.0,
    )
    manifest = json.loads((artifact_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["centered"] is False
    assert manifest["geometry_scale"] == 1.0
    assert manifest["units"] == "meters"
    assert manifest["up_axis"] == "Y"

    report = evaluate_package(artifact_dir)

    assert "METERS" in _failed(report)


def test_meters_rejects_a_recorded_scale_other_than_one(tmp_path: Path) -> None:
    artifact_dir = _export(
        tmp_path,
        visual=_icosphere(3),
        collision=_icosphere(2),
        method="metric_depth_fusion",
        coverage=1.0,
    )
    manifest_path = artifact_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["geometry_scale"] = 0.6
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    report = evaluate_package(artifact_dir)

    assert "METERS" in _failed(report)
    assert "geometry_scale" in _detail(report, "METERS")


def test_q7_accepts_same_method_within_15_percent() -> None:
    exact = compare_runs("metric_depth_fusion", 1000, "metric_depth_fusion", 1150)
    inside = compare_runs("metric_depth_fusion", 1000, "metric_depth_fusion", 1100)

    assert exact.passed
    assert inside.passed
    assert exact.code == "Q7"


def test_q7_rejects_a_method_change_or_a_larger_triangle_gap() -> None:
    method_change = compare_runs("metric_depth_fusion", 1000, "depth_fusion", 1000)
    too_far = compare_runs("metric_depth_fusion", 1000, "metric_depth_fusion", 1160)

    assert not method_change.passed
    assert "methods differ" in method_change.detail
    assert not too_far.passed


def _icosphere(subdivisions: int) -> trimesh.Trimesh:
    return trimesh.creation.icosphere(subdivisions=subdivisions, radius=0.4)


def _export(
    tmp_path: Path,
    *,
    visual: trimesh.Trimesh,
    collision: trimesh.Trimesh,
    method: str,
    coverage: float,
    warnings: list[str] | None = None,
    min_coverage: float = 0.0,
) -> Path:
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00" * 64)
    output_dir = tmp_path / "artifact"
    export_artifact(
        output_dir=output_dir,
        pipeline_input=PipelineInput(
            video=video,
            poses=tmp_path / "poses.json",
            config=PipelineConfig(min_coverage=min_coverage),
        ),
        simplify_result=SimplifyResult(visual_mesh=visual, collision_mesh=collision),
        coverage=coverage,
        frame_count=12,
        reconstruction_method=method,
        reconstruction_warnings=warnings or [],
    )
    return output_dir


def _failed(report) -> set[str]:
    return {item.code for item in report.failures()}


def _detail(report, code: str) -> str:
    return next(item.detail for item in report.results if item.code == code)
