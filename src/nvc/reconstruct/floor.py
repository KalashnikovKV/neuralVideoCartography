from __future__ import annotations

import numpy as np
import trimesh


def floor_pointcloud_to_mesh(
    points: np.ndarray,
    colors: np.ndarray,
    *,
    cell_size: float = 0.02,
    plane_distance_threshold: float = 0.04,
) -> trimesh.Trimesh:
    """Build a textured floor patch from a downward-looking orbit capture."""
    if len(points) < 100:
        msg = f"Too few points for floor mesh: {len(points)}"
        raise RuntimeError(msg)

    inlier_points, inlier_colors = _extract_floor_points(
        points,
        colors,
        distance_threshold=plane_distance_threshold,
    )
    return _grid_mesh_from_floor_points(
        inlier_points,
        inlier_colors,
        cell_size=cell_size,
    )


def _extract_floor_points(
    points: np.ndarray,
    colors: np.ndarray,
    *,
    distance_threshold: float,
) -> tuple[np.ndarray, np.ndarray]:
    height_points, height_colors = _extract_floor_points_by_height(points, colors)
    if len(height_points) >= 100:
        return height_points, height_colors

    return _extract_floor_points_by_plane(
        points,
        colors,
        distance_threshold=distance_threshold,
    )


def _extract_floor_points_by_height(
    points: np.ndarray,
    colors: np.ndarray,
    *,
    height_percentile: float = 12.0,
    band_m: float = 0.06,
) -> tuple[np.ndarray, np.ndarray]:
    """Keep points near the lowest horizontal layer (floor under a downward orbit)."""
    floor_y = float(np.percentile(points[:, 1], height_percentile))
    mask = points[:, 1] <= floor_y + band_m
    filtered_points = points[mask]
    filtered_colors = colors[mask]

    if len(filtered_points) < 100:
        return filtered_points, filtered_colors

    span_x = float(filtered_points[:, 0].max() - filtered_points[:, 0].min())
    span_z = float(filtered_points[:, 2].max() - filtered_points[:, 2].min())
    if max(span_x, span_z) < 0.25:
        return np.empty((0, 3)), np.empty((0, 3))

    return filtered_points, filtered_colors


def _extract_floor_points_by_plane(
    points: np.ndarray,
    colors: np.ndarray,
    *,
    distance_threshold: float,
) -> tuple[np.ndarray, np.ndarray]:
    try:
        import open3d as o3d
    except ImportError as exc:
        msg = "Open3D is required for floor extraction"
        raise RuntimeError(msg) from exc

    remaining = points.copy()
    remaining_colors = colors.copy()

    for _ in range(4):
        if len(remaining) < 100:
            break

        cloud = o3d.geometry.PointCloud()
        cloud.points = o3d.utility.Vector3dVector(remaining)
        plane_model, inlier_indices = cloud.segment_plane(
            distance_threshold=distance_threshold,
            ransac_n=3,
            num_iterations=2000,
        )
        normal = np.asarray(plane_model[:3], dtype=np.float64)
        normal /= max(np.linalg.norm(normal), 1e-8)
        if normal[1] < 0:
            normal = -normal

        inliers = np.asarray(inlier_indices, dtype=np.int64)
        if normal[1] >= 0.65 and len(inliers) >= 100:
            return remaining[inliers], remaining_colors[inliers]

        keep_mask = np.ones(len(remaining), dtype=bool)
        keep_mask[inliers] = False
        remaining = remaining[keep_mask]
        remaining_colors = remaining_colors[keep_mask]

    msg = "Could not find a floor-like plane in the point cloud"
    raise RuntimeError(msg)


def _grid_mesh_from_floor_points(
    points: np.ndarray,
    colors: np.ndarray,
    *,
    cell_size: float,
) -> trimesh.Trimesh:
    xs = points[:, 0]
    zs = points[:, 2]
    x_min = float(np.percentile(xs, 3.0))
    x_max = float(np.percentile(xs, 97.0))
    z_min = float(np.percentile(zs, 3.0))
    z_max = float(np.percentile(zs, 97.0))

    x_bins = max(int(np.ceil((x_max - x_min) / cell_size)), 2)
    z_bins = max(int(np.ceil((z_max - z_min) / cell_size)), 2)

    sums = np.zeros((x_bins, z_bins, 3), dtype=np.float64)
    heights = np.zeros((x_bins, z_bins), dtype=np.float64)
    counts = np.zeros((x_bins, z_bins), dtype=np.int32)

    for point, color in zip(points, colors):
        xi = int((point[0] - x_min) / cell_size)
        zi = int((point[2] - z_min) / cell_size)
        if xi < 0 or zi < 0 or xi >= x_bins or zi >= z_bins:
            continue
        sums[xi, zi] += color
        heights[xi, zi] += point[1]
        counts[xi, zi] += 1

    occupied = counts > 0
    if int(occupied.sum()) < 4:
        msg = "Not enough floor cells to build a mesh"
        raise RuntimeError(msg)

    mean_heights = np.zeros((x_bins, z_bins), dtype=np.float64)
    mean_colors = np.zeros((x_bins, z_bins, 3), dtype=np.float64)
    mean_heights[occupied] = heights[occupied] / counts[occupied]
    mean_colors[occupied] = sums[occupied] / counts[occupied][:, None]
    occupied = _expand_floor_mask(occupied, mean_heights, mean_colors, iterations=2)

    vertices: list[list[float]] = []
    vertex_colors: list[list[float]] = []
    index_map = np.full((x_bins, z_bins), -1, dtype=np.int32)

    for xi in range(x_bins):
        for zi in range(z_bins):
            if not occupied[xi, zi]:
                continue
            index_map[xi, zi] = len(vertices)
            x = x_min + (xi + 0.5) * cell_size
            z = z_min + (zi + 0.5) * cell_size
            vertices.append([x, float(mean_heights[xi, zi]), z])
            vertex_colors.append(mean_colors[xi, zi].tolist())

    faces: list[list[int]] = []
    for xi in range(x_bins - 1):
        for zi in range(z_bins - 1):
            i00 = index_map[xi, zi]
            i10 = index_map[xi + 1, zi]
            i01 = index_map[xi, zi + 1]
            i11 = index_map[xi + 1, zi + 1]
            if min(i00, i10, i01, i11) < 0:
                continue
            faces.append([i00, i10, i01])
            faces.append([i10, i11, i01])

    if not faces:
        msg = "Floor grid did not produce any faces"
        raise RuntimeError(msg)

    mesh = trimesh.Trimesh(
        vertices=np.asarray(vertices, dtype=np.float64),
        faces=np.asarray(faces, dtype=np.int64),
        process=True,
    )
    rgba = np.column_stack([
        (np.clip(vertex_colors, 0.0, 1.0) * 255).astype(np.uint8),
        np.full(len(vertex_colors), 255, dtype=np.uint8),
    ])
    mesh.visual.vertex_colors = rgba
    return mesh


def _expand_floor_mask(
    occupied: np.ndarray,
    heights: np.ndarray,
    colors: np.ndarray,
    *,
    iterations: int,
) -> np.ndarray:
    mask = occupied.copy()
    for _ in range(iterations):
        for xi in range(mask.shape[0]):
            for zi in range(mask.shape[1]):
                if mask[xi, zi]:
                    continue
                neighbors_h = []
                neighbors_c = []
                for dx, dz in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    xn = xi + dx
                    zn = zi + dz
                    if 0 <= xn < mask.shape[0] and 0 <= zn < mask.shape[1] and mask[xn, zn]:
                        neighbors_h.append(heights[xn, zn])
                        neighbors_c.append(colors[xn, zn])
                if len(neighbors_h) >= 2:
                    heights[xi, zi] = float(np.mean(neighbors_h))
                    colors[xi, zi] = np.mean(neighbors_c, axis=0)
                    mask[xi, zi] = True
    return mask
