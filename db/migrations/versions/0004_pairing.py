"""Pairing a computer with the phone app by QR code or typed code; connected computers."""

from __future__ import annotations

from alembic import op

from nvc.service.db import run_script

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

UPGRADE = r"""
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
"""

DOWNGRADE = r"""
DROP TABLE pairings;
ALTER TABLE sessions DROP COLUMN browser;
ALTER TABLE sessions DROP COLUMN id;
DELETE FROM links WHERE kind = 'pair';
ALTER TABLE links DROP CONSTRAINT links_kind_check;
ALTER TABLE links ADD CONSTRAINT links_kind_check CHECK (kind IN ('once', 'test'));
"""


def upgrade() -> None:
    run_script(op.get_bind(), UPGRADE)


def downgrade() -> None:
    run_script(op.get_bind(), DOWNGRADE)
