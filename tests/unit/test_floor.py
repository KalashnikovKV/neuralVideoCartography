import numpy as np

from nvc.reconstruct.floor import _grid_mesh_from_floor_points


def test_grid_mesh_from_floor_points_builds_textured_plane() -> None:
    rng = np.random.default_rng(0)
    points = []
    colors = []
    for x in np.linspace(-0.4, 0.4, 20):
        for z in np.linspace(-0.4, 0.4, 20):
            points.append([x, -0.2 + rng.normal(0, 0.005), z])
            colors.append([0.8, 0.7, 0.6])

    mesh = _grid_mesh_from_floor_points(
        np.asarray(points),
        np.asarray(colors),
        cell_size=0.05,
    )

    assert len(mesh.vertices) > 20
    assert len(mesh.faces) > 20
    assert mesh.extents[1] < 0.2
