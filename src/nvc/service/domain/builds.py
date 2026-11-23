"""How a build ends: the rules applied to what the build process left behind.

A rejected capture ends as ``fail`` with the reason code its ``CaptureError`` carries
(``failure_reasons`` holds the one-phrase message, so the phone, the browser and the reports show
the same text); a build that ran out of time fails with ``timeout``; anything else is the
service's fault (``service_error``), and sending the same capture again builds it again. A
package whose report failed is ``not_walkable``; one that misses the quality budgets is
``over_budget``: it is never handed out as a map. A job that took the worker down
``MAX_ATTEMPTS`` times is failed instead of being tried forever.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from nvc.errors import CAPTURE_CODES

if TYPE_CHECKING:
    from nvc.quality import QualityReport

SUCCESS = "success"
FAIL = "fail"

MAX_ATTEMPTS = 2
ABANDONED = "worker stopped during the build twice"

SERVICE_ERROR = "service_error"
TIMEOUT = "timeout"
NOT_WALKABLE = "not_walkable"
OVER_BUDGET = "over_budget"
# What the build process reports instead of an exception class.
CRASH = "crash"
MAX_DETAIL = 2000


@dataclass(frozen=True)
class BuildOutcome:
    """What the build process reported. ``error`` is the exception class, ``timeout`` or
    ``crash``, None on success; ``code`` is the reason of a capture the pipeline rejected."""

    error: str | None = None
    message: str = ""
    code: str | None = None


@dataclass(frozen=True)
class Finished:
    """How a job ended: its status and, for a failure, the reason code."""

    status: str
    failure_code: str | None = None


def capture_rejected(outcome: BuildOutcome) -> bool:
    """The pipeline refused the capture itself: a new capture is needed, the service is fine."""
    return outcome.code in CAPTURE_CODES


def reason(outcome: BuildOutcome) -> str:
    """The failure code of a build that did not produce a package."""
    if outcome.error == TIMEOUT:
        return TIMEOUT
    if outcome.code is not None and capture_rejected(outcome):
        return outcome.code
    return SERVICE_ERROR


def detail(text: str) -> str:
    """The technical detail kept with a failure, cut to what the column is meant to hold."""
    return text[:MAX_DETAIL]


def not_walkable(report: dict[str, Any]) -> str | None:
    """The detail of a package whose own report says it failed; None if it did not."""
    if report.get("status") != FAIL:
        return None
    return "; ".join(report.get("errors", [])) or "report status is fail"


def over_budget(quality: QualityReport) -> str | None:
    """The detail of a package that misses a quality budget; None if every check passed."""
    if quality.ok:
        return None
    return "; ".join(f"{item.code}: {item.detail}" for item in quality.failures())


def metrics(
    report: dict[str, Any],
    bounds: dict[str, Any],
    quality: QualityReport,
    *,
    map_bytes: int,
    collision_bytes: int,
) -> tuple[dict[str, Any], list[str]]:
    """The ``job_metrics`` row of a successful package and its report warnings.

    The triangle counts are those of the meshes the quality checks loaded.
    """
    if quality.visual_faces is None or quality.collision_faces is None:
        raise ValueError("the quality checks did not load the meshes of a successful package")
    size = [hi - lo for lo, hi in zip(bounds["min"], bounds["max"])]
    coverage = report.get("coverage")
    row = {
        "visual_triangles": quality.visual_faces,
        "collision_triangles": quality.collision_faces,
        "map_bytes": map_bytes,
        "collision_bytes": collision_bytes,
        "zone_x_m": round(size[0], 3),
        "zone_z_m": round(size[2], 3),
        "height_m": round(size[1], 3),
        "coverage": round(coverage, 3) if coverage is not None else None,
        "frame_count": report.get("frame_count"),
    }
    return row, [str(text) for text in report.get("warnings", []) if text]
