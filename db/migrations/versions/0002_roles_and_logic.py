"""Access rights for app_read and app_write, the job status view, status triggers, retention."""

from __future__ import annotations

from alembic import op

from nvc.service.db import run_script

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

UPGRADE = r"""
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
"""

DOWNGRADE = r"""
DROP FUNCTION purge_expired(integer);
DROP FUNCTION delete_captures(bigint[]);
DROP TRIGGER jobs_log_status ON jobs;
DROP FUNCTION jobs_log_status();
DROP TRIGGER jobs_check_status ON jobs;
DROP FUNCTION jobs_check_status();
DROP VIEW v_job_status;
REVOKE ALL ON job_statuses, failure_reasons, artifact_kinds, quality_checks, owners, captures,
    jobs, job_metrics, job_warnings, job_checks, artifacts, links, sessions, job_events
    FROM app_read, app_write;
REVOKE ALL ON SEQUENCE captures_id_seq FROM app_write;
REVOKE USAGE ON SCHEMA public FROM app_read, app_write;
GRANT USAGE ON SCHEMA public TO PUBLIC;
ALTER DEFAULT PRIVILEGES GRANT EXECUTE ON FUNCTIONS TO PUBLIC;
"""


def upgrade() -> None:
    run_script(op.get_bind(), UPGRADE)


def downgrade() -> None:
    run_script(op.get_bind(), DOWNGRADE)
