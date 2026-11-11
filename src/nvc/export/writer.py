import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import trimesh

from nvc._version import __version__
from nvc.constants import CENTERED_CENTROID_TOLERANCE_M
from nvc.simplify.mesh import SimplifyResult
from nvc.types.artifact import MapArtifact
from nvc.types.config import PipelineInput
from nvc.types.report import BuildReport, ReportStatus


def export_artifact(
    *,
    output_dir: Path,
    pipeline_input: PipelineInput,
    simplify_result: SimplifyResult,
    coverage: float,
    frame_count: int,
    reconstruction_method: str = "unknown",
    reconstruction_warnings: Optional[list[str]] = None,
    capture_offset_m: Optional[tuple[float, float, float]] = None,
) -> MapArtifact:
    """Write map artifact files to disk."""
    output_dir = output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    map_glb = output_dir / "map.glb"
    collision_glb = output_dir / "collision.glb"
    manifest_json = output_dir / "manifest.json"
    bounds_json = output_dir / "bounds.json"
    report_json = output_dir / "report.json"

    simplify_result.visual_mesh.export(map_glb)
    simplify_result.collision_mesh.export(collision_glb)

    bounds = _bounds_from_mesh(simplify_result.visual_mesh)
    bounds_json.write_text(json.dumps(bounds, indent=2), encoding="utf-8")
    centered = _is_centered(simplify_result.visual_mesh)

    report = _build_report(
        coverage=coverage,
        frame_count=frame_count,
        min_coverage=pipeline_input.config.min_coverage,
        has_poses=pipeline_input.poses is not None,
        reconstruction_warnings=reconstruction_warnings or [],
    )
    report_json.write_text(report.model_dump_json(indent=2), encoding="utf-8")

    manifest = _build_manifest(
        pipeline_input=pipeline_input,
        files=[map_glb, collision_glb, bounds_json, report_json],
        bounds=bounds,
        reconstruction_method=reconstruction_method,
        centered=centered,
        capture_offset_m=capture_offset_m,
    )
    manifest_json.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return MapArtifact(
        output_dir=output_dir,
        map_glb=map_glb,
        collision_glb=collision_glb,
        manifest_json=manifest_json,
        bounds_json=bounds_json,
        report_json=report_json,
        report=report,
    )


def _is_centered(mesh: trimesh.Trimesh, tolerance_m: float = CENTERED_CENTROID_TOLERANCE_M) -> bool:
    centroid = mesh.centroid
    offset = float(centroid[0] ** 2 + centroid[1] ** 2 + centroid[2] ** 2) ** 0.5
    return offset <= tolerance_m


def _bounds_from_mesh(mesh: trimesh.Trimesh) -> dict:
    min_bounds, max_bounds = mesh.bounds
    return {
        "min": [float(v) for v in min_bounds],
        "max": [float(v) for v in max_bounds],
        "units": "meters",
        "up_axis": "Y",
    }


def _build_report(
    *,
    coverage: float,
    frame_count: int,
    min_coverage: float,
    has_poses: bool,
    reconstruction_warnings: list[str],
) -> BuildReport:
    warnings = list(reconstruction_warnings)
    errors: list[str] = []

    if not has_poses:
        errors.append("Camera poses are required for map reconstruction.")

    if coverage < min_coverage:
        errors.append(f"Coverage {coverage:.2f} is below minimum threshold {min_coverage:.2f}.")

    if errors:
        status = ReportStatus.FAIL
    elif warnings:
        status = ReportStatus.WARNING
    else:
        status = ReportStatus.SUCCESS

    return BuildReport(
        status=status,
        coverage=coverage,
        frame_count=frame_count,
        warnings=warnings,
        errors=errors,
        similarity_hint=None,
    )


def _build_manifest(
    *,
    pipeline_input: PipelineInput,
    files: list[Path],
    bounds: dict,
    reconstruction_method: str,
    centered: bool,
    capture_offset_m: Optional[tuple[float, float, float]] = None,
) -> dict:
    checksums = {path.name: _sha256(path) for path in files if path.exists()}
    manifest = {
        "schema_version": "1.0.0",
        "pipeline_version": __version__,
        "reconstruction_method": reconstruction_method,
        "created_at": datetime.now(tz=timezone.utc).isoformat(),
        "source_video": str(pipeline_input.video),
        "units": "meters",
        "up_axis": "Y",
        "centered": centered,
        "geometry_scale": 1.0,
        "bounds": bounds,
        "files": {
            "map": "map.glb",
            "collision": "collision.glb",
            "bounds": "bounds.json",
            "report": "report.json",
        },
        "checksums": checksums,
        "config": pipeline_input.config.model_dump(),
    }
    if capture_offset_m is not None:
        # Capture (ARKit world) coordinates + this offset = map coordinates.
        manifest["capture_to_map_offset_m"] = [float(value) for value in capture_offset_m]
    return manifest


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()
