"""Captures and their builds: what a phone sends, what a reviewer builds, what anyone may read.

Rules: only a phone adds captures and only a reviewer builds samples; an owner has at most
three builds queued or running; the same capture sent again returns its job, and after a
failure of the service (not of the capture) it is queued again; a job of someone else is
"not found"; a phone deletes its own maps, except one being built. An upload is written once,
on the store's volume, checked there and renamed under its key, so a broken upload is never
stored; the transactions are short: none is open while a file is received. A job is handed to
the build queue only after its row is committed, and every change of an owner's jobs tells the
job-list cache.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy.exc import IntegrityError

from nvc.checksum import SizeExceeded, sha256_stream
from nvc.service.bundle import BundleError, Contents, read_bundle
from nvc.service.cache import JobLists
from nvc.service.db import FAULT_SERVICE, OWNER_GUEST, new_job_id, now
from nvc.service.domain.access import Caller
from nvc.service.domain.errors import Invalid, NotAllowed, NotFound, NotReady, TooLarge, TooMany
from nvc.service.metrics import JOBS_DELETED, JOBS_QUEUED, QUEUE_PUBLISH_ERRORS
from nvc.service.models import Capture, JobView
from nvc.service.queue import JobQueue
from nvc.service.repositories import Jobs, Owners, UnitsOfWork
from nvc.service.repositories.retention import BeingBuilt, Retention
from nvc.service.settings import Settings
from nvc.service.storage import LocalStore

log = logging.getLogger("nvc.jobs")

MAX_ACTIVE_JOBS = 3
BUSY = "Three maps are already being built. Wait until one finishes."
NO_SUCH_FILE = "There is no such file in the package."
NO_MAP = "This map was not found."
NOT_READY = "Only a ready map has a package to download."
PHONE_UPLOADS = "Captures are added from the NVC Maps app on a phone."
REVIEWERS_ONLY = "Sample captures are available with the reviewer link."
NO_SAMPLE = "This sample capture was not found."
BEING_BUILT = "This map is being built. Delete it when the build has finished."
SUCCESS = "success"
FAIL = "fail"
PACKAGE_ZIP = "package.zip"
# Opening a job restarts its retention period; a page that polls does not write every time.
REOPENED_AFTER = timedelta(hours=1)


def too_large(max_upload_bytes: int) -> str:
    """The answer to an upload over the size limit."""
    return f"The capture file is larger than {max_upload_bytes // (1024 * 1024)} MB."


# The answer with the default limit, for the API document.
TOO_LARGE = too_large(Settings.max_upload_bytes)


@dataclass(frozen=True)
class Added:
    """The job a request led to; ``created`` is False when it already existed."""

    job: JobView
    created: bool


@dataclass(frozen=True)
class Sample:
    """A capture we recorded with the phone app, and the reviewer's job built from it."""

    capture: Capture
    job_id: str | None


@dataclass(frozen=True)
class PackageFile:
    path: Path
    media_type: str
    download_name: str | None


class _Busy(Exception):
    """The owner reached MAX_ACTIVE_JOBS while the request was being handled."""


class JobService:
    def __init__(
        self,
        units: UnitsOfWork,
        store: LocalStore,
        max_upload_bytes: int,
        queue: JobQueue,
        lists: JobLists,
    ) -> None:
        self.units = units
        self.store = store
        self.max_upload_bytes = max_upload_bytes
        self.too_large = too_large(max_upload_bytes)
        self.queue = queue
        self.lists = lists

    # --- Who may do what ----------------------------------------------------------------

    @staticmethod
    def check_uploader(who: Caller) -> None:
        if not who.can_upload:
            raise NotAllowed(PHONE_UPLOADS)

    @staticmethod
    def check_reviewer(who: Caller) -> None:
        if who.kind != OWNER_GUEST:
            raise NotAllowed(REVIEWERS_ONLY)

    # --- Reading jobs -------------------------------------------------------------------

    def list(self, owner_id: str, status: str | None) -> list[JobView]:
        with self.units.begin() as db:
            return Jobs(db).views_of(owner_id, status)

    def get(self, owner_id: str, job_id: str) -> JobView:
        """The owner's job; opening it restarts its retention period (at most once an hour)."""
        with self.units.begin() as db:
            jobs = Jobs(db)
            view = jobs.view_of(owner_id, job_id)
            if view is None:
                raise NotFound(NO_MAP)
            moment = now()
            if view.last_opened_at < moment - REOPENED_AFTER:
                jobs.opened(job_id, moment)
        return view

    def file(self, owner_id: str, job_id: str, name: str) -> PackageFile:
        """A file of the package of a successful job; a failed job has nothing to download."""
        view = self._own(owner_id, job_id)
        with self.units.begin() as db:
            found = Jobs(db).package_file(job_id, name)
        if found is None:
            raise NotFound(NO_SUCH_FILE)
        if view.status != SUCCESS:
            raise NotReady(NOT_READY)
        if found.storage_key is None:
            raise NotFound(NO_SUCH_FILE)
        download = f"{job_id}.zip" if name == PACKAGE_ZIP else None
        return PackageFile(self.store.path(found.storage_key), found.media_type, download)

    # --- Deleting a map ------------------------------------------------------------------

    def delete(self, owner_id: str, job_id: str) -> int:
        """Delete a map of this phone from the service: the job, its capture, every file.

        The database checks the owner and deletes the rows; the files go after the commit, as
        with retention, so a failure can leave a stray file but never a row without its file.
        Returns how many files were deleted.
        """
        try:
            with self.units.begin() as db:
                rows = Retention(db).delete_phone_job(owner_id, job_id)
        except BeingBuilt:
            raise NotReady(BEING_BUILT) from None
        if not rows:
            raise NotFound(NO_MAP)
        self.lists.changed(owner_id)
        for row in rows:
            self.store.delete_prefix(row.file_key)
        self.store.delete_prefix(f"packages/{job_id}")
        JOBS_DELETED.inc()
        log.info("job %s deleted by its phone with %d files", job_id, len(rows))
        return len(rows)

    def _own(self, owner_id: str, job_id: str) -> JobView:
        with self.units.begin() as db:
            view = Jobs(db).view_of(owner_id, job_id)
        if view is None:
            raise NotFound(NO_MAP)
        return view

    # --- Adding a capture ---------------------------------------------------------------

    def upload(self, owner_id: str, stream: BinaryIO, terms_version: str | None = None) -> Added:
        """Queue a capture bundle (zip) received as a stream.

        The upload is written once, on the store's volume, and renamed under its key.
        ``terms_version`` is the date of the capture terms the sender accepted; it is kept with
        a new capture (a capture sent again keeps the version it was first sent with).
        The cap of active builds is checked after the capture is known (``_add``,
        ``_queue_again``), so sending the same capture again returns its job even at the cap.
        """
        with self.store.incoming() as path:
            sha, size = self._receive(stream, path)
            contents = _check_bundle(path)
            with self.units.begin() as db:
                existing = Jobs(db).latest_with_hash(owner_id, sha)
            if existing and existing.status == FAIL and existing.fault == FAULT_SERVICE:
                # The service failed, not the capture: sending it again builds it again.
                self.store.adopt(existing.storage_key, path)
                return self._queue_again(owner_id, existing.id)
            if existing:
                with self.units.begin() as db:
                    return Added(Jobs(db).view(existing.id), created=False)
            job_id = new_job_id()
            key = f"captures/{job_id}.zip"
            self.store.adopt(key, path)
        return self._add(
            owner_id,
            job_id,
            key,
            sha,
            "upload",
            size_bytes=size,
            terms_version=terms_version,
            **contents.info,
        )

    def samples(self, owner_id: str) -> list[Sample]:
        with self.units.begin() as db:
            return [Sample(capture, job_id) for capture, job_id in Jobs(db).samples(owner_id)]

    def build_sample(self, owner_id: str, sample_id: int) -> Added:
        """Copy a sample capture into the reviewer's workspace and queue its build."""
        with self.units.begin() as db:
            jobs = Jobs(db)
            found = jobs.samples(owner_id, sample_id)
            if not found:
                raise NotFound(NO_SAMPLE)
            sample, built = found[0]
            if built is not None:
                view = jobs.view(built)
                if view.status != FAIL or view.fault != FAULT_SERVICE:
                    return Added(view, created=False)
            active = jobs.active_count(owner_id)
        if built is not None:
            # The service failed, not the sample: building it again builds it again.
            return self._queue_again(owner_id, built)
        if active >= MAX_ACTIVE_JOBS:
            raise TooMany(BUSY)
        job_id = new_job_id()
        key = f"captures/{job_id}.zip"
        self.store.copy(sample.storage_key, key)  # a link: stored objects never change
        return self._add(
            owner_id,
            job_id,
            key,
            sample.sha256,
            "sample",
            label=sample.label,
            size_bytes=sample.size_bytes,
            duration_sec=sample.duration_sec,
            video_width=sample.video_width,
            video_height=sample.video_height,
            depth_frames=sample.depth_frames,
        )

    def _receive(self, stream: BinaryIO, path: Path) -> tuple[str, int]:
        """Write the upload to disk with its SHA-256 and size, stopping at the size limit."""
        try:
            with path.open("wb") as out:
                return sha256_stream(stream, copy_to=out, max_bytes=self.max_upload_bytes)
        except SizeExceeded:
            raise TooLarge(self.too_large) from None

    def _queue_again(self, owner_id: str, job_id: str) -> Added:
        """A job the service failed goes back to the queue, under the cap of active builds like
        a new upload. When two requests send it again at once, the second finds it queued."""
        with self.units.begin() as db:
            Owners(db).lock(owner_id)
            jobs = Jobs(db)
            if jobs.active_count(owner_id) >= MAX_ACTIVE_JOBS:
                raise TooMany(BUSY)
            queued = jobs.queue_again(job_id, now())
            view = jobs.view(job_id)
        if not queued:
            return Added(view, created=False)
        self._queued(owner_id, job_id, "requeue")
        return Added(view, created=True)

    def _add(
        self, owner_id: str, job_id: str, key: str, sha: str, source: str, **capture: Any
    ) -> Added:
        """Record a stored capture and its queued job, holding the cap of active builds.

        The owner row is locked first, so two requests of one owner that arrive together
        cannot both pass the cap. The same capture added twice at once ends in a unique
        violation: the other request made the job, and this one returns it.
        """
        moment = now()
        try:
            with self.units.begin() as db:
                Owners(db).lock(owner_id)
                jobs = Jobs(db)
                if jobs.active_count(owner_id) >= MAX_ACTIVE_JOBS:
                    raise _Busy
                jobs.add(
                    job_id,
                    moment,
                    owner_id=owner_id,
                    sha256=sha,
                    storage_key=key,
                    uploaded_at=moment,
                    **capture,
                )
                view = jobs.view(job_id)
        except _Busy:
            self.store.delete_prefix(key)
            raise TooMany(BUSY) from None
        except IntegrityError:
            self.store.delete_prefix(key)
            with self.units.begin() as db:
                jobs = Jobs(db)
                existing = jobs.latest_with_hash(owner_id, sha)
                if existing is None:
                    # Not the same capture added twice: another constraint failed.
                    raise
                return Added(jobs.view(existing.id), created=False)
        self._queued(owner_id, job_id, source)
        return Added(view, created=True)

    def _queued(self, owner_id: str, job_id: str, source: str) -> None:
        """After the commit: the owner's job list changed and the job goes to the build queue.

        A failed publish does not fail the request: the job is safely queued in the database,
        and the worker publishes queued jobs without a message again.
        """
        self.lists.changed(owner_id)
        try:
            self.queue.publish(job_id)
        except Exception as exc:  # noqa: BLE001 - any broker failure, the job row is committed
            QUEUE_PUBLISH_ERRORS.inc()
            log.warning("job %s could not be published to the build queue: %s", job_id, exc)
            return
        JOBS_QUEUED.labels(source).inc()


def _check_bundle(path: Path) -> Contents:
    """A zip with every part the pipeline needs; Invalid names what is missing."""
    try:
        contents = read_bundle(path)
    except BundleError as exc:
        raise Invalid({"missing": [], "message": str(exc)}) from exc
    missing = contents.missing
    if missing:
        raise Invalid(
            {"missing": missing, "message": f"The capture is missing: {', '.join(missing)}."}
        )
    return contents
