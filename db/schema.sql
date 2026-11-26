-- DDL of the NVC Maps job service database (PostgreSQL 17).
-- Generated from db/migrations by `nvc-service schema-sql`; do not edit by hand.
-- Roles are created by db/init/01-roles.sh; reference data by db/seed/reference.sql.

-- Migration 0001: Core schema: reference tables, owners, captures, build jobs and their results, links, sessions.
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

-- Migration 0002: Access rights for app_read and app_write, the job status view, status triggers, retention.
-- Roles are created outside the migrations (db/init/01-roles.sh or the hosting console):
-- app_read and app_write are group roles without login, the services log in as their members.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_read')
       OR NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_write') THEN
        RAISE EXCEPTION 'roles app_read and app_write must exist before migration 0002 (db/init/01-roles.sh)';
    END IF;
END
$$;

-- Nothing is granted by default: every new object needs an explicit grant here, and
-- tests/unit/test_database.py fails when an object is missing from the privilege matrix.
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO app_read, app_write;

GRANT SELECT ON job_statuses, failure_reasons, artifact_kinds, quality_checks TO app_read, app_write;
GRANT SELECT, INSERT, UPDATE, DELETE
    ON owners, captures, jobs, job_metrics, job_warnings, job_checks, artifacts, links, sessions
    TO app_write;
GRANT USAGE ON SEQUENCE captures_id_seq TO app_write;
GRANT SELECT ON job_events TO app_read, app_write;

-- One row per job with everything the job list and the report show.
CREATE VIEW v_job_status AS
SELECT
    j.id                           AS job_id,
    c.owner_id,
    o.kind                         AS owner_kind,
    c.label,
    j.status,
    s.title                        AS status_title,
    s.is_final,
    j.failure_code,
    r.message                      AS reason,
    r.fault,
    j.method,
    j.attempts,
    j.created_at,
    j.started_at,
    j.finished_at,
    j.last_opened_at,
    j.started_at - j.created_at    AS queue_wait,
    j.finished_at - j.started_at   AS build_time,
    m.visual_triangles,
    m.collision_triangles,
    m.map_bytes,
    m.collision_bytes,
    m.zone_x_m,
    m.zone_z_m,
    m.height_m,
    m.coverage,
    m.frame_count,
    coalesce(
        (SELECT array_agg(w.message ORDER BY w.position) FROM job_warnings w WHERE w.job_id = j.id),
        '{}'::text[]
    )                              AS warnings
FROM jobs j
JOIN captures c ON c.id = j.capture_id
JOIN owners o ON o.id = c.owner_id
JOIN job_statuses s ON s.code = j.status
LEFT JOIN failure_reasons r ON r.code = j.failure_code
LEFT JOIN job_metrics m ON m.job_id = j.id;
COMMENT ON VIEW v_job_status IS 'Job with status title, rejection message, timings, metrics and warnings: what the API returns for a job.';
GRANT SELECT ON v_job_status TO app_read, app_write;

-- A job starts as queued and moves only along queued -> running -> success | fail.
-- running -> queued returns a job left by a stopped worker; fail -> queued is allowed
-- only when the service failed, not the capture.
CREATE FUNCTION jobs_check_status() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'queued' THEN
            RAISE EXCEPTION 'job %: a new job starts as queued, not %', NEW.id, NEW.status
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
           (OLD.status = 'queued' AND NEW.status = 'running')
        OR (OLD.status = 'running' AND NEW.status IN ('queued', 'success', 'fail'))
        OR (OLD.status = 'fail' AND NEW.status = 'queued' AND EXISTS (
               SELECT 1 FROM failure_reasons r WHERE r.code = OLD.failure_code AND r.fault = 'service'))
    ) THEN
        RAISE EXCEPTION 'job %: status % cannot change to %', OLD.id, OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER jobs_check_status
    BEFORE INSERT OR UPDATE OF status ON jobs
    FOR EACH ROW EXECUTE FUNCTION jobs_check_status();

-- Every status change goes to job_events. The function runs as the schema owner, so the
-- application can read the history but cannot write or edit it.
CREATE FUNCTION jobs_log_status() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO job_events (job_id, from_status, to_status, attempt, at)
        VALUES (NEW.id, NULL, NEW.status, NEW.attempts, NEW.created_at);
        RETURN NULL;
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO job_events (job_id, from_status, to_status, attempt, at)
        VALUES (NEW.id, OLD.status, NEW.status, NEW.attempts,
                CASE NEW.status
                    WHEN 'running' THEN coalesce(NEW.started_at, now())
                    WHEN 'queued' THEN now()
                    ELSE coalesce(NEW.finished_at, now())
                END);
    END IF;
    RETURN NULL;
END
$$;
CREATE TRIGGER jobs_log_status
    AFTER INSERT OR UPDATE OF status ON jobs
    FOR EACH ROW EXECUTE FUNCTION jobs_log_status();

-- Deletes captures with their jobs and results; returns the object-store keys to delete.
-- Package files are listed from the same snapshot, before the cascade removes their rows.
CREATE FUNCTION delete_captures(capture_ids bigint[])
RETURNS TABLE (removed_capture bigint, file_key text)
LANGUAGE sql AS $$
    WITH package_files AS (
        SELECT j.capture_id, a.storage_key
        FROM artifacts a
        JOIN jobs j ON j.id = a.job_id
        WHERE j.capture_id = ANY (capture_ids)
    ), deleted AS (
        DELETE FROM captures c WHERE c.id = ANY (capture_ids) RETURNING c.id, c.storage_key
    )
    SELECT d.id, d.storage_key FROM deleted d
    UNION ALL
    SELECT p.capture_id, p.storage_key FROM package_files p
$$;
COMMENT ON FUNCTION delete_captures(bigint[]) IS 'Delete captures with their jobs, metrics and file rows; returns the object-store keys to delete.';

-- Retention (business analysis, 2.8): a phone capture is kept for retention_days after
-- its jobs were last opened. Reference captures and unfinished jobs are never removed.
CREATE FUNCTION purge_expired(retention_days integer)
RETURNS TABLE (removed_capture bigint, file_key text)
LANGUAGE plpgsql AS $$
BEGIN
    IF retention_days < 1 THEN
        RAISE EXCEPTION 'retention_days must be at least 1, got %', retention_days;
    END IF;
    RETURN QUERY
    SELECT d.removed_capture, d.file_key
    FROM delete_captures(ARRAY(
        SELECT c.id
        FROM captures c
        JOIN owners o ON o.id = c.owner_id
        WHERE o.kind = 'device'
          AND NOT EXISTS (
              SELECT 1 FROM jobs j
              WHERE j.capture_id = c.id
                AND (j.status IN ('queued', 'running')
                     OR j.last_opened_at >= now() - make_interval(days => retention_days))
          )
    )) d;
END
$$;
COMMENT ON FUNCTION purge_expired(integer) IS 'Delete phone captures whose jobs were not opened for retention_days; returns the object-store keys to delete.';

GRANT EXECUTE ON FUNCTION delete_captures(bigint[]), purge_expired(integer) TO app_write;

-- Migration 0003: Erasure requests (GDPR Art. 17) with the requester's e-mail, masked for read-only access.
-- The only personal data in the database: the e-mail a user writes from to ask for deletion.
CREATE TABLE erasure_requests (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email             text NOT NULL CHECK (
                          char_length(email) <= 254
                          AND email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'),
    job_id            text NOT NULL CHECK (job_id ~ '^job_[0-9a-f]{12}$'),
    received_at       timestamptz NOT NULL DEFAULT now(),
    done_at           timestamptz,
    captures_deleted  integer CHECK (captures_deleted >= 0),
    CONSTRAINT erasure_requests_done_has_result CHECK ((done_at IS NULL) = (captures_deleted IS NULL)),
    CONSTRAINT erasure_requests_done_after_received CHECK (done_at >= received_at)
);
CREATE INDEX erasure_requests_open_idx ON erasure_requests (received_at) WHERE done_at IS NULL;
COMMENT ON TABLE erasure_requests IS 'Requests to delete a user''s captures, received by e-mail; answered within 30 days.';
COMMENT ON COLUMN erasure_requests.id IS 'Surrogate key.';
COMMENT ON COLUMN erasure_requests.email IS 'Personal data: the address to answer. app_read sees it only masked.';
COMMENT ON COLUMN erasure_requests.job_id IS 'Job number the user gave; not a foreign key, because the job is deleted when the request is done.';
COMMENT ON COLUMN erasure_requests.received_at IS 'When the e-mail arrived; the answer is due 30 days later.';
COMMENT ON COLUMN erasure_requests.done_at IS 'When the captures were deleted.';
COMMENT ON COLUMN erasure_requests.captures_deleted IS 'How many captures the request removed; 0 when they were already gone.';
GRANT SELECT, INSERT, UPDATE ON erasure_requests TO app_write;
GRANT USAGE ON SEQUENCE erasure_requests_id_seq TO app_write;

-- kirill@example.com -> k***@e***.com
CREATE FUNCTION mask_email(email text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT left(split_part(email, '@', 1), 1) || '***@'
        || left(split_part(email, '@', 2), 1) || '***'
        || coalesce(substring(split_part(email, '@', 2) FROM '\.[^.]+$'), '')
$$;
COMMENT ON FUNCTION mask_email(text) IS 'Mask an e-mail: first letter of the name and of the domain, the top-level domain stays.';

CREATE VIEW erasure_requests_masked AS
SELECT
    id,
    mask_email(email)                   AS email,
    job_id,
    received_at,
    received_at + interval '30 days'    AS due_at,
    done_at,
    captures_deleted,
    CASE
        WHEN done_at IS NOT NULL THEN 'done'
        WHEN now() > received_at + interval '30 days' THEN 'overdue'
        ELSE 'open'
    END                                 AS state
FROM erasure_requests;
COMMENT ON VIEW erasure_requests_masked IS 'Erasure requests with masked e-mails, due dates and state: the only way app_read sees them.';

-- Carry out a request: delete the capture of the named phone job, mark the request done.
CREATE FUNCTION erase_job_data(request_id bigint)
RETURNS TABLE (removed_capture bigint, file_key text)
LANGUAGE plpgsql AS $$
DECLARE
    request erasure_requests%ROWTYPE;
    targets bigint[];
BEGIN
    SELECT * INTO request FROM erasure_requests WHERE id = request_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'erasure request % does not exist', request_id;
    END IF;
    IF request.done_at IS NOT NULL THEN
        RAISE EXCEPTION 'erasure request % was done at %', request_id, request.done_at;
    END IF;
    targets := ARRAY(
        SELECT j.capture_id
        FROM jobs j
        JOIN captures c ON c.id = j.capture_id
        JOIN owners o ON o.id = c.owner_id
        WHERE j.id = request.job_id AND o.kind = 'device'
    );
    RETURN QUERY SELECT d.removed_capture, d.file_key FROM delete_captures(targets) d;
    UPDATE erasure_requests
    SET done_at = now(), captures_deleted = cardinality(targets)
    WHERE id = request_id;
END
$$;
COMMENT ON FUNCTION erase_job_data(bigint) IS 'Carry out an erasure request; returns the object-store keys to delete.';

GRANT SELECT ON erasure_requests_masked TO app_read, app_write;
GRANT EXECUTE ON FUNCTION mask_email(text) TO app_read, app_write;
GRANT EXECUTE ON FUNCTION erase_job_data(bigint) TO app_write;

-- Migration 0004: Pairing a computer with the phone app by QR code or typed code; connected computers.
-- A computer asks to be connected: the login page shows a QR code and a typed code, the
-- phone app approves one of them, the browser that holds the third secret gets a session.
-- Only SHA-256 hashes are stored; every secret is random and lives two minutes.
CREATE TABLE pairings (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    browser_hash char(64) NOT NULL UNIQUE CHECK (browser_hash ~ '^[0-9a-f]{64}$'),
    scan_hash    char(64) NOT NULL UNIQUE CHECK (scan_hash ~ '^[0-9a-f]{64}$'),
    code_hash    char(64) NOT NULL UNIQUE CHECK (code_hash ~ '^[0-9a-f]{64}$'),
    browser      text NOT NULL CHECK (char_length(browser) BETWEEN 1 AND 80),
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    approved_by  uuid REFERENCES owners (id) ON DELETE CASCADE,
    approved_at  timestamptz,
    CONSTRAINT pairings_expire_after_creation CHECK (expires_at > created_at),
    CONSTRAINT pairings_approval_complete CHECK ((approved_by IS NULL) = (approved_at IS NULL)),
    CONSTRAINT pairings_approved_in_time CHECK (approved_at <= expires_at)
);
CREATE INDEX pairings_expires_idx ON pairings (expires_at);
CREATE INDEX pairings_approved_by_idx ON pairings (approved_by);
COMMENT ON TABLE pairings IS 'A computer waiting to be connected to a phone; deleted when the browser signs in or soon after it expires.';
COMMENT ON COLUMN pairings.id IS 'Surrogate key.';
COMMENT ON COLUMN pairings.browser_hash IS 'SHA-256 of the secret in the httpOnly cookie of the browser that asked; only that browser can take the session.';
COMMENT ON COLUMN pairings.scan_hash IS 'SHA-256 of the secret inside the QR code on the login page.';
COMMENT ON COLUMN pairings.code_hash IS 'SHA-256 of the 8-character code shown under the QR code, for typing into the app instead of scanning.';
COMMENT ON COLUMN pairings.browser IS 'Browser and system of the computer, e.g. Chrome on macOS, shown on the phone before approval.';
COMMENT ON COLUMN pairings.created_at IS 'When the login page asked.';
COMMENT ON COLUMN pairings.expires_at IS 'Two minutes later the QR code and the code stop working.';
COMMENT ON COLUMN pairings.approved_by IS 'The phone owner who approved; empty while waiting.';
COMMENT ON COLUMN pairings.approved_at IS 'When the phone approved.';

-- A connected computer is recorded as a link of kind pair: the session keeps pointing at a
-- link, and the link names the owner, as for one-time and test links.
ALTER TABLE links DROP CONSTRAINT links_kind_check;
ALTER TABLE links ADD CONSTRAINT links_kind_check CHECK (kind IN ('once', 'test', 'pair'));
COMMENT ON COLUMN links.kind IS 'once: one-time link for the service team; test: reusable link to the reference jobs; pair: a computer connected by the phone app.';

ALTER TABLE sessions ADD COLUMN id bigint GENERATED ALWAYS AS IDENTITY;
ALTER TABLE sessions ADD CONSTRAINT sessions_id_key UNIQUE (id);
ALTER TABLE sessions ADD COLUMN browser text CHECK (char_length(browser) BETWEEN 1 AND 80);
COMMENT ON COLUMN sessions.id IS 'Public number of the session, so the phone app can list and disconnect computers without seeing the cookie hash.';
COMMENT ON COLUMN sessions.browser IS 'Browser and system of the connected computer; empty for sessions opened by a link.';

GRANT SELECT, INSERT, UPDATE, DELETE ON pairings TO app_write;
GRANT USAGE ON SEQUENCE sessions_id_seq TO app_write;

-- Migration 0005: Reviewer access: the test link opens a guest workspace where sample captures are built.
-- Everyone who opens the test link gets an own guest owner. A reviewer picks one of the sample
-- captures (owned by the reference owner, recorded with the phone app); the service copies it
-- into the reviewer's workspace and builds it there, so the reviewer goes through the whole flow.
ALTER TABLE owners DROP CONSTRAINT owners_kind_check;
ALTER TABLE owners ADD CONSTRAINT owners_kind_check CHECK (kind IN ('device', 'reference', 'guest'));
COMMENT ON TABLE owners IS 'Owner of captures: a registered phone, the single owner of the sample captures, or a reviewer. No names, e-mails or accounts.';
COMMENT ON COLUMN owners.kind IS 'device: a phone; reference: the owner of the sample captures; guest: a reviewer who opened the test link (removed after 7 days).';
COMMENT ON COLUMN owners.key_hash IS 'SHA-256 of the device key (256 random bits); the key itself is never stored. Empty for the reference owner and for reviewers.';

ALTER TABLE links DROP CONSTRAINT links_kind_check;
ALTER TABLE links ADD CONSTRAINT links_kind_check CHECK (kind IN ('once', 'test', 'pair', 'guest'));
COMMENT ON TABLE links IS 'How a browser got access: one-time link of the service team, the reusable reviewer link, a computer connected by the phone app, or one reviewer workspace.';
COMMENT ON COLUMN links.kind IS 'once: one-time link for the service team; test: reusable reviewer link; pair: a computer connected by the phone app; guest: the session of one reviewer.';
COMMENT ON COLUMN links.expires_at IS 'End of a one-time link; empty for the other kinds.';

ALTER TABLE captures ADD COLUMN note text CHECK (char_length(note) BETWEEN 1 AND 200);
COMMENT ON COLUMN captures.note IS 'What a sample capture shows and what the reviewer should expect; empty for other captures.';

-- Retention now also clears reviewer workspaces: their captures with files, then the owners
-- (links and sessions go with them).
DROP FUNCTION purge_expired(integer);
CREATE FUNCTION purge_expired(retention_days integer, guest_days integer DEFAULT 7)
RETURNS TABLE (removed_capture bigint, file_key text)
LANGUAGE plpgsql AS $$
BEGIN
    IF retention_days < 1 OR guest_days < 1 THEN
        RAISE EXCEPTION 'retention must be at least 1 day, got % and %', retention_days, guest_days;
    END IF;
    RETURN QUERY
    SELECT d.removed_capture, d.file_key
    FROM delete_captures(ARRAY(
        SELECT c.id
        FROM captures c
        JOIN owners o ON o.id = c.owner_id
        WHERE (o.kind = 'device'
               AND NOT EXISTS (
                   SELECT 1 FROM jobs j
                   WHERE j.capture_id = c.id
                     AND (j.status IN ('queued', 'running')
                          OR j.last_opened_at >= now() - make_interval(days => retention_days))))
           OR (o.kind = 'guest' AND o.created_at < now() - make_interval(days => guest_days))
    )) d;
    DELETE FROM owners o
    WHERE o.kind = 'guest' AND o.created_at < now() - make_interval(days => guest_days);
END
$$;
COMMENT ON FUNCTION purge_expired(integer, integer) IS 'Delete phone captures not opened for retention_days and reviewer workspaces older than guest_days; returns the object-store keys to delete.';
GRANT EXECUTE ON FUNCTION purge_expired(integer, integer) TO app_write;

-- Migration 0006: A phone deletes one of its maps itself: the job, its capture and every file.
-- The right to erasure (GDPR Art. 17) without an e-mail: the phone app deletes a map it sent.
-- The database checks whose map it is, so the API cannot delete a job of another owner even by
-- mistake: a job of another owner, of a reviewer or of the sample set returns no rows, like a
-- job that does not exist. A job being built is refused while the worker writes its package.
CREATE FUNCTION delete_phone_job(phone uuid, job text)
RETURNS TABLE (removed_capture bigint, file_key text)
LANGUAGE plpgsql AS $$
DECLARE
    target bigint;
BEGIN
    SELECT j.capture_id INTO target
    FROM jobs j
    JOIN captures c ON c.id = j.capture_id
    JOIN owners o ON o.id = c.owner_id
    WHERE j.id = job AND c.owner_id = phone AND o.kind = 'device';
    IF NOT FOUND THEN
        RETURN;
    END IF;
    -- The worker takes a job by updating its row: with the rows locked it waits for this
    -- transaction, and a job it took first is seen here as running.
    PERFORM 1 FROM jobs WHERE capture_id = target FOR UPDATE;
    IF EXISTS (SELECT 1 FROM jobs WHERE capture_id = target AND status = 'running') THEN
        RAISE EXCEPTION 'job % is being built', job USING ERRCODE = 'object_in_use';
    END IF;
    RETURN QUERY SELECT d.removed_capture, d.file_key FROM delete_captures(ARRAY[target]) d;
END
$$;
COMMENT ON FUNCTION delete_phone_job(uuid, text) IS 'Delete a job of this phone with its capture and results; returns the object-store keys to delete, no rows when the phone has no such job.';
GRANT EXECUTE ON FUNCTION delete_phone_job(uuid, text) TO app_write;

-- Migration 0007: Which version of the capture terms the user accepted before sending a capture.
-- The phone app shows the capture terms on first launch (own place or the owner's permission,
-- no people, documents or screens in the frame) and sends the version the user accepted with
-- every capture; the web dialog does the same with its consent checkbox. The version is the date
-- of the text, so a capture shows which wording its sender agreed to.
ALTER TABLE captures ADD COLUMN terms_version text
    CHECK (terms_version ~ '^\d{4}-\d{2}-\d{2}$');
COMMENT ON COLUMN captures.terms_version IS 'Date of the capture terms the sender accepted (YYYY-MM-DD); empty for sample captures and captures sent before the terms were asked.';
