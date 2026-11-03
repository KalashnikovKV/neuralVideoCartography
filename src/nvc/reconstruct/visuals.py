"""Vertex colors of a trimesh mesh with types the type checker understands.

trimesh declares ``mesh.visual`` as ``ColorVisuals | TextureVisuals | None``, so every direct
``mesh.visual.vertex_colors`` access is flagged. Meshes in this pipeline always carry color
visuals; these helpers state that once instead of at every call site.
"""

from __future__ import annotations

from typing import cast

import numpy as np
import trimesh
from trimesh.visual.color import ColorVisuals


def vertex_colors(mesh: trimesh.Trimesh) -> np.ndarray:
    return np.asarray(cast(ColorVisuals, mesh.visual).vertex_colors)


def set_vertex_colors(mesh: trimesh.Trimesh, colors: np.ndarray) -> None:
    cast(ColorVisuals, mesh.visual).vertex_colors = colors
