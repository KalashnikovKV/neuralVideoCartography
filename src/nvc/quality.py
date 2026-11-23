"""Acceptance checks for a five-file map package.

Pipeline-side criteria from the technical specification:

- Q1 — status is success or fail, and the method is never ``placeholder``
- Q2 — visual mesh has at most 50 000 triangles
- Q3 — collision has at least 100 faces and at most 25% of the visual faces
- Q4 — ``map.glb`` ≤ 25 MB and ``collision.glb`` ≤ 8 MB
- Q5 — both GLB files load as a triangle mesh
- METERS — sensor meters, Y-up, centroid at the origin, geometry scale 1
- ZONE — both horizontal sides are at most 80 cm
- Q7 — two runs share a method and their triangle counts differ by at most 15%

Q2–Q5 and METERS apply to a successful package. An honest ``fail`` is checked
with Q1 only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import trimesh

from nvc.constants import (
    CENTERED_CENTROID_TOLERANCE_M,
    COLLISION_FACE_MINIMUM,
    COLLISION_GLB_MAX_BYTES,
    COLLISION_TRIANGLE_RATIO,
    DEFAULT_ZONE_SIZE_M,
    MAP_GLB_MAX_BYTES,
    TRIANGLE_REPRODUCIBILITY_RATIO,
    VISUAL_TRIANGLE_BUDGET,
)

SUCCESS_CRITERIA = ("Q1", "Q2", "Q3", "Q4", "Q5", "METERS", "ZONE")


@dataclass(frozen=True)
class QualityLimits:
    max_visual_triangles: int = VISUAL_TRIANGLE_BUDGET
    max_collision_ratio: float = COLLISION_TRIANGLE_RATIO
    min_collision_faces: int = COLLISION_FACE_MINIMUM
    max_map_bytes: int = MAP_GLB_MAX_BYTES
    max_collision_bytes: int = COLLISION_GLB_MAX_BYTES
    triangle_tolerance: float = TRIANGLE_REPRODUCIBILITY_RATIO
    centered_tolerance_m: float = CENTERED_CENTROID_TOLERANCE_M


@dataclass(frozen=True)
class CriterionResult:
    code: str
    passed: bool
    applicable: bool
    detail: str


@dataclass(frozen=True)
class QualityReport:
    results: tuple[CriterionResult, ...]
    # Faces of the meshes the checks loaded (a successful package only), so the caller does not
    # have to load the GLB files again to count them.
    visual_faces: int | None = None
    collision_faces: int | None = None

    @property
    def ok(self) -> bool:
        return all(item.passed for item in self.results if item.applicable)

    def failures(self) -> list[CriterionResult]:
        return [item for item in self.results if item.applicable and not item.passed]


def evaluate_package(
    artifact_dir: Path,
    limits: QualityLimits | None = None,
) -> QualityReport:
    """Check one map package against the pipeline-side acceptance criteria."""
    limits = limits or QualityLimits()
    artifact_dir = artifact_dir.expanduser().resolve()
    manifest = _read_json(artifact_dir / "manifest.json")
    report = _read_json(artifact_dir / "report.json")
    status = str(report.get("status", ""))
    method = str(manifest.get("reconstruction_method", ""))
    success = status == "success"

    results = [_check_q1(status, method)]
    if not success:
        results.extend(_skipped_success_criteria(status))
        return QualityReport(results=tuple(results))

    visual = _load_mesh(artifact_dir / "map.glb")
    collision = _load_mesh(artifact_dir / "collision.glb")
    results.append(_check_q2(visual, limits))
    results.append(_check_q3(visual, collision, limits))
    results.append(_check_q4(artifact_dir, limits))
    results.append(_check_q5(visual, collision))
    results.append(_check_meters(manifest, visual, limits))
    results.append(_check_zone(visual))
    return QualityReport(
        results=tuple(results),
        visual_faces=len(visual.faces) if visual is not None else None,
        collision_faces=len(collision.faces) if collision is not None else None,
    )


def compare_runs(
    method_a: str,
    triangles_a: int,
    method_b: str,
    triangles_b: int,
    *,
    tolerance: float = TRIANGLE_REPRODUCIBILITY_RATIO,
) -> CriterionResult:
    """Q7: same method, and triangle counts within ``tolerance`` of each other.

    The larger count may exceed the smaller one by at most ``tolerance``
    (15% means 100 and 115 pass, 100 and 116 fail).
    """
    if method_a != method_b:
        return CriterionResult(
            "Q7",
            passed=False,
            applicable=True,
            detail=f"methods differ ({method_a} vs {method_b})",
        )
    if min(triangles_a, triangles_b) == 0:
        same = triangles_a == triangles_b == 0
        return CriterionResult(
            "Q7",
            passed=same,
            applicable=True,
            detail="both runs have 0 triangles" if same else "one run has 0 triangles",
        )
    ratio = abs(triangles_a - triangles_b) / min(triangles_a, triangles_b)
    passed = ratio <= tolerance + 1e-12
    return CriterionResult(
        "Q7",
        passed=passed,
        applicable=True,
        detail=f"triangle counts {triangles_a} and {triangles_b} differ by {ratio:.1%}",
    )


def _check_q1(status: str, method: str) -> CriterionResult:
    if method == "placeholder":
        return CriterionResult(
            "Q1",
            passed=False,
            applicable=True,
            detail="reconstruction method is placeholder",
        )
    if status not in {"success", "fail"}:
        return CriterionResult(
            "Q1",
            passed=False,
            applicable=True,
            detail=f"status {status or 'missing'} is not success or fail",
        )
    return CriterionResult(
        "Q1",
        passed=True,
        applicable=True,
        detail=f"status={status}, method={method}",
    )


def _skipped_success_criteria(status: str) -> list[CriterionResult]:
    detail = f"not required when status is {status or 'missing'}"
    return [
        CriterionResult(code, passed=True, applicable=False, detail=detail)
        for code in ("Q2", "Q3", "Q4", "Q5", "METERS", "ZONE")
    ]


def _check_zone(visual: trimesh.Trimesh | None) -> CriterionResult:
    if visual is None:
        return CriterionResult("ZONE", False, True, "map.glb did not load")
    width = float(visual.extents[0])
    depth = float(visual.extents[2])
    limit = DEFAULT_ZONE_SIZE_M + 1e-3
    passed = width <= limit and depth <= limit
    return CriterionResult(
        "ZONE",
        passed,
        True,
        f"footprint {width:.3f}×{depth:.3f} m (budget {DEFAULT_ZONE_SIZE_M:.1f} m)",
    )


def _check_q2(visual: trimesh.Trimesh | None, limits: QualityLimits) -> CriterionResult:
    if visual is None:
        return CriterionResult("Q2", False, True, "map.glb did not load")
    count = len(visual.faces)
    passed = count <= limits.max_visual_triangles
    return CriterionResult(
        "Q2",
        passed,
        True,
        f"visual triangles {count} (budget {limits.max_visual_triangles})",
    )


def _check_q3(
    visual: trimesh.Trimesh | None,
    collision: trimesh.Trimesh | None,
    limits: QualityLimits,
) -> CriterionResult:
    if visual is None or collision is None:
        return CriterionResult("Q3", False, True, "visual or collision mesh did not load")
    visual_faces = len(visual.faces)
    collision_faces = len(collision.faces)
    if visual_faces == 0:
        return CriterionResult("Q3", False, True, "visual mesh has no faces")
    ratio = collision_faces / visual_faces
    under_minimum = collision_faces < limits.min_collision_faces
    over_ratio = ratio > limits.max_collision_ratio + 1e-12
    passed = not under_minimum and not over_ratio
    return CriterionResult(
        "Q3",
        passed,
        True,
        (
            f"collision faces {collision_faces} "
            f"({ratio:.1%} of visual {visual_faces}; "
            f"minimum {limits.min_collision_faces}, "
            f"ratio budget {limits.max_collision_ratio:.0%})"
        ),
    )


def _check_q4(artifact_dir: Path, limits: QualityLimits) -> CriterionResult:
    map_bytes = (artifact_dir / "map.glb").stat().st_size
    collision_bytes = (artifact_dir / "collision.glb").stat().st_size
    passed = map_bytes <= limits.max_map_bytes and collision_bytes <= limits.max_collision_bytes
    return CriterionResult(
        "Q4",
        passed,
        True,
        (
            f"map.glb {map_bytes} bytes (budget {limits.max_map_bytes}), "
            f"collision.glb {collision_bytes} bytes (budget {limits.max_collision_bytes})"
        ),
    )


def _check_q5(
    visual: trimesh.Trimesh | None,
    collision: trimesh.Trimesh | None,
) -> CriterionResult:
    if visual is None or collision is None:
        missing = "map.glb" if visual is None else "collision.glb"
        return CriterionResult("Q5", False, True, f"{missing} did not load as a triangle mesh")
    return CriterionResult(
        "Q5",
        True,
        True,
        f"map.glb {len(visual.faces)} faces, collision.glb {len(collision.faces)} faces",
    )


def _check_meters(
    manifest: dict,
    visual: trimesh.Trimesh | None,
    limits: QualityLimits,
) -> CriterionResult:
    units = manifest.get("units")
    up_axis = manifest.get("up_axis")
    scale = manifest.get("geometry_scale")
    problems: list[str] = []
    if units != "meters":
        problems.append(f"units are {units!r}")
    if up_axis != "Y":
        problems.append(f"up axis is {up_axis!r}")
    if scale != 1.0:
        problems.append(f"geometry_scale is {scale!r}")
    if visual is None:
        problems.append("map.glb did not load")
    elif not _is_centered(visual, limits.centered_tolerance_m):
        problems.append(f"centroid {visual.centroid.tolist()} is not at the origin")
    if manifest.get("centered") is not True:
        problems.append("manifest centered is not true")
    if problems:
        return CriterionResult("METERS", False, True, "; ".join(problems))
    return CriterionResult("METERS", True, True, "meters, Y-up, centered, geometry_scale 1")


def _is_centered(mesh: trimesh.Trimesh, tolerance_m: float) -> bool:
    centroid = mesh.centroid
    offset = float(centroid[0] ** 2 + centroid[1] ** 2 + centroid[2] ** 2) ** 0.5
    return offset <= tolerance_m


def _load_mesh(path: Path) -> trimesh.Trimesh | None:
    if not path.is_file():
        return None
    try:
        loaded = trimesh.load(path, force="mesh")
    except Exception:
        return None
    if not isinstance(loaded, trimesh.Trimesh) or len(loaded.faces) == 0:
        return None
    return loaded


def _read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))
