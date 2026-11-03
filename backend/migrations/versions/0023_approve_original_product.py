"""D-118: an ORIGINAL product needs no approval.

The consumer role still cannot approve anything: ``guard_product_status`` refuses it. It may only
call ``core.approve_original_product``, which re-checks the conditions itself.

Revision ID: 0023_approve_original_product
Revises: 0022_evidence_retention
Create Date: 2026-11-02
"""

from collections.abc import Sequence

from alembic import op

from strading.db import roles
from strading.db.sql_helpers import owned_by_migrator

revision: str = "0023_approve_original_product"
down_revision: str | None = "0022_evidence_retention"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTION = "core.approve_original_product(uuid)"
APPROVE_ORIGINAL = """
CREATE FUNCTION core.approve_original_product(p_product uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    v_hash text;
BEGIN
    SELECT v.file_hash_sha256 INTO v_hash
    FROM core.products p
    JOIN core.product_versions v ON v.id = p.current_version_id
    JOIN core.rights_provenance r ON r.product_id = p.id
    WHERE p.id = p_product
      AND p.status = 'DRAFT'
      AND v.status = 'READY'
      AND r.origin_type = 'ORIGINAL_CREATION'
    FOR UPDATE OF p;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'this product cannot be approved automatically'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    UPDATE core.rights_provenance
    SET original_file_hash = v_hash, verification_status = 'ACCEPTED', updated_at = now()
    WHERE product_id = p_product;
    UPDATE core.products
    SET status = 'APPROVED', moderation_status = 'APPROVED', updated_at = now()
    WHERE id = p_product;
END;
$$
"""


def upgrade() -> None:
    op.execute(APPROVE_ORIGINAL)
    op.execute(owned_by_migrator("FUNCTION", FUNCTION))
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {roles.APP}")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {FUNCTION}")
