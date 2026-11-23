"""Closing the open edges of the map.

Lidar leaves holes where it saw nothing; ``cap_straight_holes`` closes each one with straight
triangles across the opening, leaving the outer rim open. ``fill_gap_above_square`` then drops
that rim straight down onto the zone square, so no gap is left between the map and the square.
"""

from __future__ import annotations

import numpy as np
import trimesh

from nvc.reconstruct.visuals import set_vertex_colors, vertex_colors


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
    edges = _boundary_edges(mesh)
    loops = _boundary_loops(edges)
    if len(loops) < 2:
        return mesh
    spans = [_loop_span_m(loop, mesh.vertices) for loop in loops]
    outer = int(np.argmax(spans))
    boundary = _directed_boundary(edges)
    colors = vertex_colors(mesh)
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
    edges = _boundary_edges(mesh)
    loops = _boundary_loops(edges)
    if not loops:
        return mesh
    spans = [_loop_span_m(loop, mesh.vertices) for loop in loops]
    loop = list(loops[int(np.argmax(spans))])
    if _follows_boundary(loop, _directed_boundary(edges)) is False:
        loop.reverse()

    colors = vertex_colors(mesh)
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


def _boundary_edges(mesh: trimesh.Trimesh) -> np.ndarray:
    """Edges of one face only, as that face directs them: the rims of the openings."""
    from trimesh.grouping import group_rows

    groups = group_rows(mesh.edges_sorted, require_count=1)
    return np.asarray(mesh.edges[groups], dtype=np.int64)


def _boundary_loops(edges: np.ndarray) -> list[list[int]]:
    import networkx as nx

    if len(edges) < 3:
        return []
    graph = nx.Graph()
    graph.add_edges_from(edges.tolist())
    return [list(cycle) for cycle in nx.cycle_basis(graph) if len(cycle) >= 3]


def _directed_boundary(edges: np.ndarray) -> set[tuple[int, int]]:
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


# 2D position of each rim vertex: plain floats, which the ear clipper reads far faster than
# numpy scalars (the same doubles, so the same result).
Plane2D = dict[int, tuple[float, float]]


def _ear_clip_either_way(polygon: list[int], xz: Plane2D) -> list[list[int]]:
    faces = _ear_clip(polygon, xz)
    if faces:
        return faces
    flipped = _ear_clip(list(reversed(polygon)), xz)
    return [face[::-1] for face in flipped]


def _onto_loop_plane(loop: list[int], vertices: np.ndarray) -> Plane2D:
    """The loop laid flat along its best-fit plane: the 2D position of each of its vertices."""
    rows = np.asarray(loop, dtype=np.int64)
    points = np.asarray(vertices[rows], dtype=np.float64)
    offsets = points - points.mean(axis=0)
    _, _, axes = np.linalg.svd(offsets, full_matrices=False)
    flat = zip((offsets @ axes[0]).tolist(), (offsets @ axes[1]).tolist(), strict=True)
    return dict(zip(loop, flat, strict=True))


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


def _ear_clip(polygon: list[int], xz: Plane2D) -> list[list[int]]:
    shape = list(polygon)
    turn = 1.0 if _xz_area(shape, xz) >= 0.0 else -1.0
    faces: list[list[int]] = []
    guard = 0
    while len(shape) > 3 and guard < len(polygon) * 2:
        guard += 1
        clipped = False
        for index in range(len(shape)):
            prev = shape[index - 1]
            current = shape[index]
            nxt = shape[(index + 1) % len(shape)]
            if abs(_xz_cross(prev, current, nxt, xz)) <= 1e-9:
                del shape[index]
                clipped = True
                break
            if not _is_ear(prev, current, nxt, shape, xz, turn):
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
    xz: Plane2D,
    turn: float,
) -> bool:
    if turn * _xz_cross(prev, current, nxt, xz) <= 1e-12:
        return False
    for index in polygon:
        if index in (prev, current, nxt):
            continue
        if _point_in_triangle(index, prev, current, nxt, xz, turn):
            return False
    return True


def _point_in_triangle(
    point: int,
    a: int,
    b: int,
    c: int,
    xz: Plane2D,
    turn: float,
) -> bool:
    return (
        turn * _xz_cross(a, b, point, xz) > 1e-12
        and turn * _xz_cross(b, c, point, xz) > 1e-12
        and turn * _xz_cross(c, a, point, xz) > 1e-12
    )


def _xz_area(loop: list[int], xz: Plane2D) -> float:
    total = 0.0
    for index in range(len(loop)):
        start_x, start_z = xz[loop[index]]
        end_x, end_z = xz[loop[(index + 1) % len(loop)]]
        total += start_x * end_z - end_x * start_z
    return total


def _xz_cross(a: int, b: int, c: int, xz: Plane2D) -> float:
    ax, az = xz[a]
    bx, bz = xz[b]
    cx, cz = xz[c]
    return (bx - ax) * (cz - az) - (bz - az) * (cx - ax)
