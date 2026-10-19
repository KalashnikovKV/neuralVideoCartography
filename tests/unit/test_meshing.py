import numpy as np
import trimesh

from nvc.reconstruct.meshing import (
    append_zone_floor_square,
    dominant_floor_y,
    drop_downward_faces,
    drop_floor_underside,
    pointcloud_to_mesh,
    smooth_above_floor,
)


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
    box.visual.vertex_colors = np.tile(
        np.array([200, 40, 40, 255], dtype=np.uint8),
        (len(box.vertices), 1),
    )

    cropped = drop_downward_faces(box)

    assert len(cropped.faces) < len(box.faces)
    assert float(cropped.face_normals[:, 1].min()) >= -1e-6
    assert float(cropped.vertices[:, 1].max()) == 0.1
    assert len(cropped.visual.vertex_colors) == len(cropped.vertices)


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
    mesh = trimesh.util.concatenate([floor_up, floor_down, object_down, object_up])

    floor_y = dominant_floor_y(mesh)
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
    floor.visual.vertex_colors = np.tile(
        np.array([180, 70, 60, 255], dtype=np.uint8),
        (len(floor.vertices), 1),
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
    assert float(added[:, 1].max()) < 0.0
    assert abs(float(added[:, 0].mean()) - 1.0) < 1e-6
    assert abs(float(added[:, 2].mean()) + 2.0) < 1e-6
    assert float(paved.face_normals[-1, 1]) > 0.5
    assert np.all(paved.visual.vertex_colors[-4:, :3] == 255)
