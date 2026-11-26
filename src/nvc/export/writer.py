import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from trimesh.exchange.gltf import export_glb

from nvc._version import __version__
from nvc.checksum import sha256_file
from nvc.quality import is_centered
from nvc.reconstruct.visuals import set_vertex_colors, vertex_colors
from nvc.simplify.mesh import SimplifyResult
from nvc.types.artifact import MapArtifact
from nvc.types.config import PipelineInput
from nvc.types.report import BuildReport, ReportStatus

# The map is a matte surface coloured by its vertices. A glTF mesh without a material gets the
# default one, fully metallic, and a metal with nothing around it to reflect renders dark: the
# browser and the game engines would show an orange sofa brown and a white toy grey.
MAP_MATERIAL: dict[str, Any] = {
    "name": "nvc_map",
    "pbrMetallicRoughness": {
        "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
        "metallicFactor": 0.0,
        "roughnessFactor": 0.9,
    },
}


def linear_vertex_colors(srgb: np.ndarray) -> np.ndarray:
    """RGBA bytes from the video (sRGB) as glTF stores vertex colours: linear, alpha as is."""
    channels = srgb[:, :3].astype(np.float64) / 255.0
    linear = np.where(channels <= 0.04045, channels / 12.92, ((channels + 0.055) / 1.055) ** 2.4)
    out = np.array(srgb, dtype=np.uint8, copy=True)
    out[:, :3] = np.round(linear * 255.0).astype(np.uint8)
    return out


def write_map_glb(mesh: trimesh.Trimesh, path: Path) -> None:
    """The visual mesh with smooth normals, linear vertex colours and a matte material."""
    surface = mesh.copy()
    colors = vertex_colors(surface, stored_only=True)
    if colors is not None:
        set_vertex_colors(surface, linear_vertex_colors(colors))

    def matte(tree: dict[str, Any]) -> None:
        tree["materials"] = [MAP_MATERIAL]
        for gltf_mesh in tree.get("meshes", []):
            for primitive in gltf_mesh["primitives"]:
                primitive["material"] = 0

    path.write_bytes(export_glb(surface, include_normals=True, tree_postprocessor=matte))


def export_artifact(
    *,
    output_dir: Path,
    pipeline_input: PipelineInput,
    simplify_result: SimplifyResult,
    coverage: float,
    frame_count: int,
    reconstruction_method: str = "unknown",
    reconstruction_warnings: list[str] | None = None,
    capture_offset_m: tuple[float, float, float] | None = None,
) -> MapArtifact:
    """Write map artifact files to disk."""
    output_dir = output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    map_glb = output_dir / "map.glb"
    collision_glb = output_dir / "collision.glb"
    manifest_json = output_dir / "manifest.json"
    bounds_json = output_dir / "bounds.json"
    report_json = output_dir / "report.json"

    write_map_glb(simplify_result.visual_mesh, map_glb)
    simplify_result.collision_mesh.export(collision_glb)

    bounds = _bounds_from_mesh(simplify_result.visual_mesh)
    bounds_json.write_text(json.dumps(bounds, indent=2), encoding="utf-8")
    centered = is_centered(simplify_result.visual_mesh)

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
    capture_offset_m: tuple[float, float, float] | None = None,
) -> dict:
    checksums = {path.name: sha256_file(path) for path in files if path.exists()}
    manifest = {
        "schema_version": "1.0.0",
        "pipeline_version": __version__,
        "reconstruction_method": reconstruction_method,
        "created_at": datetime.now(tz=UTC).isoformat(),
        "source_video": pipeline_input.video.name,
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
