import numpy as np

from nvc.reconstruct.meshing import pointcloud_to_mesh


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
