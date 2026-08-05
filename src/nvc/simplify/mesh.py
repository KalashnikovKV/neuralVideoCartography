from dataclasses import dataclass

import trimesh

from nvc.types.config import PipelineConfig


@dataclass(frozen=True)
class SimplifyResult:
    visual_mesh: trimesh.Trimesh
    collision_mesh: trimesh.Trimesh


def simplify_mesh(mesh: trimesh.Trimesh, config: PipelineConfig) -> SimplifyResult:
    """Reduce mesh complexity to a recognizable game-ready budget."""
    visual = _decimate_to_budget(mesh, config.max_triangles)
    collision_budget = max(int(config.max_triangles * config.collision_triangle_ratio), 100)
    collision = _decimate_to_budget(mesh, collision_budget)
    return SimplifyResult(visual_mesh=visual, collision_mesh=collision)


def _decimate_to_budget(mesh: trimesh.Trimesh, max_triangles: int) -> trimesh.Trimesh:
    if len(mesh.faces) <= max_triangles:
        return mesh.copy()

    try:
        simplified = mesh.simplify_quadric_decimation(max_triangles)
        if simplified is not None and len(simplified.faces) > 0:
            return simplified
    except ImportError:
        pass

    return mesh.copy()
