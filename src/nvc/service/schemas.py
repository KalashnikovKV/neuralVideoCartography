"""Response models of the job service; the browser client generates its types from them."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

JobStatus = Literal["queued", "running", "success", "fail"]


class Metrics(BaseModel):
    visual_triangles: int
    collision_triangles: int
    map_bytes: int
    collision_bytes: int
    zone_m: tuple[float, float]
    height_m: float
    coverage: float | None = None
    frame_count: int | None = None
    warnings: list[str] = []


class Job(BaseModel):
    id: str
    label: str | None = None
    status: JobStatus
    method: str | None = None
    reason: str | None = None
    metrics: Metrics | None = None
    created_at: datetime
    finished_at: datetime | None = None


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
