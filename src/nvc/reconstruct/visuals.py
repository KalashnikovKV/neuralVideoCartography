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


def vertex_colors(mesh: trimesh.Trimesh, *, stored_only: bool = False) -> np.ndarray | None:
    """RGBA of every vertex, or None when there is no colour per vertex.

    trimesh also answers for a mesh without stored vertex colours: with its default grey, or with
    face colours spread over the vertices. ``stored_only`` turns those answers down.
    """
    visual = mesh.visual
    if stored_only and getattr(visual, "kind", None) != "vertex":
        return None
    colors = getattr(visual, "vertex_colors", None)
    if colors is None or len(colors) != len(mesh.vertices):
        return None
    return np.asarray(colors)


def set_vertex_colors(mesh: trimesh.Trimesh, colors: np.ndarray) -> None:
    cast(ColorVisuals, mesh.visual).vertex_colors = colors
