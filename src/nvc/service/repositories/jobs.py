"""Captures and their build jobs: what the API shows, the worker builds and the CLI adds."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, insert, or_, select, update
from sqlalchemy.orm import Session, aliased

from nvc.service.db import ACTIVE_STATUSES, OWNER_REFERENCE
from nvc.service.models import (
    Artifact,
    ArtifactKind,
    Capture,
    FailureReason,
    Job,
    JobCheck,
    JobMetric,
    JobView,
    JobWarning,
    Owner,
)

QUEUED = "queued"
RUNNING = "running"
FAIL = "fail"


class Jobs:
    def __init__(self, db: Session) -> None:
        self.db = db

    # --- What the API shows -----------------------------------------------------------

    def view(self, job_id: str) -> JobView:
        return self.db.scalars(select(JobView).where(JobView.job_id == job_id)).one()

    def view_of(self, owner_id: str, job_id: str) -> JobView | None:
        """The job if it belongs to the owner; a job of someone else is simply not found."""
        return self.db.scalars(
            select(JobView).where(JobView.job_id == job_id, JobView.owner_id == owner_id)
        ).first()

    def views_of(self, owner_id: str, status: str | None = None) -> list[JobView]:
        """Jobs of the owner, newest first."""
        query = select(JobView).where(JobView.owner_id == owner_id)
        if status:
            query = query.where(JobView.status == status)
        return list(self.db.scalars(query.order_by(JobView.created_at.desc())).all())

    def opened(self, job_id: str, moment: datetime) -> None:
        """Retention counts from the last time the owner looked at a job."""
        self.db.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(last_opened_at=moment)
            .execution_options(synchronize_session=False)
        )

    def package_file(self, job_id: str, name: str) -> Any:
        """media_type and storage_key of a package file; storage_key is None if the job has
        none of that kind, and the whole row is None if there is no such kind at all."""
        return self.db.execute(
            select(ArtifactKind.media_type, Artifact.storage_key)
            .select_from(ArtifactKind)
            .outerjoin(
                Artifact,
                and_(Artifact.kind == ArtifactKind.name, Artifact.job_id == job_id),
            )
            .where(ArtifactKind.name == name)
        ).first()

    # --- Adding captures --------------------------------------------------------------

    def active_count(self, owner_id: str) -> int:
        """Jobs of the owner that are queued or being built."""
        return (
            self.db.scalar(
                select(func.count())
                .select_from(Job)
                .join(Capture, Job.capture_id == Capture.id)
                .where(Capture.owner_id == owner_id, Job.status.in_(ACTIVE_STATUSES))
            )
            or 0
        )

    def latest_with_hash(self, owner_id: str, sha: str) -> Any:
        """id, status, fault and storage_key of the newest job of the owner's capture with
        that hash; fault says whose failure it was (the capture's or the service's)."""
        return self.db.execute(
            select(Job.id, Job.status, FailureReason.fault, Capture.storage_key)
            .select_from(Capture)
            .join(Job, Job.capture_id == Capture.id)
            .outerjoin(FailureReason, FailureReason.code == Job.failure_code)
            .where(Capture.owner_id == owner_id, Capture.sha256 == sha)
            .order_by(Job.created_at.desc())
            .limit(1)
        ).first()

    def has_capture(self, owner_id: str, sha: str) -> bool:
        found = self.db.scalar(
            select(Capture.id).where(Capture.owner_id == owner_id, Capture.sha256 == sha)
        )
        return found is not None

    def add(self, job_id: str, moment: datetime, **capture: Any) -> None:
        """A capture and its queued job."""
        stored = Capture(**capture)
        self.db.add(stored)
        self.db.flush()
        self.db.add(
            Job(
                id=job_id,
                capture_id=stored.id,
                status=QUEUED,
                created_at=moment,
                last_opened_at=moment,
            )
        )
        self.db.flush()

    def queue_again(self, job_id: str, moment: datetime) -> bool:
        """A failed job goes back to the queue as if it were new; False if it is not failed
        (another request queued it again first)."""
        result = self.db.execute(
            update(Job)
            .where(Job.id == job_id, Job.status == FAIL)
            .values(
                status=QUEUED,
                attempts=0,
                method=None,
                failure_code=None,
                detail=None,
                started_at=None,
                finished_at=None,
                last_opened_at=moment,
            )
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount) == 1  # type: ignore[attr-defined]

    def samples(self, owner_id: str, sample_id: int | None = None) -> list[Any]:
        """Sample captures with the owner's latest job built from each (or None):
        rows of (Capture, job_id)."""
        mine = aliased(Capture)
        built = (
            select(Job.id)
            .select_from(Job)
            .join(mine, Job.capture_id == mine.id)
            .where(mine.owner_id == owner_id, mine.sha256 == Capture.sha256)
            .order_by(Job.created_at.desc())
            .limit(1)
            .correlate(Capture)
            .scalar_subquery()
        )
        query = (
            select(Capture, built.label("job_id"))
            .select_from(Capture)
            .join(Owner, Owner.id == Capture.owner_id)
            .where(Owner.kind == OWNER_REFERENCE)
            .order_by(Capture.uploaded_at, Capture.id)
        )
        if sample_id is not None:
            query = query.where(Capture.id == sample_id)
        return list(self.db.execute(query).all())

    # --- What the worker does -----------------------------------------------------------

    def status_of(self, job_id: str) -> str | None:
        return self.db.scalar(select(Job.status).where(Job.id == job_id))

    def queued_ids(self) -> list[str]:
        """Jobs waiting to be built, oldest first."""
        return list(
            self.db.scalars(select(Job.id).where(Job.status == QUEUED).order_by(Job.created_at))
        )

    def claim(
        self,
        job_id: str,
        moment: datetime,
        *,
        retry: bool,
        stale_before: datetime,
        max_attempts: int,
    ) -> str | None:
        """Mark the job as running if it is queued, or, when ``retry`` (the broker gave it again
        after a worker died), still marked running since before ``stale_before``: a job a live
        worker is building is never taken. Returns the owner of the claimed job; None if it is
        not there to build: done, being built, out of attempts, or deleted."""
        waiting = Job.status == QUEUED
        if retry:
            waiting = or_(waiting, and_(Job.status == RUNNING, Job.started_at < stale_before))
        return self.db.execute(
            update(Job)
            .where(Job.id == job_id, waiting, Job.attempts < max_attempts)
            .values(status=RUNNING, started_at=moment, attempts=Job.attempts + 1)
            .returning(_owner_of_job())
            .execution_options(synchronize_session=False)
        ).scalar()

    def abandon(
        self,
        job_id: str,
        moment: datetime,
        *,
        stale_before: datetime,
        failure_code: str,
        detail: str,
    ) -> str | None:
        """Fail a job still marked running since before ``stale_before`` whose workers died on
        it; returns its owner, or None if there is no such job."""
        return self.db.execute(
            update(Job)
            .where(Job.id == job_id, Job.status == RUNNING, Job.started_at < stale_before)
            .values(status=FAIL, failure_code=failure_code, detail=detail, finished_at=moment)
            .returning(_owner_of_job())
            .execution_options(synchronize_session=False)
        ).scalar()

    def requeue_stale(
        self,
        started_before: datetime,
        moment: datetime,
        *,
        max_attempts: int,
        failure_code: str,
        detail: str,
    ) -> tuple[int, int]:
        """Jobs left running by a dead worker go back to the queue, or fail after
        ``max_attempts``; returns how many were queued again and how many failed."""
        stale = and_(Job.status == RUNNING, Job.started_at < started_before)
        failed = self.db.execute(
            update(Job)
            .where(stale, Job.attempts >= max_attempts)
            .values(status=FAIL, failure_code=failure_code, detail=detail, finished_at=moment)
            .execution_options(synchronize_session=False)
        )
        requeued = self.db.execute(
            update(Job)
            .where(stale, Job.attempts < max_attempts)
            .values(status=QUEUED, started_at=None)
            .execution_options(synchronize_session=False)
        )
        return int(requeued.rowcount), int(failed.rowcount)  # type: ignore[attr-defined]

    def capture_key(self, job_id: str) -> str:
        return self.db.scalars(
            select(Capture.storage_key)
            .select_from(Job)
            .join(Capture, Job.capture_id == Capture.id)
            .where(Job.id == job_id)
        ).one()

    def artifact_kinds(self) -> set[str]:
        return set(self.db.scalars(select(ArtifactKind.name)))

    def finish(self, job_id: str, moment: datetime, **values: Any) -> None:
        self.db.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(finished_at=moment, **values)
            .execution_options(synchronize_session=False)
        )

    def add_checks(self, rows: list[dict[str, Any]]) -> None:
        if rows:
            self.db.execute(insert(JobCheck), rows)

    def add_result(
        self,
        job_id: str,
        metrics: dict[str, Any],
        warnings: list[str],
        artifacts: list[dict[str, Any]],
    ) -> None:
        """Metrics, warnings and package files of a successful build."""
        self.db.execute(insert(JobMetric).values(job_id=job_id, **metrics))
        if warnings:
            self.db.execute(
                insert(JobWarning),
                [
                    {"job_id": job_id, "position": index, "message": text}
                    for index, text in enumerate(warnings)
                ],
            )
        self.db.execute(insert(Artifact), artifacts)


def _owner_of_job() -> Any:
    """The owner of the job a statement on ``jobs`` touches, to return with it."""
    return select(Capture.owner_id).where(Capture.id == Job.capture_id).scalar_subquery()
