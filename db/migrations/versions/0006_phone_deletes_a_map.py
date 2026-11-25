"""A phone deletes one of its maps itself: the job, its capture and every file."""

from __future__ import annotations

from alembic import op

from nvc.service.db import run_script

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

UPGRADE = r"""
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
"""

DOWNGRADE = r"""
DROP FUNCTION delete_phone_job(uuid, text);
"""


def upgrade() -> None:
    run_script(op.get_bind(), UPGRADE)


def downgrade() -> None:
    run_script(op.get_bind(), DOWNGRADE)
