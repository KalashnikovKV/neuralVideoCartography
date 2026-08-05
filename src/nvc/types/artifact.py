from pathlib import Path

from pydantic import BaseModel, Field

from nvc.types.report import BuildReport


class MapArtifact(BaseModel):
    """Output bundle produced by the pipeline."""

    output_dir: Path
    map_glb: Path
    collision_glb: Path
    manifest_json: Path
    bounds_json: Path
    report_json: Path
    report: BuildReport

    model_config = {"arbitrary_types_allowed": True}

    @property
    def paths(self) -> list[Path]:
        return [
            self.map_glb,
            self.collision_glb,
            self.manifest_json,
            self.bounds_json,
            self.report_json,
        ]

    def exists(self) -> bool:
        return all(path.exists() for path in self.paths)
