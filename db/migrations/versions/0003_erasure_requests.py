"""Erasure requests (GDPR Art. 17) with the requester's e-mail, masked for read-only access."""

from __future__ import annotations

from alembic import op

from nvc.service.db import run_script

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

UPGRADE = r"""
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
"""

DOWNGRADE = r"""
DROP FUNCTION erase_job_data(bigint);
DROP VIEW erasure_requests_masked;
DROP FUNCTION mask_email(text);
DROP TABLE erasure_requests;
"""


def upgrade() -> None:
    run_script(op.get_bind(), UPGRADE)


def downgrade() -> None:
    run_script(op.get_bind(), DOWNGRADE)
