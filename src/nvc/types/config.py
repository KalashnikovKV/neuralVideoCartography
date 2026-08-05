from __future__ import annotations

from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field


class PipelineConfig(BaseModel):
    """Pipeline parameters for video → map transformation."""

    max_triangles: int = Field(default=50_000, ge=1000)
    collision_triangle_ratio: float = Field(default=0.25, gt=0.0, le=1.0)
    min_coverage: float = Field(default=0.5, ge=0.0, le=1.0)
    keyframe_interval_sec: float = Field(default=0.5, gt=0.0)


class PipelineInput(BaseModel):
    """Input bundle accepted by the pipeline."""

    video: Path
    poses: Optional[Path] = None
    metadata: Optional[Path] = None
    config: PipelineConfig = Field(default_factory=PipelineConfig)

    model_config = {"arbitrary_types_allowed": True}
