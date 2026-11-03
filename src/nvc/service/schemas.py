"""Response models of the job service; the browser client generates its types from them.

Annotations stay ``Optional[...]``: pydantic evaluates them at runtime on Python 3.9.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel

JobStatus = Literal["queued", "running", "success", "fail"]


class Metrics(BaseModel):
    visual_triangles: int
    collision_triangles: int
    map_bytes: int
    collision_bytes: int
    zone_m: tuple[float, float]
    height_m: float
    coverage: Optional[float] = None
    frame_count: Optional[int] = None
    warnings: list[str] = []


class Job(BaseModel):
    id: str
    label: Optional[str] = None
    status: JobStatus
    method: Optional[str] = None
    reason: Optional[str] = None
    metrics: Optional[Metrics] = None
    created_at: datetime
    finished_at: Optional[datetime] = None


class Session(BaseModel):
    kind: Literal["device", "reference"]
    can_upload: bool


class DeviceKey(BaseModel):
    device_key: str


class LoginLink(BaseModel):
    url: str


class RedeemLink(BaseModel):
    token: str


class BundleProblem(BaseModel):
    message: str
    missing: list[str]


class Problem(BaseModel):
    detail: str


class BundleRejected(BaseModel):
    detail: BundleProblem
