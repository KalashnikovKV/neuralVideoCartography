"""The LiDAR path end to end: a capture of a known scene in, the five-file package out.

The real captures (S1, R1, R2) are too large for the repository and are compared byte for byte
by hand; this test runs the same code on a synthetic capture in a few seconds, on every push.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("cv2")
pytest.importorskip("open3d")  # reconstruct_geometry needs both, as the worker image has them
import trimesh  # noqa: E402
from synthetic_capture import BOX_MAX, SyntheticCapture, write_capture  # noqa: E402

from nvc.constants import INVISIBLE_WALL_HEIGHT_M  # noqa: E402
from nvc.ingest.frames import extract_keyframes  # noqa: E402
from nvc.pipeline import build_map  # noqa: E402
from nvc.platform.open3d import open3d_tsdf_usable  # noqa: E402
from nvc.quality import evaluate_package  # noqa: E402
from nvc.reconstruct import metric_fusion  # noqa: E402
from nvc.reconstruct.pipeline import _load_metric_depth  # noqa: E402
from nvc.types.artifact import MapArtifact  # noqa: E402
from nvc.types.config import PipelineConfig  # noqa: E402

# Two voxels of the metric TSDF (1.5 cm): how far a fused surface may sit from the true one.
TOLERANCE_M = 0.03
ZONE_M = 0.8


@pytest.fixture(scope="module")
def capture(tmp_path_factory: pytest.TempPathFactory) -> SyntheticCapture:
    return write_capture(tmp_path_factory.mktemp("capture"))


def build(capture: SyntheticCapture, out: Path, metadata: Path | None = None) -> MapArtifact:
    return build_map(capture.video, out, poses=capture.poses, metadata=metadata or capture.metadata)


def with_metadata(capture: SyntheticCapture, name: str, **changes: object) -> Path:
    """A variant of metadata.json next to the original (depth/ is found relative to it)."""
    payload = json.loads(capture.metadata.read_text())
    payload.update(changes)
    path = capture.folder / f"metadata-{name}.json"
    path.write_text(json.dumps({key: value for key, value in payload.items() if value is not None}))
    return path


def load_map(artifact: MapArtifact) -> trimesh.Trimesh:
    mesh = trimesh.load(artifact.map_glb, force="mesh")
    assert isinstance(mesh, trimesh.Trimesh)
    return mesh


def floor_level(mesh: trimesh.Trimesh) -> float:
    """The floor surface: the top of what lies away from the box, near the zone's edges."""
    away = mesh.vertices[np.abs(mesh.vertices[:, [0, 2]]).max(axis=1) > 0.3]
    return float(away[:, 1].max())


@pytest.mark.parametrize("fusion", ["numpy", "open3d"])
def test_a_lidar_capture_becomes_a_map_of_the_scene(
    capture: SyntheticCapture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fusion: str
) -> None:
    if fusion == "numpy":
        monkeypatch.setattr(metric_fusion, "open3d_tsdf_usable", lambda: False)
    elif not open3d_tsdf_usable():
        pytest.skip("Open3D TSDF is off on this platform (it crashes on macOS); CI runs it")

    artifact = build(capture, tmp_path / "package")

    assert artifact.report.status == "success"
    assert artifact.report.coverage == 1.0
    manifest = json.loads(artifact.manifest_json.read_text())
    assert manifest["reconstruction_method"] == "metric_depth_fusion"
    quality = evaluate_package(artifact.output_dir)
    assert quality.ok, quality.failures()

    mesh = load_map(artifact)
    width, _, depth = mesh.extents
    assert width == pytest.approx(ZONE_M, abs=0.005)
    assert depth == pytest.approx(ZONE_M, abs=0.005)
    # The box stands 10 cm over the floor: its top is where the scene says, and nothing tall
    # stands anywhere else in the zone.
    floor = floor_level(mesh)
    assert mesh.bounds[1, 1] - floor == pytest.approx(BOX_MAX[1], abs=TOLERANCE_M)
    tall = mesh.vertices[mesh.vertices[:, 1] > floor + BOX_MAX[1] * 0.6]
    reach = np.abs(tall[:, [0, 2]]).max(axis=0)
    assert len(tall) > 50
    assert np.all(reach <= BOX_MAX[0] + TOLERANCE_M)
    assert np.all(reach >= BOX_MAX[0] - TOLERANCE_M)
    # The floor reaches the corners of the zone, and the zone square lies under it.
    on_floor = mesh.vertices[np.abs(mesh.vertices[:, 1] - floor) < TOLERANCE_M]
    assert np.abs(on_floor[:, [0, 2]]).max() == pytest.approx(ZONE_M / 2, abs=0.005)
    assert mesh.bounds[0, 1] < floor - 0.005

    collision = trimesh.load(artifact.collision_glb, force="mesh")
    assert isinstance(collision, trimesh.Trimesh)
    assert 100 <= len(collision.faces) <= len(mesh.faces) * 0.25


def test_the_same_capture_builds_the_same_map(capture: SyntheticCapture, tmp_path: Path) -> None:
    first = build(capture, tmp_path / "first")
    second = build(capture, tmp_path / "second")
    for name in ("map.glb", "collision.glb", "bounds.json"):
        assert (first.output_dir / name).read_bytes() == (second.output_dir / name).read_bytes()


def test_a_capture_without_a_zone_anchor_finds_the_zone_around_what_was_filmed(
    capture: SyntheticCapture, tmp_path: Path
) -> None:
    metadata = with_metadata(capture, "no-anchor", zone_anchor=None)
    artifact = build(capture, tmp_path / "package", metadata)

    assert evaluate_package(artifact.output_dir).ok
    center = json.loads(artifact.manifest_json.read_text())["config"]["zone_center_m"]
    # The camera circled the box: the zone is centred on it, not on where the phone was.
    assert center[0] == pytest.approx(0.0, abs=0.02)
    assert center[2] == pytest.approx(0.0, abs=0.02)
    assert load_map(artifact).extents[[0, 2]] == pytest.approx([ZONE_M, ZONE_M], abs=0.005)


def test_the_zone_square_under_the_floor_can_be_left_out(
    capture: SyntheticCapture, tmp_path: Path
) -> None:
    metadata = with_metadata(capture, "no-square", safety_square=False)
    mesh = load_map(build(capture, tmp_path / "package", metadata))

    # Nothing lies under the floor: the map is the box and the floor only.
    assert mesh.bounds[0, 1] == pytest.approx(floor_level(mesh), abs=0.005)
    assert mesh.extents[1] == pytest.approx(BOX_MAX[1], abs=TOLERANCE_M)


def load_collision(artifact: MapArtifact) -> trimesh.Trimesh:
    mesh = trimesh.load(artifact.collision_glb, force="mesh")
    assert isinstance(mesh, trimesh.Trimesh)
    return mesh


def test_the_collision_mesh_has_invisible_walls_on_the_edges_of_the_zone(
    capture: SyntheticCapture, tmp_path: Path
) -> None:
    artifact = build(capture, tmp_path / "package")
    visual, collision = load_map(artifact), load_collision(artifact)
    floor = floor_level(visual)

    # The walls stand on the square the map is cut to and reach a metre above its floor...
    assert collision.extents[[0, 2]] == pytest.approx([ZONE_M, ZONE_M], abs=0.005)
    assert collision.bounds[1, 1] == pytest.approx(floor + INVISIBLE_WALL_HEIGHT_M, abs=0.02)
    # ...from the bottom of the map, so nothing passes under them...
    assert collision.bounds[0, 1] == pytest.approx(visual.bounds[0, 1], abs=0.005)
    # ...and they are not drawn: the visual mesh is the scene only, within the package budgets.
    assert visual.bounds[1, 1] == pytest.approx(floor + BOX_MAX[1], abs=TOLERANCE_M)
    assert evaluate_package(artifact.output_dir).ok


def test_the_invisible_walls_can_be_left_out(capture: SyntheticCapture, tmp_path: Path) -> None:
    metadata = with_metadata(capture, "no-walls", invisible_walls=False)
    artifact = build(capture, tmp_path / "package", metadata)

    # Without walls the collision mesh ends where the scene ends.
    assert load_collision(artifact).bounds[1, 1] == pytest.approx(
        load_map(artifact).bounds[1, 1], abs=TOLERANCE_M
    )


def test_device_depth_that_does_not_fit_the_video_is_not_used(capture: SyntheticCapture) -> None:
    config = PipelineConfig(keyframe_interval_sec=0.25, max_keyframes=48)
    batch = extract_keyframes(capture.video, config)
    assert batch is not None and len(batch.frames) == 20
    index = capture.folder / "depth" / "index.json"
    payload = json.loads(index.read_text())

    def variant(name: str, **changes: object) -> Path:
        path = capture.folder / "depth" / f"index-{name}.json"
        path.write_text(json.dumps({**payload, **changes}))
        return path

    metric = _load_metric_depth(batch, config, index)
    assert metric is not None and len(metric.depths) == 20
    assert metric.depths[0].shape == (192, 256)
    # Switched off, in a format the pipeline does not read, or missing for part of the video:
    # the pipeline does not use device depth at all rather than mix it with guesses.
    assert (
        _load_metric_depth(batch, config.model_copy(update={"use_metric_depth": False}), index)
        is None
    )
    assert _load_metric_depth(batch, config, variant("half", format="float16")) is None
    assert (
        _load_metric_depth(batch, config, variant("short", frames=payload["frames"][:10])) is None
    )
    assert _load_metric_depth(batch, config, capture.folder / "depth" / "absent.json") is None
