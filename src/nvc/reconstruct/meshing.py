from __future__ import annotations

from typing import TYPE_CHECKING, cast

import numpy as np
import trimesh
from scipy import ndimage
from skimage.measure import marching_cubes

from nvc.platform.open3d import open3d_mesh_cleanup_usable
from nvc.reconstruct.visuals import set_vertex_colors, vertex_colors

if TYPE_CHECKING:
    from nvc.types.config import PipelineConfig


def pointcloud_to_mesh(
    points: np.ndarray,
    colors: np.ndarray,
    *,
    voxel_size: float,
    max_points: int = 40_000,
    method: str = "auto",
    config: PipelineConfig | None = None,
) -> trimesh.Trimesh:
    """Convert a colored point cloud into a triangle mesh."""
    points, colors = _downsample(points, colors, voxel_size=voxel_size, max_points=max_points)
    points, colors = _remove_outliers(points, colors)

    if len(points) < 100:
        msg = f"Too few points for meshing: {len(points)}"
        raise RuntimeError(msg)

    if method == "poisson" and open3d_mesh_cleanup_usable():
        try:
            return _poisson_mesh(points, colors, voxel_size=voxel_size)
        except Exception:
            pass  # marching cubes below

    mesh = _marching_cubes_mesh(points, colors, voxel_size=voxel_size, config=config)
    return cleanup_mesh(mesh, config=config)


def cleanup_mesh(
    mesh: trimesh.Trimesh,
    *,
    config: PipelineConfig | None = None,
    bridge: bool | None = None,
) -> trimesh.Trimesh:
    """Bridge gaps between parts (when ``bridge`` or the config asks), then drop floating
    fragments."""
    mesh = mesh.copy()
    bridge_gaps = config is not None and config.bridge_mesh_gaps
    if bridge is not None:
        bridge_gaps = bridge
    if bridge_gaps and config is not None:
        from nvc.reconstruct.gap_bridge import bridge_mesh_gaps

        mesh = bridge_mesh_gaps(
            mesh,
            max_gap_m=config.max_bridge_gap_m,
            min_gap_m=config.min_bridge_gap_m,
            bridge_radius_m=config.voxel_size * 0.9,
        )
    return _keep_largest_component(
        mesh,
        min_face_ratio=_component_face_ratio(config),
    )


def drop_downward_faces(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Remove the underside of a marching-cubes crust.

    Faces with a downward normal are the second, jagged floor. Side walls,
    whose normal is nearly horizontal, stay.
    """
    if len(mesh.faces) == 0:
        return mesh

    keep = mesh.face_normals[:, 1] >= 0.0
    if not bool(np.any(keep)):
        msg = "No upward faces remain after dropping the underside"
        raise RuntimeError(msg)

    cropped = _with_faces(mesh, mesh.faces[keep])
    cropped.remove_unreferenced_vertices()
    return cropped


def dominant_floor_y(mesh: trimesh.Trimesh) -> float | None:
    """Height of the largest upward sheet, in 1 cm bins."""
    if len(mesh.faces) == 0:
        return None
    upward = mesh.face_normals[:, 1] > 0.5
    if int(np.count_nonzero(upward)) < 4:
        return None
    bins = np.floor(mesh.triangles_center[upward, 1] / 0.01).astype(np.int64)
    values, counts = np.unique(bins, return_counts=True)
    return float(values[int(np.argmax(counts))] * 0.01)


def drop_floor_underside(
    mesh: trimesh.Trimesh,
    floor_y: float,
    *,
    margin_m: float = 0.03,
) -> trimesh.Trimesh:
    """Drop the floor's lower skin and keep the object's closed shell.

    Downward faces near the floor are the second sheet under the walkable
    surface. Downward faces higher up close the scanned object; removing
    them leaves the voxel walls standing as loose plates.
    """
    if len(mesh.faces) == 0:
        return mesh

    underside = (mesh.face_normals[:, 1] < 0.0) & (mesh.triangles_center[:, 1] < floor_y + margin_m)
    if not bool(np.any(~underside)):
        msg = "No faces remain after dropping the floor underside"
        raise RuntimeError(msg)

    cropped = _with_faces(mesh, mesh.faces[~underside])
    cropped.remove_unreferenced_vertices()
    return cropped


def _with_faces(mesh: trimesh.Trimesh, faces: np.ndarray) -> trimesh.Trimesh:
    """``mesh`` with only ``faces``; every vertex and its colour stay."""
    subset = trimesh.Trimesh(vertices=mesh.vertices, faces=faces, process=False)
    colors = vertex_colors(mesh)
    if colors is not None:
        set_vertex_colors(subset, colors)
    return subset


def smooth_above_floor(
    mesh: trimesh.Trimesh,
    floor_y: float,
    *,
    band_m: float = 0.02,
    iterations: int = 16,
    lamb: float = 0.45,
) -> trimesh.Trimesh:
    """Round the object. Vertices on the floor sheet stay where they are."""
    if len(mesh.vertices) == 0:
        return mesh

    smoothed = mesh.copy()
    neighbors = smoothed.vertex_neighbors
    verts = np.asarray(smoothed.vertices, dtype=np.float64).copy()
    free = verts[:, 1] > floor_y + band_m
    for _ in range(iterations):
        updated = verts.copy()
        for index in np.flatnonzero(free):
            ring = neighbors[index]
            if len(ring) == 0:
                continue
            centroid = verts[ring].mean(axis=0)
            updated[index] = verts[index] + lamb * (centroid - verts[index])
        verts = updated
    smoothed.vertices = verts
    return smoothed


_FLOOR_SQUARE_GAP_M = 0.01


def scene_clip_y(mesh: trimesh.Trimesh, floor_y: float | None) -> float:
    """Plane just under the scanned floor. Geometry below it is dangling noise."""
    heights = mesh.vertices[:, 1]
    if floor_y is None:
        floor_y = float(np.percentile(heights, 20))
    band = (heights >= floor_y - 0.03) & (heights <= floor_y + 0.05)
    if int(np.count_nonzero(band)) < 4:
        return float(np.min(heights))
    return float(np.min(heights[band])) - 0.002


def clip_mesh_above(mesh: trimesh.Trimesh, y_min: float) -> trimesh.Trimesh:
    """Keep the scene above ``y_min`` and cut triangles that cross the plane."""
    if len(mesh.faces) == 0:
        return mesh

    source = vertex_colors(mesh)
    y_cut = float(y_min)
    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.faces, dtype=np.int64)
    inside = vertices[faces][:, :, 1] >= y_cut
    whole = inside.all(axis=1)

    # Corners of every kept face in face order, as _clip_triangle_above gives them: a vertex
    # id, or -1 - k for the k-th new point on the cut. A face wholly above keeps corners 0, 1, 2;
    # only the faces that straddle the cut go through the clipper.
    counts = np.where(whole, 3, 0)
    straddling: dict[int, list[int]] = {}
    cut_points: list[np.ndarray] = []
    cut_colors: list[np.ndarray] = []
    for index in np.flatnonzero(inside.any(axis=1) & ~whole):
        face = faces[index]
        polygon = _clip_triangle_above(vertices[face], face, y_cut)
        if len(polygon) < 3:
            continue
        corners = []
        for point, origin in polygon:
            if origin is None:
                corners.append(-1 - len(cut_points))
                cut_points.append(point)
                if source is not None:
                    cut_colors.append(_cut_color(vertices[face], source[face], point))
            else:
                corners.append(int(origin))
        straddling[int(index)] = corners
        counts[index] = len(corners)

    starts = np.concatenate([[0], np.cumsum(counts)])
    slots = np.empty(int(starts[-1]), dtype=np.int64)
    slots[(starts[:-1][whole][:, None] + np.arange(3)).ravel()] = faces[whole].ravel()
    for index, corners in straddling.items():
        slots[starts[index] : starts[index] + len(corners)] = corners
    if len(slots) == 0:
        return mesh

    # New ids in order of first use: an old vertex the first time a face uses it, a cut point
    # always.
    is_new = slots < 0
    reused = np.flatnonzero(~is_new)
    _, first_use = np.unique(slots[reused], return_index=True)
    first = reused[first_use]
    creates = is_new.copy()
    creates[first] = True
    ids = np.cumsum(creates) - 1
    id_of_vertex = np.empty(len(vertices), dtype=np.int64)
    id_of_vertex[slots[first]] = ids[first]
    ids[reused] = id_of_vertex[slots[reused]]

    # Fan of every kept face in face order: corners (0, i + 1, i + 2) for its i-th triangle.
    triangle_counts = np.maximum(counts - 2, 0)
    owner = np.repeat(np.arange(len(faces)), triangle_counts)
    rank = np.arange(len(owner)) - np.repeat(
        np.cumsum(triangle_counts) - triangle_counts, triangle_counts
    )
    fan_start = starts[:-1][owner]
    triangles = ids[np.column_stack([fan_start, fan_start + rank + 1, fan_start + rank + 2])]

    pick = slots[creates]
    pick = np.where(pick < 0, len(vertices) - 1 - pick, pick)
    clipped = trimesh.Trimesh(
        vertices=np.vstack([vertices, np.asarray(cut_points).reshape(-1, 3)])[pick],
        faces=triangles,
        process=False,
    )
    if source is not None:
        extra = np.asarray(cut_colors, dtype=source.dtype).reshape(-1, source.shape[1])
        set_vertex_colors(clipped, np.vstack([source, extra])[pick])
    clipped.remove_unreferenced_vertices()
    return clipped


def _clip_triangle_above(
    corners: np.ndarray,
    face: np.ndarray,
    y_min: float,
) -> list[tuple[np.ndarray, int | None]]:
    """Sutherland–Hodgman. ``None`` marks a new point on the cut."""
    polygon: list[tuple[np.ndarray, int | None]] = [
        (np.asarray(corners[index], dtype=np.float64), int(face[index])) for index in range(3)
    ]
    kept: list[tuple[np.ndarray, int | None]] = []
    for index, (current, slot) in enumerate(polygon):
        previous, _prev_slot = polygon[index - 1]
        prev_in = float(previous[1]) >= y_min
        curr_in = float(current[1]) >= y_min
        if curr_in:
            if not prev_in:
                kept.append((_cross_plane(previous, current, y_min), None))
            kept.append((current, slot))
        elif prev_in:
            kept.append((_cross_plane(previous, current, y_min), None))
    return kept


def _cross_plane(start: np.ndarray, end: np.ndarray, y_min: float) -> np.ndarray:
    delta = float(end[1] - start[1])
    if abs(delta) < 1e-12:
        return start.copy()
    weight = (y_min - float(start[1])) / delta
    return start + weight * (end - start)


def _cut_color(corners: np.ndarray, colors: np.ndarray, point: np.ndarray) -> np.ndarray:
    # Barycentric against the original triangle, then clip to the segment ends.
    for index in range(3):
        start = corners[index - 1]
        end = corners[index]
        direction = end - start
        length = float(np.dot(direction, direction))
        if length < 1e-16:
            continue
        weight = float(np.dot(point - start, direction) / length)
        if (
            0.0 - 1e-4 <= weight <= 1.0 + 1e-4
            and np.linalg.norm(start + weight * direction - point) < 1e-5
        ):
            weight = float(np.clip(weight, 0.0, 1.0))
            mixed = (1.0 - weight) * colors[index - 1].astype(np.float64) + weight * colors[
                index
            ].astype(np.float64)
            return np.clip(np.rint(mixed), 0, 255).astype(np.uint8)
    return colors[0]


def zone_square_y(
    mesh: trimesh.Trimesh, floor_y: float, gap_m: float = _FLOOR_SQUARE_GAP_M
) -> float:
    """Safety square sits under the lowest kept vertex, not on the same plane."""
    lowest = min(float(np.min(mesh.vertices[:, 1])), float(floor_y))
    return lowest - float(gap_m)


def zone_walls(
    *,
    center: np.ndarray,
    size_m: float,
    bottom_y: float,
    top_y: float,
) -> trimesh.Trimesh:
    """Four vertical walls standing on the edges of the zone square, for the collision mesh only.

    Every wall is two triangles facing into the zone and the same two facing out: an engine that
    collides with front faces only (Godot by default) stops a character from either side.
    """
    half = float(size_m) / 2.0
    cx = float(center[0])
    cz = float(center[2])
    corners = [
        (cx - half, cz - half),
        (cx + half, cz - half),
        (cx + half, cz + half),
        (cx - half, cz + half),
    ]
    vertices: list[list[float]] = []
    faces: list[list[int]] = []
    for (x0, z0), (x1, z1) in zip(corners, corners[1:] + corners[:1]):
        base = len(vertices)
        vertices += [[x0, bottom_y, z0], [x1, bottom_y, z1], [x1, top_y, z1], [x0, top_y, z0]]
        faces += [[base, base + 1, base + 2], [base, base + 2, base + 3]]
        faces += [[base, base + 2, base + 1], [base, base + 3, base + 2]]
    return trimesh.Trimesh(
        vertices=np.asarray(vertices, dtype=np.float64),
        faces=np.asarray(faces, dtype=np.int64),
        process=False,
    )


def append_zone_floor_square(
    mesh: trimesh.Trimesh,
    *,
    center: np.ndarray,
    size_m: float,
    floor_y: float,
    gap_m: float = _FLOOR_SQUARE_GAP_M,
    square_y: float | None = None,
) -> trimesh.Trimesh:
    """Lay the zone square strictly under the scene, never on the same plane."""
    if len(mesh.faces) == 0:
        return mesh

    y = float(square_y) if square_y is not None else zone_square_y(mesh, floor_y, gap_m)
    half = float(size_m) / 2.0
    cx = float(center[0])
    cz = float(center[2])
    square_vertices = np.array(
        [
            [cx - half, y, cz - half],
            [cx + half, y, cz - half],
            [cx + half, y, cz + half],
            [cx - half, y, cz + half],
        ],
        dtype=np.float64,
    )
    square_faces = np.array([[0, 3, 1], [1, 3, 2]], dtype=np.int64)
    offset = len(mesh.vertices)
    vertices = np.vstack([mesh.vertices, square_vertices])
    faces = np.vstack([mesh.faces, square_faces + offset])
    paved = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)

    colors = vertex_colors(mesh)
    if colors is not None:
        pad = np.tile(np.array([255, 255, 255, 255], dtype=np.uint8), (4, 1))
        set_vertex_colors(paved, np.vstack([colors, pad]))
    return paved


def whiten_zone_square(mesh: trimesh.Trimesh, *, min_area_m2: float = 0.01) -> trimesh.Trimesh:
    """The safety square white again, on corners of its own.

    The square is laid with four white vertices, but the simplification welds them to the rim
    dropped down onto it, and the colours from the frames paint every vertex a camera sees, the
    corners of the square among them. Its triangles (the large level ones on the lowest plane of
    the map) get their own white vertices back; the faces, their order and the other colours
    stay as they are.
    """
    colors = vertex_colors(mesh)
    if colors is None or len(mesh.faces) == 0:
        return mesh
    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.faces, dtype=np.int64)
    corners = vertices[faces]
    on_bottom = np.all(np.abs(corners[:, :, 1] - float(vertices[:, 1].min())) < 1e-4, axis=1)
    level = np.abs(np.asarray(mesh.face_normals)[:, 1]) > 0.999
    square = np.flatnonzero(on_bottom & level & (np.asarray(mesh.area_faces) >= min_area_m2))
    if len(square) == 0:
        return mesh
    own = corners[square].reshape(-1, 3)
    faces = faces.copy()
    faces[square] = np.arange(len(vertices), len(vertices) + len(own)).reshape(-1, 3)
    white = np.tile(np.array([255, 255, 255, 255], dtype=colors.dtype), (len(own), 1))
    whitened = trimesh.Trimesh(vertices=np.vstack([vertices, own]), faces=faces, process=False)
    set_vertex_colors(whitened, np.vstack([colors[:, :4], white]))
    whitened.remove_unreferenced_vertices()
    return whitened


def _marching_cubes_mesh(
    points: np.ndarray,
    colors: np.ndarray,
    *,
    voxel_size: float,
    config: PipelineConfig | None = None,
) -> trimesh.Trimesh:
    indices = _voxel_indices(points, voxel_size)
    min_index = indices.min(axis=0)
    indices = indices - min_index

    # An empty one-voxel border is required twice over: binary_closing erodes
    # anything touching the array edge (which would delete a floor lying in the
    # first layer), and marching cubes cannot close a surface at the boundary.
    pad = 1
    grid_shape = indices.max(axis=0) + 1 + 2 * pad

    volume = np.zeros(grid_shape, dtype=np.float32)
    volume[indices[:, 0] + pad, indices[:, 1] + pad, indices[:, 2] + pad] = 1.0
    closing_iterations = config.voxel_closing_iterations if config is not None else 1
    bridge_gaps = config is not None and config.bridge_mesh_gaps
    max_bridge_gap_m = config.max_bridge_gap_m if config is not None else 0.15

    if closing_iterations > 0:
        volume = ndimage.binary_closing(volume, iterations=closing_iterations).astype(np.float32)

    if bridge_gaps:
        from nvc.reconstruct.gap_bridge import bridge_voxel_gaps

        max_gap_voxels = max(int(np.ceil(max_bridge_gap_m / voxel_size)), 2)
        volume = bridge_voxel_gaps(
            volume > 0.5,
            max_gap_voxels=max_gap_voxels,
        ).astype(np.float32)

    verts, faces, _, _ = marching_cubes(volume, level=0.5, spacing=(voxel_size,) * 3)
    verts += (min_index - pad) * voxel_size

    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=True)
    set_vertex_colors(mesh, _nearest_vertex_colors(points, colors, mesh.vertices))
    return mesh


def _poisson_mesh(
    points: np.ndarray,
    colors: np.ndarray,
    *,
    voxel_size: float,
) -> trimesh.Trimesh:
    import open3d as o3d

    cloud = o3d.geometry.PointCloud()
    cloud.points = o3d.utility.Vector3dVector(points)
    cloud.colors = o3d.utility.Vector3dVector(colors)
    cloud.estimate_normals(
        search_param=o3d.geometry.KDTreeSearchParamHybrid(
            radius=voxel_size * 8.0,
            max_nn=30,
        )
    )
    cloud.orient_normals_consistent_tangent_plane(20)

    mesh, _ = o3d.geometry.TriangleMesh.create_from_point_cloud_poisson(
        cloud,
        depth=8,
        scale=1.1,
    )
    mesh = mesh.remove_duplicated_vertices()
    mesh = mesh.remove_degenerate_triangles()
    mesh = mesh.remove_unreferenced_vertices()

    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.triangles, dtype=np.int64)
    result = trimesh.Trimesh(vertices=vertices, faces=faces, process=True)
    set_vertex_colors(result, _nearest_vertex_colors(points, colors, result.vertices))
    return cleanup_mesh(result)


def _downsample(
    points: np.ndarray,
    colors: np.ndarray,
    *,
    voxel_size: float,
    max_points: int,
) -> tuple[np.ndarray, np.ndarray]:
    indices = _voxel_indices(points, voxel_size)
    _, unique_rows = np.unique(indices, axis=0, return_index=True)
    points = points[unique_rows]
    colors = colors[unique_rows]

    if len(points) > max_points:
        rng = np.random.default_rng(0)
        keep = rng.choice(len(points), size=max_points, replace=False)
        points = points[keep]
        colors = colors[keep]

    return points, colors


def _voxel_indices(points: np.ndarray, voxel_size: float) -> np.ndarray:
    """Bin points on a lattice anchored at the world origin.

    Downsampling and meshing must share one lattice: re-binning survivors
    against a shifted grid merges neighbouring voxels and punches holes through
    thin surfaces such as a floor.
    """
    return np.floor(points / voxel_size).astype(np.int64)


def _remove_outliers(
    points: np.ndarray,
    colors: np.ndarray,
    *,
    nb_neighbors: int = 20,
    std_ratio: float = 2.0,
) -> tuple[np.ndarray, np.ndarray]:
    if not open3d_mesh_cleanup_usable() or len(points) < nb_neighbors + 1:
        return points, colors

    import open3d as o3d

    cloud = o3d.geometry.PointCloud()
    cloud.points = o3d.utility.Vector3dVector(points)
    cloud.colors = o3d.utility.Vector3dVector(colors)
    filtered, _ = cloud.remove_statistical_outlier(
        nb_neighbors=nb_neighbors,
        std_ratio=std_ratio,
    )
    return np.asarray(filtered.points), np.asarray(filtered.colors)


def _component_face_ratio(config: PipelineConfig | None) -> float:
    if config is None:
        return 0.05
    ratio = config.min_component_face_ratio
    if config.small_zone_capture:
        ratio = max(ratio, 0.15)
    return ratio


def clip_mesh_below_floor(mesh: trimesh.Trimesh, config: PipelineConfig | None) -> trimesh.Trimesh:
    """Remove faces that fall below the detected floor plane."""
    if config is None or config.floor_y_m is None or len(mesh.faces) == 0:
        return mesh

    threshold = config.floor_y_m - config.floor_clip_margin_m
    face_centroids = mesh.vertices[mesh.faces].mean(axis=1)
    kept_faces = mesh.faces[face_centroids[:, 1] >= threshold]
    if len(kept_faces) == 0:
        return mesh

    return _with_faces(mesh, kept_faces)


def _keep_largest_component(
    mesh: trimesh.Trimesh,
    *,
    min_face_ratio: float = 0.05,
) -> trimesh.Trimesh:
    """Drop specks but keep every substantial body.

    Returning only the single largest body would discard a floor whenever it
    breaks into a few patches, leaving the scanned object floating alone.
    """
    if mesh.body_count <= 1:
        return mesh

    components = mesh.split(only_watertight=False)
    if not components:
        return mesh

    largest_faces = max(len(part.faces) for part in components)
    threshold = max(int(largest_faces * min_face_ratio), 1)
    kept = [part for part in components if len(part.faces) >= threshold]

    if len(kept) == 1:
        return kept[0]
    return cast(trimesh.Trimesh, trimesh.util.concatenate(kept))


def _nearest_vertex_colors(
    source_points: np.ndarray,
    source_colors: np.ndarray,
    vertices: np.ndarray,
) -> np.ndarray:
    from scipy.spatial import KDTree

    tree = KDTree(source_points)
    _, nearest = tree.query(vertices, k=1)
    rgb = (np.clip(source_colors[nearest], 0.0, 1.0) * 255).astype(np.uint8)
    rgba = np.column_stack([rgb, np.full(len(rgb), 255, dtype=np.uint8)])
    return rgba
