"""Core schema: reference tables, owners, captures, build jobs and their results, links, sessions."""

from __future__ import annotations

from alembic import op

from nvc.service.db import run_script

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

UPGRADE = r"""
-- Reference tables. Their rows are fixed data: db/seed/reference.sql fills them.

CREATE TABLE job_statuses (
    code      text PRIMARY KEY CHECK (code ~ '^[a-z]+$'),
    title     text NOT NULL CHECK (title <> ''),
    is_final  boolean NOT NULL
);
COMMENT ON TABLE job_statuses IS 'Reference: the states of a build job.';
COMMENT ON COLUMN job_statuses.code IS 'Status code stored in jobs.status: queued, running, success, fail.';
COMMENT ON COLUMN job_statuses.title IS 'Status as the user sees it.';
COMMENT ON COLUMN job_statuses.is_final IS 'True when the job will not change any more by itself.';

CREATE TABLE failure_reasons (
    code     text PRIMARY KEY CHECK (code ~ '^[a-z_]+$'),
    message  text NOT NULL CHECK (char_length(message) BETWEEN 1 AND 120),
    fault    text NOT NULL CHECK (fault IN ('capture', 'service'))
);
COMMENT ON TABLE failure_reasons IS 'Reference: why a build was rejected, with the one-phrase message shown to the user.';
COMMENT ON COLUMN failure_reasons.code IS 'Reason code stored in jobs.failure_code.';
COMMENT ON COLUMN failure_reasons.message IS 'One phrase for the user that names the next step; at most 120 characters.';
COMMENT ON COLUMN failure_reasons.fault IS 'capture: a new capture is needed; service: sending the same capture again builds it again.';

CREATE TABLE artifact_kinds (
    name         text PRIMARY KEY CHECK (name ~ '^[a-z_]+\.[a-z]+$'),
    media_type   text NOT NULL CHECK (media_type ~ '^[a-z]+/[a-z0-9.+-]+$'),
    in_package   boolean NOT NULL,
    description  text NOT NULL CHECK (description <> '')
);
COMMENT ON TABLE artifact_kinds IS 'Reference: the files a successful build produces.';
COMMENT ON COLUMN artifact_kinds.name IS 'File name inside the job folder of the object store.';
COMMENT ON COLUMN artifact_kinds.media_type IS 'Content type the API sends with the file.';
COMMENT ON COLUMN artifact_kinds.in_package IS 'True for the five files of the map package that goes into a game engine.';
COMMENT ON COLUMN artifact_kinds.description IS 'What the file is for.';

CREATE TABLE quality_checks (
    code   text PRIMARY KEY CHECK (code ~ '^[A-Z0-9]+$'),
    title  text NOT NULL CHECK (title <> ''),
    rule   text NOT NULL CHECK (rule <> '')
);
COMMENT ON TABLE quality_checks IS 'Reference: acceptance checks of a map package (technical specification, section 7).';
COMMENT ON COLUMN quality_checks.code IS 'Check code used by the pipeline: Q1-Q5, METERS, ZONE.';
COMMENT ON COLUMN quality_checks.title IS 'Short name of the check.';
COMMENT ON COLUMN quality_checks.rule IS 'The threshold or condition the package must meet.';

-- Who uploads: a phone with a device key, or the service team's reference owner.

CREATE TABLE owners (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind        text NOT NULL CHECK (kind IN ('device', 'reference')),
    key_hash    char(64) UNIQUE CHECK (key_hash ~ '^[0-9a-f]{64}$'),
    created_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT owners_device_has_key CHECK ((kind = 'device') = (key_hash IS NOT NULL))
);
CREATE UNIQUE INDEX owners_single_reference ON owners (kind) WHERE kind = 'reference';
COMMENT ON TABLE owners IS 'Owner of captures: a registered phone or the single reference owner. No names, e-mails or accounts.';
COMMENT ON COLUMN owners.id IS 'Pseudonymous owner identifier.';
COMMENT ON COLUMN owners.kind IS 'device: a phone; reference: the owner of the reference captures shown by the test link.';
COMMENT ON COLUMN owners.key_hash IS 'SHA-256 of the device key (256 random bits); the key itself is never stored. Empty for the reference owner.';
COMMENT ON COLUMN owners.created_at IS 'When the phone registered.';

CREATE TABLE captures (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner_id      uuid NOT NULL REFERENCES owners (id) ON DELETE CASCADE,
    sha256        char(64) NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    label         text CHECK (char_length(label) BETWEEN 1 AND 32),
    size_bytes    bigint NOT NULL CHECK (size_bytes > 0),
    duration_sec  numeric(6, 2) CHECK (duration_sec > 0),
    video_width   integer CHECK (video_width > 0),
    video_height  integer CHECK (video_height > 0),
    depth_frames  integer NOT NULL CHECK (depth_frames >= 0),
    storage_key   text NOT NULL UNIQUE CHECK (storage_key ~ '^captures/'),
    uploaded_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT captures_owner_sha256_key UNIQUE (owner_id, sha256)
);
COMMENT ON TABLE captures IS 'An uploaded capture bundle (zip): video, camera poses, metadata and LiDAR depth frames.';
COMMENT ON COLUMN captures.id IS 'Surrogate key.';
COMMENT ON COLUMN captures.owner_id IS 'Who uploaded the capture.';
COMMENT ON COLUMN captures.sha256 IS 'SHA-256 of the zip; the same zip from the same owner is the same capture.';
COMMENT ON COLUMN captures.label IS 'Name of a reference capture (S1, S2, N1, N2); empty for phone captures.';
COMMENT ON COLUMN captures.size_bytes IS 'Size of the zip; the API accepts at most 400 MB.';
COMMENT ON COLUMN captures.duration_sec IS 'Video length from metadata.json; empty when the bundle does not state it.';
COMMENT ON COLUMN captures.video_width IS 'Video width in pixels from metadata.json; empty when not stated.';
COMMENT ON COLUMN captures.video_height IS 'Video height in pixels from metadata.json; empty when not stated.';
COMMENT ON COLUMN captures.depth_frames IS 'Number of LiDAR depth files in the bundle.';
COMMENT ON COLUMN captures.storage_key IS 'Key of the zip in the object store.';
COMMENT ON COLUMN captures.uploaded_at IS 'When the capture was received.';

-- Builds of a capture and what they produced.

CREATE TABLE jobs (
    id              text PRIMARY KEY CHECK (id ~ '^job_[0-9a-f]{12}$'),
    capture_id      bigint NOT NULL REFERENCES captures (id) ON DELETE CASCADE,
    status          text NOT NULL DEFAULT 'queued' REFERENCES job_statuses (code),
    failure_code    text REFERENCES failure_reasons (code),
    detail          text CHECK (char_length(detail) <= 2000),
    method          text CHECK (method ~ '^[a-z0-9_]+$'),
    attempts        smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 10),
    created_at      timestamptz NOT NULL DEFAULT now(),
    started_at      timestamptz,
    finished_at     timestamptz,
    last_opened_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT jobs_failure_iff_fail CHECK ((status = 'fail') = (failure_code IS NOT NULL)),
    CONSTRAINT jobs_finished_iff_final CHECK ((status IN ('success', 'fail')) = (finished_at IS NOT NULL)),
    CONSTRAINT jobs_running_has_start CHECK (status <> 'running' OR started_at IS NOT NULL),
    CONSTRAINT jobs_finish_after_start CHECK (finished_at >= started_at)
);
CREATE INDEX jobs_capture_idx ON jobs (capture_id, created_at DESC);
CREATE UNIQUE INDEX jobs_one_active_per_capture ON jobs (capture_id) WHERE status IN ('queued', 'running');
CREATE INDEX jobs_queue_idx ON jobs (created_at) WHERE status = 'queued';
CREATE INDEX jobs_last_opened_idx ON jobs (last_opened_at);
COMMENT ON TABLE jobs IS 'One build of a capture into a map package.';
COMMENT ON COLUMN jobs.id IS 'Public job number shown to the user and used in URLs.';
COMMENT ON COLUMN jobs.capture_id IS 'The capture being built.';
COMMENT ON COLUMN jobs.status IS 'Current state; only the transitions allowed by the jobs_check_status trigger.';
COMMENT ON COLUMN jobs.failure_code IS 'Why the build was rejected; set exactly when status is fail.';
COMMENT ON COLUMN jobs.detail IS 'Technical detail of a rejection for the service team; never shown to the user.';
COMMENT ON COLUMN jobs.method IS 'Reconstruction method from the manifest, e.g. metric_depth_fusion.';
COMMENT ON COLUMN jobs.attempts IS 'How many times a worker has taken the job; a job that stopped a worker twice fails.';
COMMENT ON COLUMN jobs.created_at IS 'When the job was queued.';
COMMENT ON COLUMN jobs.started_at IS 'When a worker took the job.';
COMMENT ON COLUMN jobs.finished_at IS 'When the job reached success or fail.';
COMMENT ON COLUMN jobs.last_opened_at IS 'Last time the owner opened the job; captures are deleted 90 days after it.';

CREATE TABLE job_metrics (
    job_id               text PRIMARY KEY REFERENCES jobs (id) ON DELETE CASCADE,
    visual_triangles     integer NOT NULL CHECK (visual_triangles > 0),
    collision_triangles  integer NOT NULL CHECK (collision_triangles > 0),
    map_bytes            bigint NOT NULL CHECK (map_bytes > 0),
    collision_bytes      bigint NOT NULL CHECK (collision_bytes > 0),
    zone_x_m             numeric(6, 3) NOT NULL CHECK (zone_x_m > 0),
    zone_z_m             numeric(6, 3) NOT NULL CHECK (zone_z_m > 0),
    height_m             numeric(6, 3) NOT NULL CHECK (height_m >= 0),
    coverage             numeric(4, 3) CHECK (coverage BETWEEN 0 AND 1),
    frame_count          integer CHECK (frame_count > 0),
    CONSTRAINT job_metrics_collision_within_visual CHECK (collision_triangles <= visual_triangles)
);
COMMENT ON TABLE job_metrics IS 'Measurements of a successful map package (one row per successful job).';
COMMENT ON COLUMN job_metrics.job_id IS 'The successful job.';
COMMENT ON COLUMN job_metrics.visual_triangles IS 'Triangles in map.glb; the budget is 50 000.';
COMMENT ON COLUMN job_metrics.collision_triangles IS 'Triangles in collision.glb; at least 100 and at most 25% of the visual mesh.';
COMMENT ON COLUMN job_metrics.map_bytes IS 'Size of map.glb; the budget is 25 MB.';
COMMENT ON COLUMN job_metrics.collision_bytes IS 'Size of collision.glb; the budget is 8 MB.';
COMMENT ON COLUMN job_metrics.zone_x_m IS 'Map width along X in sensor meters.';
COMMENT ON COLUMN job_metrics.zone_z_m IS 'Map depth along Z in sensor meters.';
COMMENT ON COLUMN job_metrics.height_m IS 'Map height along Y (up) in sensor meters.';
COMMENT ON COLUMN job_metrics.coverage IS 'Share of the zone covered by the surface, 0 to 1; empty when the report does not state it.';
COMMENT ON COLUMN job_metrics.frame_count IS 'Video frames used by the build; empty when the report does not state it.';

CREATE TABLE job_warnings (
    job_id    text NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    position  smallint NOT NULL CHECK (position >= 0),
    message   text NOT NULL CHECK (message <> ''),
    PRIMARY KEY (job_id, position)
);
COMMENT ON TABLE job_warnings IS 'Warnings from the build report of a successful job, in report order.';
COMMENT ON COLUMN job_warnings.job_id IS 'The job.';
COMMENT ON COLUMN job_warnings.position IS 'Order of the warning in report.json, from 0.';
COMMENT ON COLUMN job_warnings.message IS 'Warning text.';

CREATE TABLE job_checks (
    job_id      text NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    check_code  text NOT NULL REFERENCES quality_checks (code),
    passed      boolean NOT NULL,
    detail      text NOT NULL,
    PRIMARY KEY (job_id, check_code)
);
CREATE INDEX job_checks_check_idx ON job_checks (check_code, passed);
COMMENT ON TABLE job_checks IS 'Result of each acceptance check for a job whose package was checked (many-to-many: jobs and quality_checks).';
COMMENT ON COLUMN job_checks.job_id IS 'The job.';
COMMENT ON COLUMN job_checks.check_code IS 'The check.';
COMMENT ON COLUMN job_checks.passed IS 'True when the package met the rule.';
COMMENT ON COLUMN job_checks.detail IS 'Measured value or reason, as written by the pipeline.';

CREATE TABLE artifacts (
    job_id       text NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    kind         text NOT NULL REFERENCES artifact_kinds (name),
    storage_key  text NOT NULL UNIQUE CHECK (storage_key ~ '^packages/'),
    size_bytes   bigint NOT NULL CHECK (size_bytes > 0),
    sha256       char(64) NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (job_id, kind)
);
COMMENT ON TABLE artifacts IS 'Files of a successful job in the object store.';
COMMENT ON COLUMN artifacts.job_id IS 'The job that produced the file.';
COMMENT ON COLUMN artifacts.kind IS 'Which file it is.';
COMMENT ON COLUMN artifacts.storage_key IS 'Key of the file in the object store.';
COMMENT ON COLUMN artifacts.size_bytes IS 'File size.';
COMMENT ON COLUMN artifacts.sha256 IS 'SHA-256 of the file, to check a download.';
COMMENT ON COLUMN artifacts.created_at IS 'When the file was stored.';

CREATE TABLE job_events (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id       text NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    from_status  text REFERENCES job_statuses (code),
    to_status    text NOT NULL REFERENCES job_statuses (code),
    attempt      smallint NOT NULL CHECK (attempt >= 0),
    at           timestamptz NOT NULL
);
CREATE INDEX job_events_job_idx ON job_events (job_id, at);
COMMENT ON TABLE job_events IS 'History of job status changes, written only by the jobs_log_status trigger.';
COMMENT ON COLUMN job_events.id IS 'Surrogate key.';
COMMENT ON COLUMN job_events.job_id IS 'The job.';
COMMENT ON COLUMN job_events.from_status IS 'Status before the change; empty when the job was created.';
COMMENT ON COLUMN job_events.to_status IS 'Status after the change.';
COMMENT ON COLUMN job_events.attempt IS 'jobs.attempts at the moment of the change.';
COMMENT ON COLUMN job_events.at IS 'When the change happened.';

-- Browser access without accounts: one-time links from the phone and the test link.

CREATE TABLE links (
    token_hash  char(64) PRIMARY KEY CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    owner_id    uuid NOT NULL REFERENCES owners (id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('once', 'test')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz,
    used_at     timestamptz,
    revoked_at  timestamptz,
    CONSTRAINT links_once_expires CHECK ((kind = 'once') = (expires_at IS NOT NULL)),
    CONSTRAINT links_only_once_is_used CHECK (used_at IS NULL OR kind = 'once'),
    CONSTRAINT links_expire_after_creation CHECK (expires_at > created_at)
);
CREATE INDEX links_owner_idx ON links (owner_id);
CREATE UNIQUE INDEX links_single_active_test ON links (kind) WHERE kind = 'test' AND revoked_at IS NULL;
COMMENT ON TABLE links IS 'Browser sign-in links: one-time links issued by a phone and the reusable test link.';
COMMENT ON COLUMN links.token_hash IS 'SHA-256 of the link token (256 random bits); the token itself is never stored.';
COMMENT ON COLUMN links.owner_id IS 'Whose jobs the link opens.';
COMMENT ON COLUMN links.kind IS 'once: works once, for 10 minutes; test: reusable, shows only the reference jobs.';
COMMENT ON COLUMN links.created_at IS 'When the link was issued.';
COMMENT ON COLUMN links.expires_at IS 'End of a one-time link; empty for the test link.';
COMMENT ON COLUMN links.used_at IS 'When a one-time link was used.';
COMMENT ON COLUMN links.revoked_at IS 'When the test link was replaced by a new one.';

CREATE TABLE sessions (
    token_hash  char(64) PRIMARY KEY CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    link_hash   char(64) NOT NULL REFERENCES links (token_hash) ON DELETE CASCADE,
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL,
    CONSTRAINT sessions_expire_after_creation CHECK (expires_at > created_at)
);
CREATE INDEX sessions_link_idx ON sessions (link_hash);
COMMENT ON TABLE sessions IS 'Browser sessions opened by a link; the owner is the owner of the link.';
COMMENT ON COLUMN sessions.token_hash IS 'SHA-256 of the session cookie; the cookie itself is never stored.';
COMMENT ON COLUMN sessions.link_hash IS 'The link that opened the session; replacing the test link ends its sessions.';
COMMENT ON COLUMN sessions.created_at IS 'When the session was opened.';
COMMENT ON COLUMN sessions.expires_at IS 'End of the session, 7 days after opening.';
"""

DOWNGRADE = r"""
DROP TABLE sessions, links, job_events, artifacts, job_checks, job_warnings, job_metrics, jobs,
    captures, owners, quality_checks, artifact_kinds, failure_reasons, job_statuses;
"""


def upgrade() -> None:
    run_script(op.get_bind(), UPGRADE)


def downgrade() -> None:
    run_script(op.get_bind(), DOWNGRADE)
