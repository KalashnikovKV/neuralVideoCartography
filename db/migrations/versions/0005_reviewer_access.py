"""Reviewer access: the test link opens a guest workspace where sample captures are built."""

from __future__ import annotations

from alembic import op

from nvc.service.db import run_script

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

UPGRADE = r"""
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
"""

DOWNGRADE = r"""
COMMENT ON TABLE owners IS 'Owner of captures: a registered phone or the single reference owner. No names, e-mails or accounts.';
COMMENT ON COLUMN owners.key_hash IS 'SHA-256 of the device key (256 random bits); the key itself is never stored. Empty for the reference owner.';
COMMENT ON TABLE links IS 'Browser sign-in links: one-time links issued by a phone and the reusable test link.';
COMMENT ON COLUMN links.expires_at IS 'End of a one-time link; empty for the test link.';
DROP FUNCTION purge_expired(integer, integer);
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
GRANT EXECUTE ON FUNCTION purge_expired(integer) TO app_write;
DELETE FROM owners WHERE kind = 'guest';
DELETE FROM links WHERE kind = 'guest';
ALTER TABLE captures DROP COLUMN note;
ALTER TABLE links DROP CONSTRAINT links_kind_check;
ALTER TABLE links ADD CONSTRAINT links_kind_check CHECK (kind IN ('once', 'test', 'pair'));
ALTER TABLE owners DROP CONSTRAINT owners_kind_check;
ALTER TABLE owners ADD CONSTRAINT owners_kind_check CHECK (kind IN ('device', 'reference'));
"""


def upgrade() -> None:
    run_script(op.get_bind(), UPGRADE)


def downgrade() -> None:
    run_script(op.get_bind(), DOWNGRADE)
