from __future__ import annotations

from typing import TYPE_CHECKING, Optional

import numpy as np
import trimesh
from scipy import ndimage
from skimage.measure import marching_cubes

if TYPE_CHECKING:
    from nvc.types.config import PipelineConfig


def pointcloud_to_mesh(
    points: np.ndarray,
    colors: np.ndarray,
    *,
    voxel_size: float,
    max_points: int = 40_000,
    method: str = "auto",
    config: Optional["PipelineConfig"] = None,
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
    config: Optional["PipelineConfig"] = None,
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
        cropped.visual.vertex_colors = np.asarray(colors)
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

    underside = (mesh.face_normals[:, 1] < 0.0) & (
        mesh.triangles_center[:, 1] < floor_y + margin_m
    )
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
        cropped.visual.vertex_colors = np.asarray(colors)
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


def append_zone_floor_square(
    mesh: trimesh.Trimesh,
    *,
    center: np.ndarray,
    size_m: float,
    floor_y: float,
) -> trimesh.Trimesh:
    """Lay a square of the capture zone under the floor so pits show the square."""
    if len(mesh.faces) == 0:
        return mesh

    heights = mesh.vertices[:, 1]
    on_floor = (heights >= floor_y) & (heights < floor_y + 0.01)
    if bool(np.any(on_floor)):
        support_y = float(np.median(heights[on_floor]))
    else:
        support_y = float(floor_y)
    y = support_y - 0.001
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
        paved.visual.vertex_colors = np.vstack([source, pad])
    return paved


def _marching_cubes_mesh(
    points: np.ndarray,
    colors: np.ndarray,
    *,
    voxel_size: float,
    config: Optional["PipelineConfig"] = None,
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
    mesh.visual.vertex_colors = _nearest_vertex_colors(points, colors, mesh.vertices)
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
    result.visual.vertex_colors = _nearest_vertex_colors(points, colors, result.vertices)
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


def _component_face_ratio(config: Optional["PipelineConfig"]) -> float:
    if config is None:
        return 0.05
    ratio = config.min_component_face_ratio
    if config.small_zone_capture:
        ratio = max(ratio, 0.15)
    return ratio


def clip_mesh_below_floor(mesh: trimesh.Trimesh, config: Optional["PipelineConfig"]) -> trimesh.Trimesh:
    """Remove faces that fall below the detected floor plane."""
    if config is None or config.floor_y_m is None or len(mesh.faces) == 0:
        return mesh

    threshold = config.floor_y_m - config.floor_clip_margin_m
    face_centroids = mesh.vertices[mesh.faces].mean(axis=1)
    kept_faces = mesh.faces[face_centroids[:, 1] >= threshold]
    if len(kept_faces) == 0:
        return mesh

    cropped = trimesh.Trimesh(vertices=mesh.vertices, faces=kept_faces, process=False)
    if len(mesh.visual.vertex_colors) == len(mesh.vertices):
        cropped.visual.vertex_colors = np.asarray(mesh.visual.vertex_colors)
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
    return trimesh.util.concatenate(kept)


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
    from scipy.spatial import cKDTree

    tree = cKDTree(source_points)
    _, nearest = tree.query(vertices, k=1)
    rgb = (np.clip(source_colors[nearest], 0.0, 1.0) * 255).astype(np.uint8)
    rgba = np.column_stack([rgb, np.full(len(rgb), 255, dtype=np.uint8)])
    return rgba
