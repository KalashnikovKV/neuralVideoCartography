import numpy as np
import pytest
import trimesh

from nvc.reconstruct.zone_crop import (
    ZoneCropError,
    clip_below_height,
    clip_mesh_to_zone,
    crop_to_zone,
    estimate_support_height,
    estimate_zone_center,
    horizontal_span_m,
)

INTRINSIC = np.array(
    [[100.0, 0.0, 32.0], [0.0, 100.0, 24.0], [0.0, 0.0, 1.0]],
    dtype=np.float64,
)


def test_estimate_zone_center_from_crosshair() -> None:
    depth = np.full((48, 64), 2.0, dtype=np.float32)
    pose = np.eye(4)

    center = estimate_zone_center([depth], [pose], INTRINSIC, z_forward_sign=-1.0)

    assert center is not None
    # The camera sits at the origin looking down -Z, so 2 m ahead is z = -2.
    assert center[2] == pytest.approx(-2.0)
    assert center[0] == pytest.approx(0.0, abs=1e-6)


def test_estimate_zone_center_averages_across_views() -> None:
    """Two cameras aimed at the same spot from opposite sides must agree on it."""
    depth = np.full((48, 64), 1.0, dtype=np.float32)

    front = np.eye(4)
    front[:3, 3] = [0.0, 0.0, 1.0]

    back = np.eye(4)
    back[:3, :3] = np.array([[-1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]])
    back[:3, 3] = [0.0, 0.0, -1.0]

    center = estimate_zone_center(
        [depth, depth],
        [front, back],
        INTRINSIC,
        z_forward_sign=-1.0,
    )

    assert center is not None
    assert center[2] == pytest.approx(0.0, abs=1e-6)


def test_estimate_zone_center_without_valid_depth() -> None:
    depth = np.zeros((48, 64), dtype=np.float32)
    assert estimate_zone_center([depth], [np.eye(4)], INTRINSIC, z_forward_sign=-1.0) is None


def test_crop_to_zone() -> None:
    points = np.array(
        [[0.0, 0.0, 0.0], [0.4, 0.0, 0.4], [2.0, 0.0, 0.0], [0.0, 5.0, 0.0]],
        dtype=np.float64,
    )
    colors = np.zeros_like(points)

    cropped, cropped_colors = crop_to_zone(points, colors, np.zeros(3), 1.0)

    # The crop is a vertical column: height is never a reason to discard a point.
    assert len(cropped) == 3
    assert len(cropped_colors) == 3


def test_crop_to_zone_drops_points_outside_the_square() -> None:
    points = np.array([[5.0, 0.0, 5.0]], dtype=np.float64)
    colors = np.zeros_like(points)

    cropped, cropped_colors = crop_to_zone(points, colors, np.zeros(3), 0.8)

    assert len(cropped) == 0
    assert len(cropped_colors) == 0


def test_clip_mesh_to_zone_cuts_a_room_down_to_80cm() -> None:
    room = trimesh.creation.box(extents=[4.0, 0.2, 3.0])

    clipped = clip_mesh_to_zone(room, np.zeros(3), 0.8)

    assert horizontal_span_m(clipped) <= 0.8 + 1e-6
    assert clipped.extents[0] == pytest.approx(0.8, abs=1e-4)
    assert clipped.extents[2] == pytest.approx(0.8, abs=1e-4)
    assert clipped.extents[1] == pytest.approx(0.2, abs=1e-4)


def test_clip_mesh_to_zone_rejects_a_miss() -> None:
    room = trimesh.creation.box(extents=[1.0, 0.2, 1.0])
    room.apply_translation([5.0, 0.0, 5.0])

    with pytest.raises(ZoneCropError):
        clip_mesh_to_zone(room, np.zeros(3), 0.8)


def test_estimate_support_height_finds_sofa_not_floor() -> None:
    rng = np.random.default_rng(0)
    seat = np.column_stack(
        [
            rng.uniform(-0.5, 0.5, 4000),
            rng.normal(-0.85, 0.005, 4000),
            rng.uniform(-0.5, 0.5, 4000),
        ]
    )
    floor = np.column_stack(
        [
            rng.uniform(-0.5, 0.5, 300),
            rng.normal(-1.27, 0.005, 300),
            rng.uniform(-0.5, 0.5, 300),
        ]
    )

    support = estimate_support_height(np.vstack([seat, floor]))

    assert support == pytest.approx(-0.85, abs=0.03)


def test_estimate_support_height_needs_points() -> None:
    assert estimate_support_height(np.zeros((10, 3))) is None


def test_clip_below_height() -> None:
    points = np.array([[0.0, 0.0, 0.0], [0.0, -0.5, 0.0]], dtype=np.float64)
    colors = np.zeros_like(points)

    kept, _ = clip_below_height(points, colors, 0.0, 0.02)

    assert len(kept) == 1


def _clip_face_by_face(corners: np.ndarray, planes: tuple) -> np.ndarray:
    """The clipper before the fast path: every face through every plane, one by one."""
    from nvc.reconstruct.zone_crop import _clip_polygon, _fan_triangles

    polygons = list(corners)
    for axis, limit, keep_greater in planes:
        polygons = [_clip_polygon(polygon, axis, limit, keep_greater) for polygon in polygons]
        polygons = [polygon for polygon in polygons if len(polygon) >= 3]
    triangles = [triangle for polygon in polygons for triangle in _fan_triangles(polygon)]
    return np.vstack(triangles) if triangles else np.empty((0, corners.shape[2]))


@pytest.mark.parametrize("with_colors", [False, True])
def test_clip_faces_gives_exactly_what_clipping_every_face_gives(with_colors: bool) -> None:
    from nvc.reconstruct.zone_crop import _clip_faces

    rng = np.random.default_rng(7)
    # Small triangles scattered over a 1.2 m square: inside, outside, across edges and corners.
    anchors = rng.uniform(-0.6, 0.6, size=(4000, 1, 3))
    corners = anchors + rng.uniform(-0.05, 0.05, size=(4000, 3, 3))
    # Some corners exactly on a plane and within its tolerance.
    corners[::50, 0, 0] = 0.4
    corners[1::50, 1, 2] = -0.4 - 5e-10
    if with_colors:
        colors = rng.integers(0, 256, size=(4000, 3, 4)).astype(np.float64)
        corners = np.concatenate([corners, colors], axis=2)
    planes = ((0, -0.4, True), (0, 0.4, False), (2, -0.4, True), (2, 0.4, False))

    clipped = _clip_faces(corners, planes)

    expected = _clip_face_by_face(corners, planes)
    assert clipped.dtype == expected.dtype
    assert clipped.tobytes() == expected.tobytes()
    assert 0 < len(clipped) < len(corners) * 3


def test_clip_faces_keeps_nothing_of_a_mesh_outside_the_zone() -> None:
    from nvc.reconstruct.zone_crop import _clip_faces

    corners = np.full((3, 3, 3), 5.0) + np.arange(27, dtype=np.float64).reshape(3, 3, 3) * 0.01
    planes = ((0, -0.4, True), (0, 0.4, False), (2, -0.4, True), (2, 0.4, False))

    assert _clip_faces(corners, planes).shape == (0, 3)
