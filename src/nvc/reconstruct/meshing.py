from __future__ import annotations

from typing import TYPE_CHECKING, cast

import numpy as np
import trimesh
from scipy import ndimage
from skimage.measure import marching_cubes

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

    mesh_method = method
    if mesh_method == "auto":
        mesh_method = "marching_cubes"

    if mesh_method == "poisson" and _open3d_stable():
        try:
            return _poisson_mesh(points, colors, voxel_size=voxel_size)
        except Exception:
            mesh_method = "marching_cubes"

    mesh = _marching_cubes_mesh(points, colors, voxel_size=voxel_size, config=config)
    return cleanup_mesh(mesh, smooth=False, config=config)


def cleanup_mesh(
    mesh: trimesh.Trimesh,
    *,
    smooth: bool = False,
    config: PipelineConfig | None = None,
    bridge: bool | None = None,
) -> trimesh.Trimesh:
    """Remove floating fragments; optional smoothing is disabled on macOS Open3D builds."""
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
    mesh = _keep_largest_component(
        mesh,
        min_face_ratio=_component_face_ratio(config),
    )
    if len(mesh.vertices) == 0 or not smooth:
        return mesh

    # Open3D smoothing is unstable on some macOS builds and can segfault.
    return mesh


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

    cropped = trimesh.Trimesh(vertices=mesh.vertices, faces=mesh.faces[keep], process=False)
    colors = getattr(mesh.visual, "vertex_colors", None)
    if colors is not None and len(colors) == len(mesh.vertices):
        set_vertex_colors(cropped, np.asarray(colors))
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

    cropped = trimesh.Trimesh(
        vertices=mesh.vertices,
        faces=mesh.faces[~underside],
        process=False,
    )
    colors = getattr(mesh.visual, "vertex_colors", None)
    if colors is not None and len(colors) == len(mesh.vertices):
        set_vertex_colors(cropped, np.asarray(colors))
    cropped.remove_unreferenced_vertices()
    return cropped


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

    colors = getattr(mesh.visual, "vertex_colors", None)
    source = (
        np.asarray(colors) if colors is not None and len(colors) == len(mesh.vertices) else None
    )
    kept_vertices: list[np.ndarray] = []
    kept_colors: list[np.ndarray] = []
    index_of: dict[int, int] = {}
    faces: list[list[int]] = []

    def add_vertex(position: np.ndarray, color: np.ndarray | None) -> int:
        kept_vertices.append(np.asarray(position, dtype=np.float64))
        if color is not None:
            kept_colors.append(color)
        return len(kept_vertices) - 1

    def reuse(index: int) -> int:
        found = index_of.get(index)
        if found is not None:
            return found
        color = source[index] if source is not None else None
        found = add_vertex(mesh.vertices[index], color)
        index_of[index] = found
        return found

    for face in mesh.faces:
        polygon = _clip_triangle_above(mesh.vertices[face], face, float(y_min))
        if len(polygon) < 3:
            continue
        ids = []
        for point, origin in polygon:
            if origin is None:
                color = _cut_color(
                    mesh.vertices[face],
                    source[face] if source is not None else None,
                    point,
                )
                ids.append(add_vertex(point, color))
            else:
                ids.append(reuse(int(origin)))
        for corner in range(1, len(ids) - 1):
            faces.append([ids[0], ids[corner], ids[corner + 1]])

    if not faces:
        return mesh
    clipped = trimesh.Trimesh(
        vertices=np.vstack(kept_vertices),
        faces=np.asarray(faces, dtype=np.int64),
        process=False,
    )
    if source is not None and len(kept_colors) == len(kept_vertices):
        set_vertex_colors(clipped, np.vstack(kept_colors))
    clipped.remove_unreferenced_vertices()
    return clipped


def cap_straight_holes(mesh: trimesh.Trimesh, *, max_span_m: float = 0.4) -> trimesh.Trimesh:
    """Close lidar holes with straight triangles across the opening.

    The outer rim of the map stays open. The patch uses the rim vertices as
    they are and does not pull them down.
    """
    current = mesh
    for _ in range(3):
        capped = _cap_holes_once(current, max_span_m)
        if capped is current:
            break
        current = capped
    return current


def _cap_holes_once(mesh: trimesh.Trimesh, max_span_m: float) -> trimesh.Trimesh:
    if len(mesh.faces) < 3:
        return mesh
    loops = _boundary_loops(mesh)
    if len(loops) < 2:
        return mesh
    spans = [_loop_span_m(loop, mesh.vertices) for loop in loops]
    outer = int(np.argmax(spans))
    boundary = _directed_boundary(mesh)
    colors = _vertex_colors(mesh)
    caps: list[list[int]] = []
    for index, loop in enumerate(loops):
        if index == outer or spans[index] > max_span_m:
            continue
        caps.extend(_straight_cap(loop, mesh.vertices, boundary))
    if not caps:
        return mesh
    capped = mesh.copy()
    capped.faces = np.vstack([capped.faces, np.asarray(caps, dtype=np.int64)])
    if colors is not None:
        set_vertex_colors(capped, colors)
    return capped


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


def _cut_color(
    corners: np.ndarray,
    colors: np.ndarray | None,
    point: np.ndarray,
) -> np.ndarray | None:
    if colors is None:
        return None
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


def _boundary_loops(mesh: trimesh.Trimesh) -> list[list[int]]:
    import networkx as nx
    from trimesh.grouping import group_rows

    groups = group_rows(mesh.edges_sorted, require_count=1)
    if len(groups) < 3:
        return []
    edges = np.asarray(mesh.edges[groups], dtype=np.int64)
    graph = nx.Graph()
    graph.add_edges_from(edges.tolist())
    return [list(cycle) for cycle in nx.cycle_basis(graph) if len(cycle) >= 3]


def _directed_boundary(mesh: trimesh.Trimesh) -> set[tuple[int, int]]:
    from trimesh.grouping import group_rows

    groups = group_rows(mesh.edges_sorted, require_count=1)
    edges = np.asarray(mesh.edges[groups], dtype=np.int64)
    return {(int(start), int(end)) for start, end in edges}


def _loop_span_m(loop: list[int], vertices: np.ndarray) -> float:
    points = vertices[np.asarray(loop, dtype=np.int64)][:, [0, 2]]
    return float(max(np.ptp(points[:, 0]), np.ptp(points[:, 1])))


def _straight_cap(
    loop: list[int],
    vertices: np.ndarray,
    boundary: set[tuple[int, int]],
) -> list[list[int]]:
    """Close one opening with straight edges between its rim vertices.

    A flat opening is triangulated in its own plane (a hole in a steep wall seen
    from above is a line, not an area). An opening that bends around the object
    has no such plane; it gets the triangulation of least area.
    """
    polygon = list(loop)
    if _follows_boundary(polygon, boundary) is True:
        polygon.reverse()
    faces = _ear_clip_either_way(polygon, _onto_loop_plane(polygon, vertices))
    if _closes_loop(faces, polygon):
        return faces
    return _least_area_cap(polygon, vertices)


def _ear_clip_either_way(polygon: list[int], vertices: np.ndarray) -> list[list[int]]:
    faces = _ear_clip(polygon, vertices)
    if faces:
        return faces
    flipped = _ear_clip(list(reversed(polygon)), vertices)
    return [face[::-1] for face in flipped]


def _onto_loop_plane(loop: list[int], vertices: np.ndarray) -> np.ndarray:
    """Copy of ``vertices`` with the loop laid into the X–Z plane along its best-fit plane.

    The 2D helpers read X and Z, so the loop's in-plane axes go there and Y becomes 0.
    """
    rows = np.asarray(loop, dtype=np.int64)
    points = np.asarray(vertices[rows], dtype=np.float64)
    offsets = points - points.mean(axis=0)
    _, _, axes = np.linalg.svd(offsets, full_matrices=False)
    flat = np.array(vertices, dtype=np.float64)
    flat[rows] = np.column_stack([offsets @ axes[0], np.zeros(len(rows)), offsets @ axes[1]])
    return flat


def _closes_loop(faces: list[list[int]], polygon: list[int]) -> bool:
    """Every rim edge is used by exactly one cap triangle (none skipped as collinear)."""
    if len(faces) != len(polygon) - 2:
        return False
    used: dict[frozenset[int], int] = {}
    for face in faces:
        for index in range(3):
            edge = frozenset((face[index], face[(index + 1) % 3]))
            used[edge] = used.get(edge, 0) + 1
    count = len(polygon)
    return all(
        used.get(frozenset((polygon[index], polygon[(index + 1) % count]))) == 1
        for index in range(count)
    )


def _least_area_cap(polygon: list[int], vertices: np.ndarray) -> list[list[int]]:
    """Triangulation of the rim with the least total area (dynamic programming, O(n³)).

    Triangles keep the rim order, so the cap winds like the faces around it.
    """
    points = np.asarray(vertices[np.asarray(polygon, dtype=np.int64)], dtype=np.float64)
    count = len(points)
    cost = np.zeros((count, count))
    split = np.zeros((count, count), dtype=np.int64)
    for gap in range(2, count):
        for start in range(count - gap):
            end = start + gap
            middle = np.arange(start + 1, end)
            areas = 0.5 * np.linalg.norm(
                np.cross(points[middle] - points[start], points[end] - points[start]), axis=1
            )
            totals = cost[start, middle] + cost[middle, end] + areas
            best = int(np.argmin(totals))
            cost[start, end] = totals[best]
            split[start, end] = middle[best]
    faces: list[list[int]] = []
    pending = [(0, count - 1)]
    while pending:
        start, end = pending.pop()
        if end - start < 2:
            continue
        middle = int(split[start, end])
        faces.append([polygon[start], polygon[middle], polygon[end]])
        pending.extend([(start, middle), (middle, end)])
    return faces


def _vertex_colors(mesh: trimesh.Trimesh) -> np.ndarray | None:
    colors = getattr(mesh.visual, "vertex_colors", None)
    if colors is None or len(colors) != len(mesh.vertices):
        return None
    return np.asarray(colors)


def _follows_boundary(loop: list[int], boundary: set[tuple[int, int]]) -> bool | None:
    forward = 0
    backward = 0
    count = len(loop)
    for index in range(count):
        start = loop[index]
        end = loop[(index + 1) % count]
        if (start, end) in boundary:
            forward += 1
        if (end, start) in boundary:
            backward += 1
    if forward == 0 and backward == 0:
        return None
    return forward >= backward


def _ear_clip(polygon: list[int], vertices: np.ndarray) -> list[list[int]]:
    shape = list(polygon)
    turn = 1.0 if _xz_area(shape, vertices) >= 0.0 else -1.0
    faces: list[list[int]] = []
    guard = 0
    while len(shape) > 3 and guard < len(polygon) * 2:
        guard += 1
        clipped = False
        for index in range(len(shape)):
            prev = shape[index - 1]
            current = shape[index]
            nxt = shape[(index + 1) % len(shape)]
            if abs(_xz_cross(prev, current, nxt, vertices)) <= 1e-9:
                del shape[index]
                clipped = True
                break
            if not _is_ear(prev, current, nxt, shape, vertices, turn):
                continue
            faces.append([prev, current, nxt])
            del shape[index]
            clipped = True
            break
        if not clipped:
            return []
    if len(shape) != 3:
        return []
    faces.append(list(shape))
    return faces


def _is_ear(
    prev: int,
    current: int,
    nxt: int,
    polygon: list[int],
    vertices: np.ndarray,
    turn: float,
) -> bool:
    if turn * _xz_cross(prev, current, nxt, vertices) <= 1e-12:
        return False
    for index in polygon:
        if index in (prev, current, nxt):
            continue
        if _point_in_triangle(index, prev, current, nxt, vertices, turn):
            return False
    return True


def _point_in_triangle(
    point: int,
    a: int,
    b: int,
    c: int,
    vertices: np.ndarray,
    turn: float,
) -> bool:
    return (
        turn * _xz_cross(a, b, point, vertices) > 1e-12
        and turn * _xz_cross(b, c, point, vertices) > 1e-12
        and turn * _xz_cross(c, a, point, vertices) > 1e-12
    )


def _xz_area(loop: list[int], vertices: np.ndarray) -> float:
    total = 0.0
    for index in range(len(loop)):
        start = vertices[loop[index]]
        end = vertices[loop[(index + 1) % len(loop)]]
        total += float(start[0] * end[2] - end[0] * start[2])
    return total


def _xz_cross(a: int, b: int, c: int, vertices: np.ndarray) -> float:
    ax, az = float(vertices[a, 0]), float(vertices[a, 2])
    bx, bz = float(vertices[b, 0]), float(vertices[b, 2])
    cx, cz = float(vertices[c, 0]), float(vertices[c, 2])
    return (bx - ax) * (cz - az) - (bz - az) * (cx - ax)


def zone_square_y(
    mesh: trimesh.Trimesh, floor_y: float, gap_m: float = _FLOOR_SQUARE_GAP_M
) -> float:
    """Safety square sits under the lowest kept vertex, not on the same plane."""
    lowest = min(float(np.min(mesh.vertices[:, 1])), float(floor_y))
    return lowest - float(gap_m)


def fill_gap_above_square(
    mesh: trimesh.Trimesh,
    square_y: float,
) -> trimesh.Trimesh:
    """Drop the outer rim straight down onto the safety square.

    The wall closes the empty gap between the map and the square. Interior
    holes stay as they are: those are already capped across the opening.
    """
    if len(mesh.faces) == 0:
        return mesh
    loops = _boundary_loops(mesh)
    if not loops:
        return mesh
    spans = [_loop_span_m(loop, mesh.vertices) for loop in loops]
    loop = list(loops[int(np.argmax(spans))])
    if _follows_boundary(loop, _directed_boundary(mesh)) is False:
        loop.reverse()

    colors = _vertex_colors(mesh)
    base = len(mesh.vertices)
    down_of: dict[int, int] = {}
    extra: list[np.ndarray] = []
    extra_colors: list[np.ndarray] = []
    for index in loop:
        if float(mesh.vertices[index, 1]) <= square_y + 1e-4:
            down_of[index] = index
            continue
        down_of[index] = base + len(extra)
        point = np.asarray(mesh.vertices[index], dtype=np.float64).copy()
        point[1] = float(square_y)
        extra.append(point)
        if colors is not None:
            extra_colors.append(np.asarray(colors[index]))

    faces: list[list[int]] = []
    count = len(loop)
    for index in range(count):
        start = loop[index]
        end = loop[(index + 1) % count]
        start_down = down_of[start]
        end_down = down_of[end]
        if start_down == start and end_down == end:
            continue
        if start_down == start:
            faces.append([start, end_down, end])
        elif end_down == end:
            faces.append([start, start_down, end])
        else:
            faces.append([start, end_down, end])
            faces.append([start, start_down, end_down])
    if not faces:
        return mesh

    filled = mesh.copy()
    if extra:
        filled.vertices = np.vstack([filled.vertices, np.asarray(extra, dtype=np.float64)])
    filled.faces = np.vstack([filled.faces, np.asarray(faces, dtype=np.int64)])
    if colors is not None and extra_colors:
        set_vertex_colors(filled, np.vstack([colors, np.asarray(extra_colors, dtype=np.uint8)]))
    return filled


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

    colors = getattr(mesh.visual, "vertex_colors", None)
    if colors is not None and len(colors) == len(mesh.vertices):
        source = np.asarray(colors)
        pad = np.tile(np.array([255, 255, 255, 255], dtype=np.uint8), (4, 1))
        set_vertex_colors(paved, np.vstack([source, pad]))
    return paved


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
    return cleanup_mesh(result, smooth=False)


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
    if not _open3d_stable() or len(points) < nb_neighbors + 1:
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

    cropped = trimesh.Trimesh(vertices=mesh.vertices, faces=kept_faces, process=False)
    if len(vertex_colors(mesh)) == len(mesh.vertices):
        set_vertex_colors(cropped, vertex_colors(mesh))
    return cropped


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


def _open3d_available() -> bool:
    try:
        import open3d  # noqa: F401
    except ImportError:
        return False
    return True


def _open3d_stable() -> bool:
    """Open3D point-cloud ops segfault on some macOS builds at ~100k+ points."""
    if not _open3d_available():
        return False
    from nvc.platform.open3d import is_open3d_mesh_cleanup_enabled

    return is_open3d_mesh_cleanup_enabled()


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
