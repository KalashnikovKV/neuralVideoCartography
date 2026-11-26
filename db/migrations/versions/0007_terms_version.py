"""Which version of the capture terms the user accepted before sending a capture."""

from __future__ import annotations

from alembic import op

from nvc.service.db import run_script

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

UPGRADE = r"""
-- The phone app shows the capture terms on first launch (own place or the owner's permission,
-- no people, documents or screens in the frame) and sends the version the user accepted with
-- every capture; the web dialog does the same with its consent checkbox. The version is the date
-- of the text, so a capture shows which wording its sender agreed to.
ALTER TABLE captures ADD COLUMN terms_version text
    CHECK (terms_version ~ '^\d{4}-\d{2}-\d{2}$');
COMMENT ON COLUMN captures.terms_version IS 'Date of the capture terms the sender accepted (YYYY-MM-DD); empty for sample captures and captures sent before the terms were asked.';
"""

DOWNGRADE = r"""
ALTER TABLE captures DROP COLUMN terms_version;
"""


def upgrade() -> None:
    run_script(op.get_bind(), UPGRADE)


def downgrade() -> None:
    run_script(op.get_bind(), DOWNGRADE)
