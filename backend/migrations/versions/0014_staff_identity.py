"""Staff identity, admin sessions, recruitment, recovery and the P10 admin guards
(owner decisions D-080 items 1 and 2, D-082, D-083, D-084, D-085; engineering D-087).

* **The staff role.** ``strading_staff`` is a member of ``strading_admin`` (the staff use cases
  need its writes) and alone holds the staff identity tables below; only the admin API logs in
  with it. The order-jobs worker keeps ``strading_admin`` and never reads a password hash or an
  authenticator secret. The consumer and reporting roles get nothing here.
* **Staff accounts** (``core.admin_users``): separate identities, never consumer accounts (§36).
  Two roles (D-080 item 1): exactly one ``SUPER_ADMIN`` ever (a partial unique index, D-082
  item 7) with two trusted Google accounts, and ``ADMIN`` accounts that exist only through an
  invitation. Never deleted; the identity fields never change; the status moves only
  ``PENDING_APPROVAL`` → ``ACTIVE`` ⇄ ``SUSPENDED``, and the Super Admin is always ``ACTIVE``.
  Every change also writes an append-only ``core.admin_user_events`` row and an audit entry.
* **Factors.** ``core.admin_totp_factors``: the authenticator secret, AES-GCM encrypted, one
  active factor per account, the last accepted time step (replay protection). Passwords are
  Argon2id hashes only; Google is stored as verified account identifiers only (D-082 item 4).
* **Sessions** (``core.admin_sessions``): hashed session and CSRF tokens; web sessions at most
  8 hours, Android Super Admin app sessions at most 12 hours (D-083 item 3); a revoked
  session never changes again.
* **Verification flows** (``core.admin_auth_flows``): the short-lived, single-use state of a
  bootstrap, sign-in, invitation acceptance or recovery while its factors are proven in order.
* **Bootstrap tokens** (``core.admin_bootstrap_tokens``): only a hash, at most 24 hours,
  used once (D-011, D-082 item 7).
* **Invitations** (``core.admin_invitations``) for ``ADMIN`` only, at most 7 days.
* **Recovery requests** (``core.admin_recovery_requests``): effective no earlier than 24 hours
  after the request (D-082 item 3); one pending request per account.
* **Security alerts** (``core.admin_security_alerts``, append-only): one row per channel.
* **Delegated capabilities** (``core.admin_capability_grants``, append-only): ``GRANT`` and
  ``REVOKE`` events for ``ADMIN`` accounts only. P10 grants nothing (D-083 item 1).
* **Adjustment visibility** (``audit.adjustment_visibility_events``, append-only; D-039): hide
  and unhide a recorded adjustment in the normal admin views; a trigger allows only a valid
  change of state. The adjustment itself never changes and stays on the user's side.
* **Reward-rate overrides** (D-085): ``core.reward_overrides`` gains a public ID, and a trigger
  refuses an override above the global reward policy in force (rate and fixed part).

Revision ID: 0014_staff_identity
Revises: 0013_private_override_actions
Create Date: 2026-10-05
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, owned_by_migrator

revision: str = "0014_staff_identity"
down_revision: str | None = "0013_private_override_actions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADMIN, STAFF = roles.ADMIN, roles.STAFF
PUBLIC_ID = "^{prefix}-[0-9A-HJKMNP-TV-Z]{{12}}$"
USER_EVENTS = (
    "CREATED",
    "APPROVED",
    "SUSPENDED",
    "RESTORED",
    "PASSWORD_CHANGED",
    "PHONE_CHANGED",
    "PRIMARY_GMAIL_CHANGED",
    "SECONDARY_GMAIL_CHANGED",
    "AUTHENTICATOR_RESET",
    "USERNAME_RECOVERED",
    "SESSIONS_REVOKED",
)
REVOKE_REASONS = (
    "LOGOUT",
    "IDLE_TIMEOUT",
    "ABSOLUTE_TIMEOUT",
    "PASSWORD_CHANGED",
    "FACTOR_CHANGED",
    "RECOVERY",
    "SUSPENDED",
    "REVOKE_ALL",
)
FLOW_PURPOSES = ("BOOTSTRAP", "LOGIN", "INVITATION", "RECOVERY")
RECOVERY_OPERATIONS = (
    "RESET_PASSWORD",
    "RECOVER_USERNAME",
    "CHANGE_PHONE",
    "CHANGE_PRIMARY_GMAIL",
    "CHANGE_SECONDARY_GMAIL",
    "RESET_AUTHENTICATOR",
)
ALERT_CHANNELS = ("PHONE", "PRIMARY_GMAIL", "SECONDARY_GMAIL", "ADMIN_PANEL")

TABLES = (
    "core.admin_invitations",
    "core.admin_users",
    "core.admin_user_events",
    "core.admin_totp_factors",
    "core.admin_sessions",
    "core.admin_auth_flows",
    "core.admin_bootstrap_tokens",
    "core.admin_recovery_requests",
    "core.admin_security_alerts",
    "core.admin_capability_grants",
    "audit.adjustment_visibility_events",
)
APPEND_ONLY = (
    "core.admin_user_events",
    "core.admin_security_alerts",
    "core.admin_capability_grants",
    "audit.adjustment_visibility_events",
)
NO_DELETE = (
    "core.admin_invitations",
    "core.admin_users",
    "core.admin_totp_factors",
    "core.admin_sessions",
    "core.admin_auth_flows",
    "core.admin_bootstrap_tokens",
    "core.admin_recovery_requests",
)
# Mutable state the admin API may change; everything else is insert-only.
UPDATABLE = {
    "core.admin_users": (
        "status, password_hash, password_changed_at, phone_encrypted, phone_key_version, "
        "phone_lookup_hash, phone_hmac_key_version, phone_last4, primary_google_subject, "
        "primary_email, secondary_google_subject, secondary_email, approved_at, approved_by, "
        "updated_at"
    ),
    "core.admin_totp_factors": "status, retired_at, last_used_step",
    "core.admin_sessions": "last_seen_at, step_up_at, revoked_at, revoke_reason",
    "core.admin_auth_flows": (
        "admin_user_id, completed_steps, phone_encrypted, phone_key_version, phone_lookup_hash, "
        "phone_hmac_key_version, phone_last4, primary_google_subject, primary_email, "
        "secondary_google_subject, secondary_email, new_google_subject, new_email, "
        "totp_secret_encrypted, totp_key_version, failed_attempts, consumed_at"
    ),
    "core.admin_bootstrap_tokens": "used_at",
    "core.admin_invitations": ("accepted_at, admin_user_id, revoked_at, revoked_by, revoke_reason"),
    "core.admin_recovery_requests": (
        "status, cancelled_at, cancelled_by, cancel_reason, completed_at"
    ),
}

GUARD_ADMIN_USER = """
CREATE FUNCTION core.guard_admin_user() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.id <> OLD.id OR NEW.public_id <> OLD.public_id OR NEW.username <> OLD.username
       OR NEW.role <> OLD.role OR NEW.invitation_id IS DISTINCT FROM OLD.invitation_id
       OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'a staff account''s identity never changes'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status <> OLD.status AND NOT (
        (OLD.status = 'PENDING_APPROVAL' AND NEW.status = 'ACTIVE')
        OR (OLD.status = 'ACTIVE' AND NEW.status = 'SUSPENDED')
        OR (OLD.status = 'SUSPENDED' AND NEW.status = 'ACTIVE')) THEN
        RAISE EXCEPTION 'staff account status change not allowed'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

GUARD_ADMIN_FACTOR = """
CREATE FUNCTION core.guard_admin_totp_factor() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.id <> OLD.id OR NEW.admin_user_id <> OLD.admin_user_id
       OR NEW.secret_encrypted <> OLD.secret_encrypted OR NEW.created_at <> OLD.created_at
       OR (OLD.status = 'RETIRED' AND NEW IS DISTINCT FROM OLD)
       OR NEW.last_used_step < OLD.last_used_step THEN
        RAISE EXCEPTION 'authenticator factor change not allowed'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

GUARD_ADMIN_SESSION = """
CREATE FUNCTION core.guard_admin_session() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.revoked_at IS NOT NULL OR NEW.id <> OLD.id OR NEW.token_hash <> OLD.token_hash
       OR NEW.csrf_hash <> OLD.csrf_hash OR NEW.admin_user_id <> OLD.admin_user_id
       OR NEW.client_type <> OLD.client_type OR NEW.created_at <> OLD.created_at
       OR NEW.absolute_expires_at <> OLD.absolute_expires_at THEN
        RAISE EXCEPTION 'admin session change not allowed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

# Flows, bootstrap tokens, invitations and recoveries: once ended, a row never changes again.
GUARD_FLOW = """
CREATE FUNCTION core.guard_admin_auth_flow() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.consumed_at IS NOT NULL OR NEW.token_hash <> OLD.token_hash
       OR NEW.purpose <> OLD.purpose OR NEW.expires_at <> OLD.expires_at
       OR NEW.created_at <> OLD.created_at
       OR (OLD.admin_user_id IS NOT NULL
           AND NEW.admin_user_id IS DISTINCT FROM OLD.admin_user_id) THEN
        RAISE EXCEPTION 'verification flow change not allowed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

GUARD_BOOTSTRAP = """
CREATE FUNCTION core.guard_admin_bootstrap_token() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.used_at IS NOT NULL OR NEW.token_hash <> OLD.token_hash
       OR NEW.expires_at <> OLD.expires_at THEN
        RAISE EXCEPTION 'bootstrap token change not allowed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

GUARD_INVITATION = """
CREATE FUNCTION core.guard_admin_invitation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.accepted_at IS NOT NULL OR OLD.revoked_at IS NOT NULL
       OR NEW.token_hash <> OLD.token_hash OR NEW.expires_at <> OLD.expires_at
       OR NEW.phone_lookup_hash <> OLD.phone_lookup_hash OR NEW.email <> OLD.email THEN
        RAISE EXCEPTION 'invitation change not allowed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

GUARD_RECOVERY = """
CREATE FUNCTION core.guard_admin_recovery_request() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status <> 'PENDING' OR NEW.effective_at <> OLD.effective_at
       OR NEW.operation <> OLD.operation
       OR NEW.completion_token_hash <> OLD.completion_token_hash THEN
        RAISE EXCEPTION 'recovery request change not allowed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

GUARD_CAPABILITY_GRANT = """
CREATE FUNCTION core.guard_admin_capability_grant() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM core.admin_users
                   WHERE id = NEW.admin_user_id AND role = 'ADMIN') THEN
        RAISE EXCEPTION 'capabilities are delegated to ADMIN accounts only'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

GUARD_VISIBILITY = """
CREATE FUNCTION audit.guard_adjustment_visibility() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    latest text;
BEGIN
    PERFORM pg_advisory_xact_lock(
        hashtextextended('adjustment_visibility:' || NEW.adjustment_id, 0));
    SELECT action INTO latest FROM audit.adjustment_visibility_events
    WHERE adjustment_id = NEW.adjustment_id ORDER BY seq DESC LIMIT 1;
    IF (NEW.action = 'HIDE' AND latest IS NOT DISTINCT FROM 'HIDE')
       OR (NEW.action = 'UNHIDE' AND latest IS DISTINCT FROM 'HIDE') THEN
        RAISE EXCEPTION 'adjustment visibility change not allowed in its current state'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

GUARD_REWARD_CEILING = """
CREATE FUNCTION core.guard_reward_override_ceiling() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    policy jsonb;
BEGIN
    IF NEW.revokes_id IS NOT NULL THEN
        RETURN NEW;  -- a revocation row carries no new rate
    END IF;
    SELECT params INTO policy FROM core.policy_versions_current
    WHERE policy_key = 'rewards.config';
    IF policy IS NULL THEN
        RAISE EXCEPTION 'no reward policy is in force' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.override_rate_bps > (policy ->> 'purchase_rate_bps')::integer
       OR NEW.fixed_component_paise > (policy ->> 'purchase_fixed_paise')::bigint THEN
        RAISE EXCEPTION 'a reward-rate override never exceeds the global maximum'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

FUNCTIONS = (
    "core.guard_admin_user()",
    "core.guard_admin_totp_factor()",
    "core.guard_admin_session()",
    "core.guard_admin_auth_flow()",
    "core.guard_admin_bootstrap_token()",
    "core.guard_admin_invitation()",
    "core.guard_admin_recovery_request()",
    "core.guard_admin_capability_grant()",
    "audit.guard_adjustment_visibility()",
    "core.guard_reward_override_ceiling()",
)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _ck(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _pk(table: str) -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}"))


def _uq(table: str, column: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint(column, name=op.f(f"uq_{table}_{column}"))


def _fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    target_table = target.split(".")[1]
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target_table}")
    )


def _uuid(name: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def _at(name: str, *, nullable: bool = True) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _created() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _phone_columns(prefix: str = "", *, nullable: bool) -> list[sa.Column[object]]:
    return [
        sa.Column(f"{prefix}phone_encrypted", sa.LargeBinary(), nullable=nullable),
        sa.Column(f"{prefix}phone_key_version", sa.SmallInteger(), nullable=nullable),
        sa.Column(f"{prefix}phone_lookup_hash", sa.LargeBinary(), nullable=nullable),
        sa.Column(f"{prefix}phone_hmac_key_version", sa.SmallInteger(), nullable=nullable),
        sa.Column(f"{prefix}phone_last4", sa.String(4), nullable=nullable),
    ]


def _index(name: str, table: str, columns: list[str], *, schema: str = "core", **kw: Any) -> None:
    op.create_index(name, table, columns, schema=schema, **kw)


def _invitations() -> None:
    t = "admin_invitations"
    op.create_table(
        t,
        _uuid("id"),
        sa.Column("public_id", sa.String(16), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("email", postgresql.CITEXT(), nullable=False),
        sa.Column("phone_lookup_hash", sa.LargeBinary(), nullable=False),
        sa.Column("phone_last4", sa.String(4), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("created_by", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        _created(),
        _at("expires_at", nullable=False),
        _at("accepted_at"),
        _uuid("admin_user_id", nullable=True),
        _at("revoked_at"),
        sa.Column("revoked_by", sa.String(32)),
        sa.Column("revoke_reason", sa.Text()),
        _pk(t),
        _uq(t, "public_id"),
        _uq(t, "token_hash"),
        _ck(t, "public_id", f"public_id ~ '{PUBLIC_ID.format(prefix='INV')}'"),
        _ck(t, "admin_only", "role = 'ADMIN'"),
        _ck(t, "token_hash", "octet_length(token_hash) = 32"),
        _ck(t, "phone_hash", "octet_length(phone_lookup_hash) = 32"),
        _ck(t, "phone_last4", "phone_last4 ~ '^[0-9]{4}$'"),
        _ck(
            t, "expiry", "expires_at > created_at AND expires_at <= created_at + interval '7 days'"
        ),
        _ck(t, "reason", "char_length(reason) BETWEEN 1 AND 2000"),
        _ck(t, "one_end", "NOT (accepted_at IS NOT NULL AND revoked_at IS NOT NULL)"),
        _ck(t, "accepted", "(accepted_at IS NULL) = (admin_user_id IS NULL)"),
        _ck(t, "revoked", "(revoked_at IS NULL) = (revoked_by IS NULL)"),
        schema="core",
    )


def _users() -> None:
    t = "admin_users"
    op.create_table(
        t,
        _uuid("id"),
        sa.Column("public_id", sa.String(16), nullable=False),
        sa.Column("username", postgresql.CITEXT(), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column(
            "password_changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        *_phone_columns(nullable=False),
        sa.Column("primary_google_subject", sa.String(128), nullable=False),
        sa.Column("primary_email", postgresql.CITEXT(), nullable=False),
        sa.Column("secondary_google_subject", sa.String(128)),
        sa.Column("secondary_email", postgresql.CITEXT()),
        _uuid("invitation_id", nullable=True),
        _at("approved_at"),
        sa.Column("approved_by", sa.String(32)),
        _created(),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        _pk(t),
        _uq(t, "public_id"),
        _uq(t, "username"),
        _uq(t, "phone_lookup_hash"),
        _uq(t, "primary_google_subject"),
        _uq(t, "secondary_google_subject"),
        _uq(t, "invitation_id"),
        _fk(t, "invitation_id", "core.admin_invitations"),
        _ck(t, "public_id", f"public_id ~ '{PUBLIC_ID.format(prefix='STF')}'"),
        _ck(t, "username", "username ~ '^[A-Za-z][A-Za-z0-9_]{3,31}$'"),
        _ck(t, "role", "role IN ('SUPER_ADMIN', 'ADMIN')"),
        _ck(t, "status", "status IN ('PENDING_APPROVAL', 'ACTIVE', 'SUSPENDED')"),
        _ck(t, "argon2id", "password_hash LIKE '$argon2id$%'"),
        _ck(t, "phone_hash", "octet_length(phone_lookup_hash) = 32"),
        _ck(t, "phone_last4", "phone_last4 ~ '^[0-9]{4}$'"),
        _ck(t, "secondary", "(secondary_google_subject IS NULL) = (secondary_email IS NULL)"),
        _ck(
            t,
            "two_google_accounts",
            "secondary_google_subject IS NULL "
            "OR secondary_google_subject <> primary_google_subject",
        ),
        # D-082: the Super Admin always has both trusted Google accounts and is always active.
        _ck(
            t,
            "super_admin_profile",
            "role <> 'SUPER_ADMIN' OR (secondary_google_subject IS NOT NULL AND status = 'ACTIVE')",
        ),
        # D-012: an ADMIN exists only through an invitation and stays pending until approved.
        _ck(t, "invited", "role <> 'ADMIN' OR invitation_id IS NOT NULL"),
        _ck(
            t,
            "approved",
            "role <> 'ADMIN' OR status = 'PENDING_APPROVAL' OR approved_at IS NOT NULL",
        ),
        schema="core",
    )
    # D-082 item 7: exactly one SUPER_ADMIN account, ever (rows are never deleted).
    _index(
        "uq_admin_users_one_super_admin",
        t,
        ["role"],
        unique=True,
        postgresql_where=sa.text("role = 'SUPER_ADMIN'"),
    )
    op.create_foreign_key(
        op.f("fk_admin_invitations_admin_user_id_admin_users"),
        "admin_invitations",
        "admin_users",
        ["admin_user_id"],
        ["id"],
        source_schema="core",
        referent_schema="core",
    )


def _user_events_and_factors() -> None:
    t = "admin_user_events"
    op.create_table(
        t,
        _uuid("id"),
        _uuid("admin_user_id"),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("actor_type", sa.String(8), nullable=False),
        sa.Column("actor_id", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        _created(),
        _pk(t),
        _fk(t, "admin_user_id", "core.admin_users"),
        _ck(t, "event_type", _in("event_type", USER_EVENTS)),
        _ck(t, "actor_type", "actor_type IN ('STAFF', 'SYSTEM')"),
        _ck(t, "reason", "char_length(reason) BETWEEN 1 AND 2000"),
        schema="core",
    )
    _index("ix_admin_user_events_admin_user_id_created_at", t, ["admin_user_id", "created_at"])
    t = "admin_totp_factors"
    op.create_table(
        t,
        _uuid("id"),
        _uuid("admin_user_id"),
        sa.Column("secret_encrypted", sa.LargeBinary(), nullable=False),
        sa.Column("key_version", sa.SmallInteger(), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("last_used_step", sa.BigInteger(), nullable=False, server_default="0"),
        _created(),
        _at("retired_at"),
        _pk(t),
        _fk(t, "admin_user_id", "core.admin_users"),
        _ck(t, "status", "status IN ('ACTIVE', 'RETIRED')"),
        _ck(t, "retired", "(status = 'RETIRED') = (retired_at IS NOT NULL)"),
        schema="core",
    )
    _index(
        "uq_admin_totp_factors_one_active",
        t,
        ["admin_user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )


def _sessions_and_tokens() -> None:
    t = "admin_sessions"
    op.create_table(
        t,
        _uuid("id"),
        sa.Column("public_id", sa.String(16), nullable=False),
        _uuid("admin_user_id"),
        sa.Column("client_type", sa.String(8), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("csrf_hash", sa.LargeBinary(), nullable=False),
        _created(),
        _at("last_seen_at", nullable=False),
        _at("absolute_expires_at", nullable=False),
        _at("step_up_at"),
        _at("revoked_at"),
        sa.Column("revoke_reason", sa.String(24)),
        sa.Column("user_agent", sa.String(256)),
        _pk(t),
        _uq(t, "public_id"),
        _uq(t, "token_hash"),
        _fk(t, "admin_user_id", "core.admin_users"),
        _ck(t, "public_id", f"public_id ~ '{PUBLIC_ID.format(prefix='ASN')}'"),
        _ck(t, "client_type", "client_type IN ('WEB', 'ANDROID')"),
        _ck(t, "token_hash", "octet_length(token_hash) = 32"),
        _ck(t, "csrf_hash", "octet_length(csrf_hash) = 32"),
        # D-083 item 3: web at most 8 hours, the Android Super Admin app at most 12 hours.
        _ck(
            t,
            "absolute_lifetime",
            "absolute_expires_at > created_at AND absolute_expires_at <= created_at + "
            "CASE client_type WHEN 'WEB' THEN interval '8 hours' ELSE interval '12 hours' END",
        ),
        _ck(t, "revoked", "(revoked_at IS NULL) = (revoke_reason IS NULL)"),
        _ck(t, "revoke_reason", "revoke_reason IS NULL OR " + _in("revoke_reason", REVOKE_REASONS)),
        schema="core",
    )
    _index("ix_admin_sessions_admin_user_id", t, ["admin_user_id"])
    t = "admin_bootstrap_tokens"
    op.create_table(
        t,
        _uuid("id"),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        _created(),
        _at("expires_at", nullable=False),
        _at("used_at"),
        _pk(t),
        _uq(t, "token_hash"),
        _ck(t, "token_hash", "octet_length(token_hash) = 32"),
        _ck(
            t,
            "expiry",
            "expires_at > created_at AND expires_at <= created_at + interval '24 hours'",
        ),
        schema="core",
    )


def _flows() -> None:
    t = "admin_auth_flows"
    op.create_table(
        t,
        _uuid("id"),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("purpose", sa.String(16), nullable=False),
        _uuid("admin_user_id", nullable=True),
        _uuid("invitation_id", nullable=True),
        _uuid("bootstrap_token_id", nullable=True),
        sa.Column("recovery_operation", sa.String(32)),
        sa.Column(
            "completed_steps",
            postgresql.ARRAY(sa.String(24)),
            nullable=False,
            server_default="{}",
        ),
        *_phone_columns(nullable=True),
        sa.Column("primary_google_subject", sa.String(128)),
        sa.Column("primary_email", postgresql.CITEXT()),
        sa.Column("secondary_google_subject", sa.String(128)),
        sa.Column("secondary_email", postgresql.CITEXT()),
        sa.Column("new_google_subject", sa.String(128)),
        sa.Column("new_email", postgresql.CITEXT()),
        sa.Column("totp_secret_encrypted", sa.LargeBinary()),
        sa.Column("totp_key_version", sa.SmallInteger()),
        sa.Column("failed_attempts", sa.SmallInteger(), nullable=False, server_default="0"),
        _created(),
        _at("expires_at", nullable=False),
        _at("consumed_at"),
        _pk(t),
        _uq(t, "token_hash"),
        _fk(t, "admin_user_id", "core.admin_users"),
        _fk(t, "invitation_id", "core.admin_invitations"),
        _fk(t, "bootstrap_token_id", "core.admin_bootstrap_tokens"),
        _ck(t, "purpose", _in("purpose", FLOW_PURPOSES)),
        _ck(t, "token_hash", "octet_length(token_hash) = 32"),
        _ck(
            t,
            "expiry",
            "expires_at > created_at AND expires_at <= created_at + interval '30 minutes'",
        ),
        _ck(t, "attempts", "failed_attempts BETWEEN 0 AND 100"),
        _ck(t, "bootstrap", "(purpose = 'BOOTSTRAP') = (bootstrap_token_id IS NOT NULL)"),
        _ck(t, "invitation", "(purpose = 'INVITATION') = (invitation_id IS NOT NULL)"),
        _ck(t, "recovery", "(purpose = 'RECOVERY') = (recovery_operation IS NOT NULL)"),
        _ck(
            t,
            "recovery_operation",
            "recovery_operation IS NULL OR " + _in("recovery_operation", RECOVERY_OPERATIONS),
        ),
        schema="core",
    )


def _recovery_and_alerts() -> None:
    t = "admin_recovery_requests"
    op.create_table(
        t,
        _uuid("id"),
        sa.Column("public_id", sa.String(16), nullable=False),
        _uuid("admin_user_id"),
        sa.Column("operation", sa.String(32), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        _at("requested_at", nullable=False),
        _at("effective_at", nullable=False),
        _at("complete_before", nullable=False),
        sa.Column("completion_token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("new_password_hash", sa.Text()),
        *_phone_columns("new_", nullable=True),
        sa.Column("new_google_subject", sa.String(128)),
        sa.Column("new_email", postgresql.CITEXT()),
        sa.Column("new_totp_encrypted", sa.LargeBinary()),
        sa.Column("new_totp_key_version", sa.SmallInteger()),
        _at("cancelled_at"),
        sa.Column("cancelled_by", sa.String(32)),
        sa.Column("cancel_reason", sa.Text()),
        _at("completed_at"),
        _pk(t),
        _uq(t, "public_id"),
        _uq(t, "completion_token_hash"),
        _fk(t, "admin_user_id", "core.admin_users"),
        _ck(t, "public_id", f"public_id ~ '{PUBLIC_ID.format(prefix='ARC')}'"),
        _ck(t, "operation", _in("operation", RECOVERY_OPERATIONS)),
        _ck(t, "status", "status IN ('PENDING', 'CANCELLED', 'COMPLETED')"),
        _ck(t, "token_hash", "octet_length(completion_token_hash) = 32"),
        # D-082 item 3: never effective before a 24-hour wait.
        _ck(t, "cooling_off", "effective_at >= requested_at + interval '24 hours'"),
        _ck(t, "window", "complete_before > effective_at"),
        _ck(t, "argon2id", "new_password_hash IS NULL OR new_password_hash LIKE '$argon2id$%'"),
        _ck(t, "cancelled", "(status = 'CANCELLED') = (cancelled_at IS NOT NULL)"),
        _ck(t, "completed", "(status = 'COMPLETED') = (completed_at IS NOT NULL)"),
        _ck(t, "password", "operation <> 'RESET_PASSWORD' OR new_password_hash IS NOT NULL"),
        _ck(t, "phone", "operation <> 'CHANGE_PHONE' OR new_phone_lookup_hash IS NOT NULL"),
        _ck(
            t,
            "google",
            "operation NOT IN ('CHANGE_PRIMARY_GMAIL', 'CHANGE_SECONDARY_GMAIL') "
            "OR new_google_subject IS NOT NULL",
        ),
        _ck(
            t,
            "authenticator",
            "operation <> 'RESET_AUTHENTICATOR' OR new_totp_encrypted IS NOT NULL",
        ),
        schema="core",
    )
    _index(
        "uq_admin_recovery_requests_one_pending",
        t,
        ["admin_user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'PENDING'"),
    )
    t = "admin_security_alerts"
    op.create_table(
        t,
        _uuid("id"),
        _uuid("admin_user_id"),
        sa.Column("alert_type", sa.String(40), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False),
        _uuid("recovery_request_id", nullable=True),
        _created(),
        _pk(t),
        _fk(t, "admin_user_id", "core.admin_users"),
        _fk(t, "recovery_request_id", "core.admin_recovery_requests"),
        _ck(t, "alert_type", "alert_type ~ '^[A-Z][A-Z0-9_]{2,39}$'"),
        _ck(t, "channel", _in("channel", ALERT_CHANNELS)),
        schema="core",
    )
    _index("ix_admin_security_alerts_admin_user_id_created_at", t, ["admin_user_id", "created_at"])


def _grants_and_visibility_tables() -> None:
    t = "admin_capability_grants"
    op.create_table(
        t,
        _uuid("id"),
        _uuid("admin_user_id"),
        sa.Column("capability", sa.String(64), nullable=False),
        sa.Column("action", sa.String(8), nullable=False),
        sa.Column("actor_staff_id", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        _created(),
        _pk(t),
        _fk(t, "admin_user_id", "core.admin_users"),
        _ck(t, "capability", "capability ~ '^[a-z][a-z_]{1,31}[.][a-z][a-z_]{1,31}$'"),
        _ck(t, "action", "action IN ('GRANT', 'REVOKE')"),
        _ck(t, "reason", "char_length(reason) BETWEEN 1 AND 2000"),
        schema="core",
    )
    _index("ix_admin_capability_grants_admin_user_id_seq", t, ["admin_user_id", "seq"])
    t = "adjustment_visibility_events"
    op.create_table(
        t,
        _uuid("id"),
        _uuid("adjustment_id"),
        sa.Column("action", sa.String(8), nullable=False),
        sa.Column("actor_staff_id", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        _created(),
        _pk(t),
        _fk(t, "adjustment_id", "ledger.adjustments"),
        _ck(t, "action", "action IN ('HIDE', 'UNHIDE')"),
        _ck(t, "reason", "char_length(reason) BETWEEN 1 AND 2000"),
        schema="audit",
    )
    _index(
        "ix_adjustment_visibility_events_adjustment_id_seq",
        t,
        ["adjustment_id", "seq"],
        schema="audit",
    )


def _tables() -> None:
    _invitations()
    _users()
    _user_events_and_factors()
    _sessions_and_tokens()
    _flows()
    _recovery_and_alerts()
    _grants_and_visibility_tables()


def _guards() -> None:
    for statement in (
        GUARD_ADMIN_USER,
        GUARD_ADMIN_FACTOR,
        GUARD_ADMIN_SESSION,
        GUARD_FLOW,
        GUARD_BOOTSTRAP,
        GUARD_INVITATION,
        GUARD_RECOVERY,
        GUARD_CAPABILITY_GRANT,
        GUARD_VISIBILITY,
        GUARD_REWARD_CEILING,
    ):
        op.execute(statement)
    for function in FUNCTIONS:
        op.execute(owned_by_migrator("FUNCTION", function))
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    triggers = (
        ("core.admin_users", "guard", "BEFORE UPDATE", "core.guard_admin_user()"),
        ("core.admin_totp_factors", "guard", "BEFORE UPDATE", "core.guard_admin_totp_factor()"),
        ("core.admin_sessions", "guard", "BEFORE UPDATE", "core.guard_admin_session()"),
        ("core.admin_auth_flows", "guard", "BEFORE UPDATE", "core.guard_admin_auth_flow()"),
        (
            "core.admin_bootstrap_tokens",
            "guard",
            "BEFORE UPDATE",
            "core.guard_admin_bootstrap_token()",
        ),
        ("core.admin_invitations", "guard", "BEFORE UPDATE", "core.guard_admin_invitation()"),
        (
            "core.admin_recovery_requests",
            "guard",
            "BEFORE UPDATE",
            "core.guard_admin_recovery_request()",
        ),
        (
            "core.admin_capability_grants",
            "target",
            "BEFORE INSERT",
            "core.guard_admin_capability_grant()",
        ),
        (
            "audit.adjustment_visibility_events",
            "state",
            "BEFORE INSERT",
            "audit.guard_adjustment_visibility()",
        ),
        (
            "core.reward_overrides",
            "ceiling",
            "BEFORE INSERT",
            "core.guard_reward_override_ceiling()",
        ),
    )
    for table, name, timing, function in triggers:
        short = table.replace(".", "_")
        op.execute(
            f"CREATE TRIGGER trg_{short}_{name} {timing} ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function}"
        )
    for table in APPEND_ONLY:
        for statement in append_only_guard(table):
            op.execute(statement)
    for table in NO_DELETE:
        short = table.replace(".", "_")
        op.execute(
            f"CREATE TRIGGER trg_{short}_no_delete BEFORE DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION ops.forbid_mutation()"
        )
        op.execute(
            f"CREATE TRIGGER trg_{short}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION ops.forbid_mutation()"
        )


def _grants() -> None:
    op.execute(
        "DO $$ BEGIN "  # nosec B608 - constant identifiers only, no user input
        f"IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{STAFF}') THEN "
        f"CREATE ROLE {STAFF} NOLOGIN; END IF; END $$"
    )
    op.execute(f"GRANT {ADMIN} TO {STAFF}")
    for table in TABLES:
        op.execute(owned_by_migrator("TABLE", table))
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
        op.execute(f"GRANT SELECT, INSERT ON {table} TO {STAFF}")
    for table, columns in UPDATABLE.items():
        op.execute(f"GRANT UPDATE ({columns}) ON {table} TO {STAFF}")


def upgrade() -> None:
    _tables()
    op.add_column("reward_overrides", sa.Column("public_id", sa.String(16)), schema="core")
    op.create_unique_constraint(
        "uq_reward_overrides_public_id", "reward_overrides", ["public_id"], schema="core"
    )
    op.create_check_constraint(
        op.f("ck_reward_overrides_public_id"),
        "reward_overrides",
        f"public_id IS NULL OR public_id ~ '{PUBLIC_ID.format(prefix='RWO')}'",
        schema="core",
    )
    _guards()
    _grants()


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_core_reward_overrides_ceiling ON core.reward_overrides")
    op.drop_constraint(op.f("ck_reward_overrides_public_id"), "reward_overrides", schema="core")
    op.drop_constraint("uq_reward_overrides_public_id", "reward_overrides", schema="core")
    op.drop_column("reward_overrides", "public_id", schema="core")
    op.drop_table("adjustment_visibility_events", schema="audit")
    for table in (
        "admin_capability_grants",
        "admin_security_alerts",
        "admin_recovery_requests",
        "admin_auth_flows",
        "admin_bootstrap_tokens",
        "admin_sessions",
        "admin_totp_factors",
        "admin_user_events",
    ):
        op.drop_table(table, schema="core")
    op.drop_constraint(
        "fk_admin_invitations_admin_user_id_admin_users", "admin_invitations", schema="core"
    )
    op.drop_table("admin_users", schema="core")
    op.drop_table("admin_invitations", schema="core")
    for function in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    # The role is cluster-wide and stays (like every group role); only its membership goes.
    op.execute(f"REVOKE {ADMIN} FROM {STAFF}")
