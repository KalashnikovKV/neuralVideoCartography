"""Export writer artifact structure."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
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


def _gltf_json(path: Path) -> dict:
    data = path.read_bytes()
    length = int.from_bytes(data[12:16], "little")
    return json.loads(data[20 : 20 + length])


def _first_vertex_colour(path: Path) -> list[int]:
    """COLOR_0 of the first vertex, as engines read it (trimesh drops it when loading a GLB
    with a material)."""
    data = path.read_bytes()
    gltf = _gltf_json(path)
    json_length = int.from_bytes(data[12:16], "little")
    binary = data[20 + json_length + 8 :]
    accessor = gltf["accessors"][gltf["meshes"][0]["primitives"][0]["attributes"]["COLOR_0"]]
    view = gltf["bufferViews"][accessor["bufferView"]]
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    assert accessor["componentType"] == 5121 and accessor["type"] == "VEC4"
    return list(binary[start : start + 4])


def test_the_map_is_a_matte_surface_with_normals_and_linear_vertex_colours(
    tmp_path: Path,
) -> None:
    from nvc.export.writer import linear_vertex_colors, write_map_glb
    from nvc.reconstruct.visuals import set_vertex_colors, vertex_colors

    mesh = trimesh.creation.box(extents=[0.8, 0.1, 0.8])
    # The orange of the sofa in the sample capture, as the video has it (sRGB).
    orange = np.tile(np.array([166, 70, 45, 255], dtype=np.uint8), (len(mesh.vertices), 1))
    set_vertex_colors(mesh, orange)
    path = tmp_path / "map.glb"

    write_map_glb(mesh, path)

    gltf = _gltf_json(path)
    primitive = gltf["meshes"][0]["primitives"][0]
    material = gltf["materials"][primitive["material"]]
    # Not the glTF default: that one is fully metallic and renders the map dark.
    assert material["pbrMetallicRoughness"]["metallicFactor"] == 0.0
    assert material["pbrMetallicRoughness"]["roughnessFactor"] == 0.9
    assert {"POSITION", "NORMAL", "COLOR_0"} <= set(primitive["attributes"])
    assert _first_vertex_colour(path) == [97, 16, 7, 255]
    assert linear_vertex_colors(orange)[0].tolist() == [97, 16, 7, 255]
    stored = trimesh.load(path, force="mesh")
    assert isinstance(stored, trimesh.Trimesh) and len(stored.faces) == len(mesh.faces)
    # The mesh handed in is left as it was.
    kept = vertex_colors(mesh)
    assert kept is not None and kept[0].tolist() == [166, 70, 45, 255]


def test_linear_colours_keep_black_white_and_alpha() -> None:
    from nvc.export.writer import linear_vertex_colors

    srgb = np.array([[0, 0, 0, 255], [255, 255, 255, 128], [10, 10, 10, 255]], dtype=np.uint8)

    assert linear_vertex_colors(srgb).tolist() == [
        [0, 0, 0, 255],
        [255, 255, 255, 128],
        [1, 1, 1, 255],
    ]
