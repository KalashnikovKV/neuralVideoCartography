"""Response models of the job service; the browser client generates its types from them.

Descriptions and examples only document the API: the JSON on the wire does not change.
The examples are real answers of the service (a sample capture built in the local stack).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

JobStatus = Literal["queued", "running", "success", "fail"]

METRICS_EXAMPLE = {
    "visual_triangles": 10298,
    "collision_triangles": 2557,
    "map_bytes": 211184,
    "collision_bytes": 47404,
    "zone_m": [0.8, 0.8],
    "height_m": 0.228,
    "coverage": 0.95,
    "frame_count": 48,
    "warnings": [],
}
JOB_EXAMPLE = {
    "id": "job_4fb128116144",
    "label": "S1 · Pillow on a sofa",
    "status": "success",
    "method": "metric_depth_fusion",
    "reason": None,
    "metrics": METRICS_EXAMPLE,
    "created_at": "2026-11-15T11:14:27.964910Z",
    "finished_at": "2026-11-15T11:14:38.995675Z",
}
FAILED_JOB_EXAMPLE = {
    "id": "job_6576ba86319f",
    "label": "N1 · Broken camera poses",
    "status": "fail",
    "method": None,
    "reason": "The camera poses are damaged or do not match the video. Scan the place again.",
    "metrics": None,
    "created_at": "2026-11-15T11:04:55.008526Z",
    "finished_at": "2026-11-15T11:05:14.035148Z",
}


class Metrics(BaseModel):
    """What the build produced; only a successful job has them."""

    model_config = ConfigDict(json_schema_extra={"examples": [METRICS_EXAMPLE]})

    visual_triangles: int = Field(description="Triangles of `map.glb`, at most 50 000")
    collision_triangles: int = Field(description="Triangles of `collision.glb`")
    map_bytes: int = Field(description="Size of `map.glb` in bytes, at most 25 MB")
    collision_bytes: int = Field(description="Size of `collision.glb` in bytes, at most 8 MB")
    zone_m: tuple[float, float] = Field(description="Width and depth of the map zone, meters")
    height_m: float = Field(description="Height of the geometry in the zone, meters")
    coverage: float | None = Field(
        default=None, description="Share of the recording the used frames cover, 0 to 1"
    )
    frame_count: int | None = Field(default=None, description="Video frames used for the map")
    warnings: list[str] = Field(default=[], description="Quality notes that did not fail it")


class Job(BaseModel):
    """A capture sent for building and its result."""

    model_config = ConfigDict(json_schema_extra={"examples": [JOB_EXAMPLE, FAILED_JOB_EXAMPLE]})

    id: str = Field(description="`job_` and 12 hex digits")
    label: str | None = Field(default=None, description="Name of a sample capture; else null")
    status: JobStatus = Field(
        description="`queued` → `running` → `success` or `fail`. A fail is final unless the "
        "service itself failed: then sending the same capture again queues this job again"
    )
    method: str | None = Field(default=None, description="How the geometry was reconstructed")
    reason: str | None = Field(
        default=None, description="Why it failed and what to do, for the user; null otherwise"
    )
    metrics: Metrics | None = Field(default=None, description="Present for a success")
    created_at: datetime = Field(description="When the capture was received (UTC)")
    finished_at: datetime | None = Field(
        default=None, description="When the build ended; null while queued or running"
    )


class Session(BaseModel):
    """Who the caller is."""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"kind": "device", "can_upload": True}]}
    )

    kind: Literal["device", "reference", "guest"] = Field(
        description="`device` — a phone's maps; `reference` — the team's reference workspace; "
        "`guest` — a reviewer workspace"
    )
    can_upload: bool = Field(description="Whether this caller may send captures")


class DeviceKey(BaseModel):
    """The phone's credential, shown once."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"device_key": "q8VZ3n0bA1xW7cT5mR2kLp9sYd4fHj6uEgNo-_iQtKc"}]
        }
    )

    device_key: str = Field(
        description="43 URL-safe characters; send as `Authorization: Bearer <device key>`"
    )


class Pairing(BaseModel):
    """What the login page shows: the QR code text and the code to type instead."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "qr": "nvcmaps://pair?s=Xk3vL9pQ2mN7rT1wY5zA8bC4dE6fG0hJ-u2Wq7Rs1Ke",
                    "code": "KQ7P-4XHM",
                    "expires_at": "2026-11-19T10:02:00Z",
                }
            ]
        }
    )

    qr: str = Field(description="Text of the QR code; the phone app scans it")
    code: str = Field(description="The same pairing as 8 letters and digits, to type")
    expires_at: datetime = Field(description="2 minutes after the start (UTC)")


class PairingStatus(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"status": "connected"}]})

    status: Literal["pending", "expired", "connected"] = Field(
        description="`pending` — not approved yet; `connected` — signed in; `expired` — start again"
    )


class PairingKey(BaseModel):
    """What the phone app read: the QR code text or the typed code (exactly one)."""

    model_config = ConfigDict(json_schema_extra={"examples": [{"code": "KQ7P-4XHM"}]})

    qr: str | None = Field(default=None, max_length=200, description="Text of the scanned QR code")
    code: str | None = Field(
        default=None, max_length=20, description="The typed code, with or without the dash"
    )


class PairingRequest(BaseModel):
    """The computer that waits for approval, as the phone shows it before the user agrees."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"browser": "Chrome on macOS", "requested_at": "2026-11-19T10:00:00Z"}]
        }
    )

    browser: str = Field(description="Browser and system, from its User-Agent")
    requested_at: datetime = Field(description="When the login page asked (UTC)")


class SampleCapture(BaseModel):
    """A capture recorded with the phone app that a reviewer can build in their workspace."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": 7,
                    "label": "S1 · Pillow on a sofa",
                    "note": "Recorded with the app: 30 s around an 80 × 80 cm zone with LiDAR "
                    "depth. The service builds a walkable map.",
                    "duration_sec": 30.0,
                    "depth_frames": 302,
                    "size_bytes": 95082614,
                    "job_id": None,
                }
            ]
        }
    )

    id: int = Field(description="Id for `POST /api/samples/{sample_id}/build`")
    label: str = Field(description="Short name")
    note: str | None = Field(default=None, description="What it shows and what to expect")
    duration_sec: float | None = Field(default=None, description="Length of the video, seconds")
    depth_frames: int = Field(description="LiDAR depth frames in the capture")
    size_bytes: int = Field(description="Size of the capture zip")
    # The reviewer's job built from this sample, if they started one.
    job_id: str | None = Field(
        default=None, description="The reviewer's job built from it, if they started one"
    )


class Computer(BaseModel):
    """A browser signed in to the phone's maps."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": 12,
                    "browser": "Chrome on macOS",
                    "connected_at": "2026-11-19T10:00:30Z",
                    "expires_at": "2026-11-26T10:00:30Z",
                }
            ]
        }
    )

    id: int = Field(description="Id for `DELETE /api/computers/{computer_id}`")
    browser: str | None = Field(default=None, description="Browser and system")
    connected_at: datetime = Field(description="When the phone approved it (UTC)")
    expires_at: datetime = Field(description="When its session ends by itself: after 7 days")


class RedeemLink(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"examples": [{"token": "Zr4m8QxN1vB6tY3kP0wL7cS9dF2gH5jA-_eUoIiRnTs"}]}
    )

    # Link tokens are 43 characters; anything far longer is not a token.
    token: str = Field(max_length=200, description="The token from the link `/auth/<token>`")


class BundleProblem(BaseModel):
    message: str = Field(description="What is wrong, for the user")
    missing: list[str] = Field(
        description="Missing parts: `video`, `camera poses`, `metadata`, `LiDAR depth`"
    )


class Health(BaseModel):
    """The service answers and its database is reachable."""

    model_config = ConfigDict(json_schema_extra={"examples": [{"status": "ok"}]})

    status: Literal["ok"] = Field(description="Always `ok`; any failure answers 500 instead")


class Problem(BaseModel):
    """Every error answer: what happened and what to do, for the user."""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"detail": "This map was not found."}]}
    )

    detail: str = Field(description="The message, in English")


class BundleRejected(BaseModel):
    """A capture bundle that is not a zip or lacks parts."""

    detail: BundleProblem
