"""Vertex colours of the finished map, taken again from the full-size video frames.

TSDF fusion colours a voxel with the plain mean of every frame that sees it, and from frames
shrunk to the depth size (256 × 192): a sharp frontal frame counts as much as a blurred or a
grazing one, and every small error of a pose smears the pattern. Here every vertex of the
finished visual mesh takes its colour again, from full-size frames: of the frames that see it
(inside the frame, facing the camera, not blocked by the map itself), the few best ones, close,
frontal and sharp, averaged with those weights.

Before that, a frame whose colour of the vertex is far from the median of the frames that see
it is left out: it sees something the map does not have in front of the vertex (a shoe at the
edge of the frame, a strap the fusion lost) or misses the vertex by a pose error. A vertex no
frame sees keeps the colour the fusion gave it. The geometry does not change.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import trimesh

from nvc.platform.modules import modules_available

if TYPE_CHECKING:
    from nvc.reconstruct.poses import PoseBundle

# One candidate frame per window of the video: the sharpest one in it.
VIEW_WINDOW_SEC = 0.2
# The frames are compared at this width; the colour itself is read at the full size.
PREVIEW_WIDTH_PX = 480
# A frame colours a vertex only when it sees the surface at less than about 75° from its normal.
MIN_FACING = 0.25
EDGE_MARGIN_PX = 2
# A ray to the vertex may stop this short of it and still count as reaching it.
OCCLUSION_TOLERANCE_M = 0.01
# A frame whose colour of the vertex (sRGB, 0..1) is this far from the median of the frames
# that see it does not colour the vertex. Vertices seen by fewer frames are not compared.
COLOUR_OUTLIER = 0.15
MIN_FRAMES_TO_COMPARE = 3
# The best frames of a vertex that are averaged; more frames would blur the pattern again.
BEST_FRAMES = 4


@dataclass(frozen=True)
class FrameColours:
    mesh: trimesh.Trimesh
    frame_count: int
    # Share of the vertices coloured from the frames; the rest keep the colour of the fusion.
    coloured_share: float


@dataclass(frozen=True)
class _Lens:
    fx: float
    fy: float
    cx: float
    cy: float
    width: int
    height: int


@dataclass(frozen=True)
class _View:
    frame_index: int
    world_to_camera: np.ndarray  # map coordinates to OpenCV camera axes (+Z forward)
    eye: np.ndarray
    sharpness: float
    preview: np.ndarray  # RGB, uint8, PREVIEW_WIDTH_PX wide


def colour_from_frames(
    mesh: trimesh.Trimesh,
    *,
    video: Path,
    poses: Path | None,
    metadata: Path | None,
    capture_offset_m: tuple[float, float, float],
    max_pose_gap_sec: float = 0.25,
) -> FrameColours | None:
    """``mesh`` (map coordinates, sRGB vertex colours) coloured from the full-size frames, or
    None when the capture has no camera intrinsics, its video does not match them, or no
    frame sees the map."""
    if len(mesh.vertices) == 0 or poses is None or metadata is None:
        return None
    if not modules_available("cv2", "open3d"):
        return None
    from nvc.reconstruct.poses import load_pose_bundle

    lens, fps = _lens(video, metadata)
    if lens is None:
        return None
    bundle = load_pose_bundle(poses)
    views = _pick_views(video, fps, bundle, lens, np.asarray(capture_offset_m), max_pose_gap_sec)
    if not views:
        return None

    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    weights, pixels = _visibility(mesh, views, lens)
    if not (weights > 0).any():
        return None
    _drop_outliers(weights, _preview_colours(weights, pixels, views, lens))
    _keep_best(weights, BEST_FRAMES)
    total, colour = _full_size_colours(video, weights, pixels, views, len(vertices))

    from nvc.reconstruct.visuals import set_vertex_colors, vertex_colors

    coloured = total > 0
    stored = vertex_colors(mesh, stored_only=True)
    rgba = (
        np.full((len(vertices), 4), 255, dtype=np.uint8)
        if stored is None
        else np.array(stored, dtype=np.uint8, copy=True)
    )
    mean = colour[coloured] / total[coloured, None]
    rgba[coloured, :3] = np.round(np.clip(mean, 0.0, 1.0) * 255.0).astype(np.uint8)
    out = mesh.copy()
    set_vertex_colors(out, rgba)
    return FrameColours(out, len(views), float(coloured.mean()))


def _lens(video: Path, metadata: Path) -> tuple[_Lens | None, float]:
    """Intrinsics of the video frames: the ones in the metadata, scaled to the video size."""
    import cv2

    from nvc.ingest.metadata import load_capture_metadata

    loaded = load_capture_metadata(metadata)
    intrinsics = None if loaded is None else loaded.camera_intrinsics
    capture = cv2.VideoCapture(str(video))
    try:
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 30.0)
    finally:
        capture.release()
    if intrinsics is None or width <= 0 or height <= 0:
        return None, fps
    scale_x, scale_y = width / intrinsics.width, height / intrinsics.height
    if abs(scale_x - scale_y) > 0.01 * scale_x:
        # The video is turned against the sensor the intrinsics describe.
        return None, fps
    lens = _Lens(
        fx=intrinsics.fx * scale_x,
        fy=intrinsics.fy * scale_y,
        cx=intrinsics.cx * scale_x,
        cy=intrinsics.cy * scale_y,
        width=width,
        height=height,
    )
    return lens, fps


def _frames(video: Path) -> Iterator[tuple[int, np.ndarray]]:
    """Every frame of the video with its index, as BGR."""
    import cv2

    capture = cv2.VideoCapture(str(video))
    try:
        index = 0
        while capture.grab():
            ok, bgr = capture.retrieve()
            if not ok:
                break
            yield index, bgr
            index += 1
    finally:
        capture.release()


def _pick_views(
    video: Path,
    fps: float,
    bundle: PoseBundle,
    lens: _Lens,
    offset: np.ndarray,
    max_pose_gap_sec: float,
) -> list[_View]:
    """The sharpest frame of every short window of the video, with its camera in the map."""
    import cv2

    from nvc.reconstruct.fusion import opencv_c2w_from_arkit
    from nvc.reconstruct.poses import pose_at

    first = float(bundle.timestamps[0]) - max_pose_gap_sec
    last = float(bundle.timestamps[-1]) + max_pose_gap_sec
    best: dict[int, tuple[float, int, np.ndarray]] = {}
    for index, bgr in _frames(video):
        if bgr.shape[:2] != (lens.height, lens.width):
            return []
        moment = index / fps
        if not first <= moment <= last:
            continue
        scale = min(PREVIEW_WIDTH_PX / bgr.shape[1], 1.0)
        small = cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        sharpness = float(cv2.Laplacian(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), cv2.CV_32F).var())
        window = int(moment // VIEW_WINDOW_SEC)
        if window not in best or sharpness > best[window][0]:
            best[window] = (sharpness, index, small)

    views = []
    for sharpness, index, small in sorted(best.values(), key=lambda item: item[1]):
        pose = pose_at(bundle, index / fps)
        if bundle.source in {"arkit", "arcore"}:
            pose = opencv_c2w_from_arkit(pose)
        pose[:3, 3] += offset
        preview = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        views.append(_View(index, np.linalg.inv(pose), pose[:3, 3].copy(), sharpness, preview))
    return views


def _visibility(
    mesh: trimesh.Trimesh, views: list[_View], lens: _Lens
) -> tuple[np.ndarray, np.ndarray]:
    """(vertices, views): how well the frame shows the vertex, 0 where it does not see it;
    and (vertices, views, 2): where the vertex is in the full-size frame, in pixels.

    The weight grows as the frame looks at the surface from the front (cos²) and from near
    (1 / distance²), and with the sharpness of the frame against the typical one."""
    import open3d as o3d

    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    normals = np.asarray(mesh.vertex_normals, dtype=np.float64)
    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(
        o3d.core.Tensor(vertices.astype(np.float32)),
        o3d.core.Tensor(np.asarray(mesh.faces, dtype=np.uint32)),
    )
    sharpness = np.array([view.sharpness for view in views], dtype=np.float64)
    typical = max(float(np.median(sharpness)), 1e-9)
    sharp_weight = np.sqrt(np.clip(sharpness / typical, 0.25, 4.0))

    weights = np.zeros((len(vertices), len(views)), dtype=np.float32)
    pixels = np.zeros((len(vertices), len(views), 2), dtype=np.float32)
    for column, view in enumerate(views):
        camera = vertices @ view.world_to_camera[:3, :3].T + view.world_to_camera[:3, 3]
        depth = camera[:, 2]
        safe = np.where(np.abs(depth) > 1e-9, depth, 1e-9)
        u = lens.fx * camera[:, 0] / safe + lens.cx
        v = lens.fy * camera[:, 1] / safe + lens.cy
        inside = (
            (depth > 0.05)
            & (u >= EDGE_MARGIN_PX)
            & (u <= lens.width - 1 - EDGE_MARGIN_PX)
            & (v >= EDGE_MARGIN_PX)
            & (v <= lens.height - 1 - EDGE_MARGIN_PX)
        )
        to_eye = view.eye - vertices
        distance = np.linalg.norm(to_eye, axis=1)
        facing = np.abs(np.einsum("ij,ij->i", normals, to_eye)) / np.maximum(distance, 1e-9)
        candidates = np.flatnonzero(inside & (facing >= MIN_FACING))
        if candidates.size == 0:
            continue
        rays = np.empty((candidates.size, 6), dtype=np.float32)
        rays[:, :3] = view.eye
        rays[:, 3:] = -to_eye[candidates] / distance[candidates, None]
        hit = scene.cast_rays(o3d.core.Tensor(rays))["t_hit"].numpy()
        seen = candidates[hit >= distance[candidates] - OCCLUSION_TOLERANCE_M]
        weights[seen, column] = facing[seen] ** 2 / distance[seen] ** 2 * sharp_weight[column]
        pixels[seen, column, 0] = u[seen]
        pixels[seen, column, 1] = v[seen]
    return weights, pixels


def _sample(image: np.ndarray, u: np.ndarray, v: np.ndarray, scale: float) -> np.ndarray:
    """Bilinear RGB (0..1) of ``image`` at full-size pixels (u, v); ``scale`` is the width of
    the image over the width of the full-size frame."""
    height, width = image.shape[:2]
    x = np.clip((u + 0.5) * scale - 0.5, 0, width - 1)
    y = np.clip((v + 0.5) * scale - 0.5, 0, height - 1)
    x0 = np.minimum(np.floor(x).astype(np.int64), width - 2)
    y0 = np.minimum(np.floor(y).astype(np.int64), height - 2)
    fx = (x - x0)[:, None]
    fy = (y - y0)[:, None]
    top = image[y0, x0] * (1 - fx) + image[y0, x0 + 1] * fx
    bottom = image[y0 + 1, x0] * (1 - fx) + image[y0 + 1, x0 + 1] * fx
    return (top * (1 - fy) + bottom * fy) / 255.0


def _preview_colours(
    weights: np.ndarray, pixels: np.ndarray, views: list[_View], lens: _Lens
) -> np.ndarray:
    """(vertices, views, 3): the colour of the vertex in each frame that sees it."""
    colours = np.zeros((*weights.shape, 3), dtype=np.float32)
    for column, view in enumerate(views):
        seen = np.flatnonzero(weights[:, column] > 0)
        if seen.size:
            scale = view.preview.shape[1] / lens.width
            u, v = pixels[seen, column, 0], pixels[seen, column, 1]
            colours[seen, column] = _sample(view.preview, u, v, scale)
    return colours


def _drop_outliers(weights: np.ndarray, colours: np.ndarray) -> None:
    """Zero the weight of a frame whose colour of a vertex is far from the median colour of
    that vertex over the frames that see it. The frame nearest the median always stays."""
    seen = weights > 0
    rows = np.flatnonzero(seen.sum(axis=1) >= MIN_FRAMES_TO_COMPARE)
    if rows.size == 0:
        return
    sub_seen = seen[rows]
    masked = np.where(sub_seen[..., None], colours[rows], np.nan)
    median = np.nanmedian(masked, axis=1)
    distance = np.linalg.norm(colours[rows] - median[:, None, :], axis=2)
    distance[~sub_seen] = np.inf
    nearest = distance.min(axis=1, keepdims=True)
    outlier = sub_seen & (distance > np.maximum(COLOUR_OUTLIER, nearest))
    block = weights[rows]
    block[outlier] = 0.0
    weights[rows] = block


def _keep_best(weights: np.ndarray, count: int) -> None:
    """Zero all but the ``count`` largest weights of every vertex."""
    columns = weights.shape[1]
    if columns <= count:
        return
    threshold = np.partition(weights, columns - count, axis=1)[:, columns - count]
    weights[weights < threshold[:, None]] = 0.0


def _full_size_colours(
    video: Path,
    weights: np.ndarray,
    pixels: np.ndarray,
    views: list[_View],
    vertex_count: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Sum of the weights of every vertex and the weighted sum of its colours (RGB, 0..1),
    read from the full-size frames in one more pass over the video. Only the frames that were
    read count: if the video stops early, a vertex seen only after that keeps its colour."""
    column_of = {view.frame_index: column for column, view in enumerate(views)}
    last = max(column_of)
    total = np.zeros(vertex_count, dtype=np.float64)
    colour = np.zeros((vertex_count, 3), dtype=np.float64)
    for index, bgr in _frames(video):
        column = column_of.get(index)
        if column is not None:
            seen = np.flatnonzero(weights[:, column] > 0)
            if seen.size:
                u, v = pixels[seen, column, 0], pixels[seen, column, 1]
                rgb = _sample(bgr[:, :, ::-1], u, v, 1.0)
                total[seen] += weights[seen, column]
                colour[seen] += weights[seen, column, None] * rgb
        if index >= last:
            break
    return total, colour
