from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class ReportStatus(StrEnum):
    SUCCESS = "success"
    WARNING = "warning"
    FAIL = "fail"


class BuildReport(BaseModel):
    """Quality and status report written to report.json."""

    status: ReportStatus
    coverage: float = Field(ge=0.0, le=1.0)
    frame_count: int = Field(ge=0)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    similarity_hint: float | None = Field(default=None, ge=0.0, le=1.0)
