from typing import cast

import numpy as np
import trimesh

from nvc.reconstruct.hole_capping import cap_straight_holes, fill_gap_above_square
from nvc.reconstruct.meshing import (
    append_zone_floor_square,
    clip_mesh_above,
    dominant_floor_y,
    drop_downward_faces,
    drop_floor_underside,
    pointcloud_to_mesh,
    scene_clip_y,
    smooth_above_floor,
    whiten_zone_square,
    zone_walls,
)
from nvc.reconstruct.visuals import set_vertex_colors, vertex_colors


def test_pointcloud_to_mesh() -> None:
    rng = np.random.default_rng(0)
    grid = np.linspace(-1.0, 1.0, 12)
    xs, ys, zs = np.meshgrid(grid, grid, grid)
    points = np.column_stack([xs.ravel(), ys.ravel(), zs.ravel()])
    points = points[np.linalg.norm(points, axis=1) < 1.1]
    colors = rng.random((len(points), 3))

    mesh = pointcloud_to_mesh(points, colors, voxel_size=0.15, max_points=10_000)

    assert len(mesh.vertices) > 0
    assert len(mesh.faces) > 0


def test_flat_floor_survives_meshing() -> None:
    """A floor sits in the first voxel layer, where binary_closing used to erase it."""
    rng = np.random.default_rng(1)
    grid = np.linspace(-0.6, 0.6, 60)
    xs, zs = np.meshgrid(grid, grid)

    floor = np.column_stack([xs.ravel(), np.zeros(xs.size), zs.ravel()])

    box_grid = np.linspace(-0.15, 0.15, 20)
    bxs, bys, bzs = np.meshgrid(box_grid, np.linspace(0.0, 0.3, 20), box_grid)
    box = np.column_stack([bxs.ravel(), bys.ravel(), bzs.ravel()])

    points = np.vstack([floor, box])
    colors = rng.random((len(points), 3))

    mesh = pointcloud_to_mesh(points, colors, voxel_size=0.03, max_points=40_000)

    extents = mesh.extents
    assert extents[0] > 1.0
    assert extents[2] > 1.0
    assert extents[1] > 0.25


def test_drop_downward_faces_keeps_the_top_and_the_walls() -> None:
    box = trimesh.creation.box(extents=(0.4, 0.2, 0.4))
    set_vertex_colors(
        box,
        np.tile(np.array([200, 40, 40, 255], dtype=np.uint8), (len(box.vertices), 1)),
    )

    cropped = drop_downward_faces(box)

    assert len(cropped.faces) < len(box.faces)
    assert float(cropped.face_normals[:, 1].min()) >= -1e-6
    assert float(cropped.vertices[:, 1].max()) == 0.1
    colors = vertex_colors(cropped)
    assert colors is not None and len(colors) == len(cropped.vertices)


def test_drop_downward_faces_rejects_an_underside_only_mesh() -> None:
    box = trimesh.creation.box(extents=(0.4, 0.2, 0.4))
    underside = box.faces[box.face_normals[:, 1] < 0.0]
    mesh = trimesh.Trimesh(vertices=box.vertices, faces=underside, process=False)

    try:
        drop_downward_faces(mesh)
    except RuntimeError as exc:
        assert "upward faces" in str(exc)
    else:
        raise AssertionError("underside-only mesh should fail")


def _sheet(y: float, *, normal_up: bool, scale: float = 0.4) -> trimesh.Trimesh:
    verts = np.array(
        [
            [-scale, y, -scale],
            [scale, y, -scale],
            [scale, y, scale],
            [-scale, y, scale],
        ]
    )
    faces = [[0, 3, 1], [1, 3, 2]] if normal_up else [[0, 1, 3], [1, 2, 3]]
    return trimesh.Trimesh(vertices=verts, faces=faces, process=False)


def test_floor_underside_goes_and_the_object_shell_stays() -> None:
    floor_up = _sheet(0.0, normal_up=True)
    floor_down = _sheet(-0.02, normal_up=False)
    object_down = _sheet(0.08, normal_up=False, scale=0.1)
    object_up = _sheet(0.2, normal_up=True, scale=0.1)
    mesh = cast(
        trimesh.Trimesh, trimesh.util.concatenate([floor_up, floor_down, object_down, object_up])
    )

    floor_y = dominant_floor_y(mesh)
    assert floor_y is not None
    assert floor_y == 0.0
    cropped = drop_floor_underside(mesh, floor_y)

    assert float(cropped.vertices[:, 1].min()) >= -1e-6
    assert abs(float(cropped.vertices[:, 1].max()) - 0.2) < 1e-6
    assert np.any(np.isclose(cropped.vertices[:, 1], 0.08))


def test_smooth_above_floor_rounds_a_spike_and_keeps_the_floor() -> None:
    floor = _sheet(0.0, normal_up=True)
    peak = len(floor.vertices)
    verts = np.vstack([floor.vertices, [[0.0, 0.12, 0.0]]])
    faces = np.vstack([floor.faces, [[peak, 0, 1], [peak, 1, 2], [peak, 2, 3], [peak, 3, 0]]])
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)

    smoothed = smooth_above_floor(mesh, 0.0, iterations=4)

    assert smoothed.vertices[peak, 1] < 0.12
    assert np.allclose(smoothed.vertices[:peak, 1], 0.0)


def test_zone_floor_square_matches_the_capture_zone_and_sits_under_the_floor() -> None:
    floor = _sheet(0.0, normal_up=True, scale=0.2)
    set_vertex_colors(
        floor,
        np.tile(np.array([180, 70, 60, 255], dtype=np.uint8), (len(floor.vertices), 1)),
    )

    paved = append_zone_floor_square(
        floor,
        center=np.array([1.0, 0.0, -2.0]),
        size_m=0.8,
        floor_y=0.0,
    )

    added = paved.vertices[-4:]
    assert abs(float(added[:, 0].max() - added[:, 0].min()) - 0.8) < 1e-6
    assert abs(float(added[:, 2].max() - added[:, 2].min()) - 0.8) < 1e-6
    assert float(added[:, 1].max()) <= -0.01 + 1e-6
    assert float(paved.vertices[:-4, 1].min()) >= float(added[:, 1].max()) + 0.009
    assert abs(float(added[:, 0].mean()) - 1.0) < 1e-6
    assert abs(float(added[:, 2].mean()) + 2.0) < 1e-6
    assert float(paved.face_normals[-1, 1]) > 0.5
    colors = vertex_colors(paved)
    assert colors is not None and np.all(colors[-4:, :3] == 255)

    # The colours from the frames paint every vertex a camera sees, the corners of the square
    # among them: the square gets corners of its own and its white back, the rest keeps its paint.
    painted = trimesh.Trimesh(vertices=paved.vertices, faces=paved.faces, process=False)
    sofa = np.array([180, 70, 60, 255], dtype=np.uint8)
    set_vertex_colors(painted, np.tile(sofa, (len(painted.vertices), 1)))
    whitened = whiten_zone_square(painted)
    after = vertex_colors(whitened)
    assert after is not None
    assert len(whitened.faces) == len(paved.faces)
    assert np.all(after[whitened.faces[-2:]][..., :3] == 255)
    assert np.all(after[whitened.faces[:-2]][..., :3] == sofa[:3])
    assert float(whitened.face_normals[-1, 1]) > 0.5


def test_safety_square_off_leaves_the_mesh_alone() -> None:
    from nvc.reconstruct.pipeline import _lay_zone_floor
    from nvc.types.config import PipelineConfig

    floor = _sheet(0.0, normal_up=True)
    laid = _lay_zone_floor(floor, PipelineConfig(safety_square=False), 0.0, None)

    assert len(laid.faces) == len(floor.faces)
    assert len(laid.vertices) == len(floor.vertices)


def test_gap_under_the_map_is_filled_down_to_the_square() -> None:
    floor = _sheet(0.0, normal_up=True, scale=0.2)
    square_y = -0.01
    filled = fill_gap_above_square(floor, square_y)
    paved = append_zone_floor_square(
        filled,
        center=np.zeros(3),
        size_m=0.8,
        floor_y=0.0,
        square_y=square_y,
    )

    tops = paved.vertices[np.isclose(paved.vertices[:, 1], 0.0)]
    at_square = paved.vertices[np.isclose(paved.vertices[:, 1], square_y)]
    assert len(tops) == 4
    for top in tops:
        distance = np.linalg.norm(at_square[:, [0, 2]] - top[[0, 2]], axis=1)
        assert np.any(distance < 1e-6)
    assert np.allclose(paved.vertices[-4:, 1], square_y)
    wall_normals = paved.face_normals[len(floor.faces) : -2]
    centers = paved.triangles_center[len(floor.faces) : -2]
    assert len(wall_normals) > 0
    assert np.all(np.abs(wall_normals[:, 1]) < 0.1)
    outward = np.sum(wall_normals[:, [0, 2]] * centers[:, [0, 2]], axis=1)
    assert np.all(outward > 0.0)


def test_geometry_below_the_square_is_cut_away() -> None:
    floor = _sheet(0.0, normal_up=True)
    tip = len(floor.vertices)
    verts = np.vstack([floor.vertices, [[0.0, -0.2, 0.0]]])
    faces = np.vstack([floor.faces, [[tip, 0, 1]]])
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)

    clipped = clip_mesh_above(mesh, scene_clip_y(mesh, 0.0))

    assert float(clipped.vertices[:, 1].min()) > -0.05
    assert not np.any(np.isclose(clipped.vertices[:, 1], -0.2))


def test_straight_cap_closes_an_interior_hole_and_leaves_the_rim() -> None:
    xs = np.linspace(-0.2, 0.2, 5)
    zs = np.linspace(-0.2, 0.2, 5)
    index = {(i, j): i * 5 + j for i in range(5) for j in range(5)}
    verts = [[x, 0.0, z] for x in xs for z in zs]
    faces = []
    for i in range(4):
        for j in range(4):
            if i == 2 and j == 2:
                continue
            a, b = index[i, j], index[i + 1, j]
            c, d = index[i + 1, j + 1], index[i, j + 1]
            faces.append([a, d, b])
            faces.append([b, d, c])
    floor = trimesh.Trimesh(vertices=np.array(verts), faces=np.array(faces), process=False)

    capped = cap_straight_holes(floor, max_span_m=0.2)

    assert len(capped.faces) > len(floor.faces)
    hole = [index[2, 2], index[3, 2], index[3, 3], index[2, 3]]
    assert np.allclose(capped.vertices[hole, 1], 0.0)


def test_straight_cap_closes_a_hole_in_a_steep_wall() -> None:
    # A wall standing on the floor; from above its opening is a line, not an area.
    xs = np.linspace(-0.2, 0.2, 5)
    ys = np.linspace(0.0, 0.4, 5)
    index = {(i, j): i * 5 + j for i in range(5) for j in range(5)}
    verts = [[x, y, 0.0] for x in xs for y in ys]
    faces = []
    for i in range(4):
        for j in range(4):
            if i in (1, 2) and j in (1, 2):
                continue
            a, b = index[i, j], index[i + 1, j]
            c, d = index[i + 1, j + 1], index[i, j + 1]
            faces.append([a, b, d])
            faces.append([b, c, d])
    wall = trimesh.Trimesh(vertices=np.array(verts), faces=np.array(faces), process=False)
    rim_edges = 16

    capped = cap_straight_holes(wall, max_span_m=0.4)

    open_edges = trimesh.grouping.group_rows(capped.edges_sorted, require_count=1)
    assert len(open_edges) == rim_edges
    assert capped.is_winding_consistent


def test_straight_cap_closes_a_hole_that_bends_around_the_object() -> None:
    # A wall wrapped around three sides of a box; the opening turns both corners.
    def around(s: float) -> tuple[float, float]:
        if s <= 0.3:
            return 0.0, 0.3 - s
        if s <= 0.5:
            return s - 0.3, 0.0
        return 0.2, s - 0.5

    ss = np.linspace(0.0, 0.8, 17)
    ys = np.linspace(0.0, 0.15, 4)
    index = {(i, j): i * len(ys) + j for i in range(len(ss)) for j in range(len(ys))}
    verts = [[around(s)[0], y, around(s)[1]] for s in ss for y in ys]
    faces = []
    for i in range(len(ss) - 1):
        for j in range(len(ys) - 1):
            if 4 <= i <= 11 and j == 1:
                continue
            a, b = index[i, j], index[i + 1, j]
            c, d = index[i + 1, j + 1], index[i, j + 1]
            faces.append([a, b, d])
            faces.append([b, c, d])
    wall = trimesh.Trimesh(vertices=np.array(verts), faces=np.array(faces), process=False)
    rim_edges = 2 * (len(ss) - 1) + 2 * (len(ys) - 1)

    capped = cap_straight_holes(wall, max_span_m=0.4)

    open_edges = trimesh.grouping.group_rows(capped.edges_sorted, require_count=1)
    assert len(open_edges) == rim_edges
    assert capped.is_winding_consistent


def test_invisible_walls_stand_on_the_edges_of_the_zone_and_stop_from_both_sides() -> None:
    walls = zone_walls(center=np.array([0.1, 0.0, -0.2]), size_m=0.8, bottom_y=-0.05, top_y=1.0)

    assert len(walls.faces) == 16
    np.testing.assert_allclose(walls.bounds, [[-0.3, -0.05, -0.6], [0.5, 1.0, 0.2]], atol=1e-12)
    # Every vertex is on an edge of the square, and every face is upright.
    offsets = np.abs(walls.vertices[:, [0, 2]] - [0.1, -0.2])
    assert np.allclose(offsets.max(axis=1), 0.4)
    normals = walls.face_normals
    assert np.allclose(normals[:, 1], 0.0)
    # Each face has a twin facing the other way: front-face-only engines collide from both sides.
    for normal in normals:
        assert np.isclose(normals @ normal, -1.0).sum() >= 1
