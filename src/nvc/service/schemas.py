"""Response models of the job service; the browser client generates its types from them."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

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
    kind: Literal["device", "reference", "guest"]
    can_upload: bool


class DeviceKey(BaseModel):
    device_key: str


class Pairing(BaseModel):
    """What the login page shows: the QR code text and the code to type instead."""

    qr: str
    code: str
    expires_at: datetime


class PairingStatus(BaseModel):
    status: Literal["pending", "expired", "connected"]


class PairingKey(BaseModel):
    """What the phone app read: the QR code text or the typed code (exactly one)."""

    qr: str | None = Field(default=None, max_length=200)
    code: str | None = Field(default=None, max_length=20)


class PairingRequest(BaseModel):
    """The computer that waits for approval, as the phone shows it before the user agrees."""

    browser: str
    requested_at: datetime


class SampleCapture(BaseModel):
    """A capture recorded with the phone app that a reviewer can build in their workspace."""

    id: int
    label: str
    note: str | None = None
    duration_sec: float | None = None
    depth_frames: int
    size_bytes: int
    # The reviewer's job built from this sample, if they started one.
    job_id: str | None = None


class Computer(BaseModel):
    id: int
    browser: str | None = None
    connected_at: datetime
    expires_at: datetime


class RedeemLink(BaseModel):
    # Link tokens are 43 characters; anything far longer is not a token.
    token: str = Field(max_length=200)


class BundleProblem(BaseModel):
    message: str
    missing: list[str]


class Problem(BaseModel):
    detail: str


class BundleRejected(BaseModel):
    detail: BundleProblem
