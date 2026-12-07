"""Colours of the map taken from the full-size frames, on a capture whose colours are known.

The synthetic capture films a green box on a red-and-blue checkerboard floor. A map of exactly
that scene, painted magenta, is coloured from the video: every vertex a frame sees must take
the colour the scene has there, and a vertex no frame sees (the floor under the box) must keep
its magenta.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("cv2")
pytest.importorskip("open3d")
import trimesh  # noqa: E402
from synthetic_capture import (  # noqa: E402
    BOX_COLOUR,
    BOX_MAX,
    BOX_MIN,
    FLOOR_CELL_M,
    SyntheticCapture,
    floor_colour,
    write_capture,
)

from nvc.reconstruct.frame_colours import (  # noqa: E402
    _drop_outliers,
    _keep_best,
    colour_from_frames,
)
from nvc.reconstruct.visuals import set_vertex_colors  # noqa: E402

MAGENTA = (255, 0, 255, 255)
# mp4v at 320 × 240 bleeds colour a few pixels over an edge: vertices this close to the edge
# of a cell or of the box are not judged.
EDGE_M = 0.012
# How far a colour of the video may be from the one painted (per channel, 0..255).
COLOUR_TOLERANCE = 45


@pytest.fixture(scope="module")
def painted(tmp_path_factory: pytest.TempPathFactory) -> SyntheticCapture:
    return write_capture(tmp_path_factory.mktemp("painted"), painted=True)


def scene_mesh() -> trimesh.Trimesh:
    """The floor (60 × 60 cm, a vertex every centimetre) and the box, all magenta."""
    steps = np.linspace(-0.3, 0.3, 61)
    x, z = np.meshgrid(steps, steps, indexing="ij")
    vertices = np.column_stack([x.ravel(), np.zeros(x.size), z.ravel()])
    index = np.arange(x.size).reshape(x.shape)
    a, b = index[:-1, :-1].ravel(), index[1:, :-1].ravel()
    c, d = index[1:, 1:].ravel(), index[:-1, 1:].ravel()
    floor = trimesh.Trimesh(
        vertices, np.concatenate([np.column_stack([a, c, b]), np.column_stack([a, d, c])])
    )
    box = trimesh.creation.box(extents=BOX_MAX - BOX_MIN)
    box.apply_translation((BOX_MAX + BOX_MIN) / 2.0)
    box = box.subdivide().subdivide().subdivide()
    mesh = trimesh.util.concatenate([floor, box])
    assert isinstance(mesh, trimesh.Trimesh)
    set_vertex_colors(mesh, np.tile(MAGENTA, (len(mesh.vertices), 1)))
    return mesh


def colour(capture: SyntheticCapture, mesh: trimesh.Trimesh, metadata: Path | None = None):
    return colour_from_frames(
        mesh,
        video=capture.video,
        poses=capture.poses,
        metadata=metadata or capture.metadata,
        capture_offset_m=(0.0, 0.0, 0.0),
    )


def test_every_vertex_a_frame_sees_takes_the_colour_of_the_scene(
    painted: SyntheticCapture,
) -> None:
    result = colour(painted, scene_mesh())
    assert result is not None
    vertices = np.asarray(result.mesh.vertices)
    colours = np.asarray(result.mesh.visual.vertex_colors)[:, :3].astype(int)  # type: ignore[union-attr]
    x, y, z = vertices.T

    on_floor = np.abs(y) < 1e-9
    under_box = (np.abs(x) < BOX_MAX[0] - EDGE_M) & (np.abs(z) < BOX_MAX[2] - EDGE_M)
    near_box = (np.abs(x) < BOX_MAX[0] + EDGE_M) & (np.abs(z) < BOX_MAX[2] + EDGE_M)
    off_edge = (np.abs((x + EDGE_M) % FLOOR_CELL_M - EDGE_M) >= EDGE_M) & (
        np.abs((z + EDGE_M) % FLOOR_CELL_M - EDGE_M) >= EDGE_M
    )
    floor = on_floor & ~near_box & off_edge & (np.abs(x) <= 0.25) & (np.abs(z) <= 0.25)
    expected = floor_colour(x[floor], z[floor]).astype(int)
    right = (np.abs(colours[floor] - expected) <= COLOUR_TOLERANCE).all(axis=1)
    assert floor.sum() > 300
    assert right.mean() > 0.97

    top = (np.abs(y - BOX_MAX[1]) < 1e-9) & under_box
    assert top.sum() > 20
    box_right = (np.abs(colours[top] - np.array(BOX_COLOUR)) <= COLOUR_TOLERANCE).all(axis=1)
    assert box_right.all()

    # The floor under the box is hidden from every frame: it keeps the colour it had.
    hidden = on_floor & under_box
    assert hidden.sum() > 100
    assert (colours[hidden] == MAGENTA[:3]).all()
    assert 0.5 < result.coloured_share < 1.0
    assert result.frame_count == 20


def test_without_intrinsics_or_with_a_turned_video_the_map_keeps_its_colours(
    painted: SyntheticCapture, tmp_path: Path
) -> None:
    payload = json.loads(painted.metadata.read_text())
    no_intrinsics = tmp_path / "no-intrinsics.json"
    without = {key: value for key, value in payload.items() if key != "camera_intrinsics"}
    no_intrinsics.write_text(json.dumps(without))
    assert colour(painted, scene_mesh(), no_intrinsics) is None

    intrinsics = payload["camera_intrinsics"]
    turned = tmp_path / "turned.json"
    turned.write_text(
        json.dumps(
            {
                **payload,
                "camera_intrinsics": {
                    **intrinsics,
                    "width": intrinsics["height"],
                    "height": intrinsics["width"],
                },
            }
        )
    )
    assert colour(painted, scene_mesh(), turned) is None


def test_a_frame_that_sees_something_else_does_not_colour_the_vertex() -> None:
    grey, white = [0.2, 0.2, 0.2], [0.9, 0.9, 0.9]
    weights = np.ones((2, 5), dtype=np.float32)
    weights[1, 2:] = 0.0  # the second vertex is seen by two frames only
    colours = np.array([[grey, grey, grey, grey, white], [grey, white, grey, grey, grey]])

    _drop_outliers(weights, colours.astype(np.float32))

    # A shoe in one frame of five: that frame is left out.
    assert weights[0].tolist() == [1.0, 1.0, 1.0, 1.0, 0.0]
    # Two frames cannot tell which of them is wrong: both stay.
    assert weights[1].tolist() == [1.0, 1.0, 0.0, 0.0, 0.0]


def test_only_the_best_frames_of_a_vertex_are_averaged() -> None:
    weights = np.array([[0.1, 0.5, 0.3, 0.9, 0.2], [0.0, 0.0, 0.4, 0.0, 0.0]], dtype=np.float32)
    _keep_best(weights, 2)
    np.testing.assert_allclose(weights, [[0, 0.5, 0, 0.9, 0], [0, 0, 0.4, 0, 0]])


def test_a_video_that_stops_early_leaves_the_rest_of_the_map_as_it_was(
    painted: SyntheticCapture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nvc.reconstruct import frame_colours

    full = colour(painted, scene_mesh())
    assert full is not None
    real_frames = frame_colours._frames
    passes: list[int] = []

    def frames_cut_in_the_second_pass(video: Path):
        passes.append(1)
        for index, bgr in real_frames(video):
            # The second pass reads the colours: it fails half way, as FFmpeg did when it
            # could not start its threads.
            if len(passes) == 2 and index >= 20:
                return
            yield index, bgr

    monkeypatch.setattr(frame_colours, "_frames", frames_cut_in_the_second_pass)
    cut = colour(painted, scene_mesh())
    assert cut is not None
    before = np.asarray(full.mesh.visual.vertex_colors)[:, :3].astype(int)  # type: ignore[union-attr]
    after = np.asarray(cut.mesh.visual.vertex_colors)[:, :3].astype(int)  # type: ignore[union-attr]
    kept = (after == MAGENTA[:3]).all(axis=1)
    changed = ~kept
    # The vertices only the lost frames saw keep their colour; the others are not darkened by
    # the weight of frames that were never read.
    assert kept.sum() > (before == MAGENTA[:3]).all(axis=1).sum()
    assert np.abs(after[changed].mean(axis=0) - before[changed].mean(axis=0)).max() < 12
