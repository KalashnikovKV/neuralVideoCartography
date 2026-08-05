from dataclasses import dataclass

import numpy as np
import trimesh

from nvc.ingest.video import IngestResult
from nvc.types.config import PipelineConfig


@dataclass(frozen=True)
class ReconstructResult:
    mesh: trimesh.Trimesh
    coverage: float


def reconstruct_geometry(ingest: IngestResult, config: PipelineConfig) -> ReconstructResult:
    """Build coarse geometry from ingested video.

    Stub implementation: placeholder room box until depth fusion is added.
    """
    _ = config
    mesh = _placeholder_room_mesh()
    coverage = _estimate_coverage(ingest)
    return ReconstructResult(mesh=mesh, coverage=coverage)


def _placeholder_room_mesh() -> trimesh.Trimesh:
    """Simple 4x3x4 m room shell for pipeline wiring."""
    floor = trimesh.creation.box(extents=[4.0, 0.1, 4.0])
    floor.apply_translation([0.0, -0.05, 0.0])

    ceiling = trimesh.creation.box(extents=[4.0, 0.1, 4.0])
    ceiling.apply_translation([0.0, 3.05, 0.0])

    walls = []
    wall_specs = [
        ([4.0, 3.0, 0.1], [0.0, 1.5, -2.05]),
        ([4.0, 3.0, 0.1], [0.0, 1.5, 2.05]),
        ([0.1, 3.0, 4.0], [-2.05, 1.5, 0.0]),
        ([0.1, 3.0, 4.0], [2.05, 1.5, 0.0]),
    ]
    for extents, translation in wall_specs:
        wall = trimesh.creation.box(extents=extents)
        wall.apply_translation(translation)
        walls.append(wall)

    return trimesh.util.concatenate([floor, ceiling, *walls])


def _estimate_coverage(ingest: IngestResult) -> float:
    """Heuristic coverage score until real metrics exist."""
    base = min(ingest.frame_count / 20.0, 1.0)
    if ingest.has_poses:
        base = min(base + 0.15, 1.0)
    return round(base, 3)
