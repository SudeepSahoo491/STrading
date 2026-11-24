/**
 * Super Admin controls: the two separate capacity mechanisms (D-084), the reward configuration
 * (D-085), staff (D-012, D-083), the audit log, configuration and feature flags (D-083 item 6),
 * system health and the signed-in account (sessions, password, recoveries).
 */

import { useState } from "react";

import { query } from "../api/client";
import type { Row } from "../api/types";
import { useSession } from "../auth/session";
import { ActionForm, DataTable, ErrorNote, PagedTable, REASON, text, useLoad } from "../components/ui";

const enc = encodeURIComponent;

// ---- capacity (D-084) --------------------------------------------------------------------------
export function CapacityPage() {
  const { can } = useSession();
  return (
    <>
      <h1>Balance and capacity</h1>
      <p className="small">
        Selling capacity is a listing limit, never a wallet or cash. The two mechanisms below are
        separate and never merged.
      </p>
      <NormalAdjustments />
      {can("private_overrides.manage") ? <PrivateOverrides /> : null}
    </>
  );
}

function NormalAdjustments() {
  const [user, setUser] = useState("");
  const [hidden, setHidden] = useState(false);
  const [tick, setTick] = useState(0);
  return (
    <section className="panel">
      <h2>Normal Balance/Capacity Adjustments (Method 1)</h2>
      <p className="small">
        Each adjustment is recorded, appears in this history and in the user's Balance Record.
        The case ID and the message are optional; a message is shown to the user with that row
        (D-153). Hiding only removes it from these admin views.
      </p>
      <ActionForm
        label="Record an adjustment"
        path="/v1/admin/adjustments"
        options={{ idempotent: true }}
        fields={[
          { name: "user_id", label: "User ID", required: true },
          { name: "kind", label: "Kind", type: "select", options: ["DELTA", "SET_TO_TARGET"], required: true },
          { name: "amount_paise", label: "Amount (paise; signed for DELTA)", type: "number", required: true },
          { name: "case_id", label: "Case or ticket ID (optional)" },
          { name: "reason", label: "Message for the user (optional)", type: "textarea" },
        ]}
        onDone={() => setTick((n) => n + 1)}
      />
      <label>
        User ID
        <input value={user} onChange={(event) => setUser(event.target.value)} />
      </label>
      <label>
        <input type="checkbox" checked={hidden} onChange={(event) => setHidden(event.target.checked)} />
        Include hidden
      </label>
      <PagedTable
        key={tick}
        path={`/v1/admin/adjustments${query({ user_id: user || undefined, include_hidden: hidden || undefined })}`}
        columns={[
          { key: "adjustment_id", label: "Adjustment" },
          { key: "user_id", label: "User" },
          { key: "kind", label: "Kind" },
          { key: "amount", label: "Amount" },
          { key: "old_derived", label: "Before" },
          { key: "new_derived", label: "After" },
          { key: "reason", label: "Reason" },
          { key: "hidden", label: "Hidden" },
          { key: "created_at", label: "At" },
        ]}
      />
      <VisibilityAction />
    </section>
  );
}

function VisibilityAction() {
  const [id, setId] = useState("");
  return (
    <div>
      <label>
        Adjustment ID
        <input value={id} onChange={(event) => setId(event.target.value)} />
      </label>
      {id ? (
        <>
          <ActionForm label="Hide from admin views" path={`/v1/admin/adjustments/${enc(id)}/hide`} fields={[REASON]} />
          <ActionForm label="Unhide" path={`/v1/admin/adjustments/${enc(id)}/unhide`} fields={[REASON]} />
        </>
      ) : null}
    </div>
  );
}

function PrivateOverrides() {
  const [includeHidden, setIncludeHidden] = useState(false);
  const records = useLoad<{ items: Row[] }>(
    `/v1/admin/private-overrides${query({ include_hidden: includeHidden || undefined })}`,
  );
  const [id, setId] = useState("");
  const [lookup, setLookup] = useState("");
  const capacity = useLoad<Row>(lookup ? `/v1/admin/private-overrides/users/${enc(lookup)}/capacity` : null);
  const verify = useLoad<Row>("/v1/admin/private-overrides/verify");
  const changed = () => {
    records.reload();
    verify.reload();
  };
  return (
    <section className="panel private">
      <h2>Private Balance Overrides (Method 2)</h2>
      <p className="small">
        A signed change to a selected user's real selling capacity. It never appears in any user
        or ordinary admin history. Every override and every action is kept in a tamper-evident
        chain; nothing is deleted.
      </p>
      <ActionForm
        label="Apply a private override"
        path="/v1/admin/private-overrides"
        options={{ idempotent: true }}
        fields={[
          { name: "user_id", label: "User ID", required: true },
          { name: "amount_paise", label: "Change (paise, + or −)", type: "number", required: true },
          REASON,
        ]}
        confirm="Apply this private override?"
        onDone={changed}
      />
      <label>
        <input
          type="checkbox"
          checked={includeHidden}
          onChange={(event) => setIncludeHidden(event.target.checked)}
        />
        Include hidden records
      </label>
      <ErrorNote error={records.error} />
      <DataTable
        rows={records.data?.items ?? []}
        columns={[
          { key: "override_id", label: "Override" },
          { key: "user_id", label: "User" },
          { key: "amount", label: "Change" },
          { key: "previous_total", label: "Before" },
          { key: "new_total", label: "After" },
          { key: "reason", label: "Reason" },
          { key: "hidden", label: "Hidden" },
          { key: "active", label: "Active" },
          { key: "created_at", label: "At" },
        ]}
      />
      <p>Chain check: {text(verify.data?.ok)} ({text(verify.data?.rows_checked)} records)</p>
      <label>
        Override ID
        <input value={id} onChange={(event) => setId(event.target.value)} />
      </label>
      {id
        ? (["hide", "unhide", "revoke", "reinstate"] as const).map((action) => (
            <ActionForm
              key={action}
              label={action[0]?.toUpperCase() + action.slice(1)}
              path={`/v1/admin/private-overrides/${enc(id)}/${action}`}
              options={{ idempotent: true }}
              fields={[REASON]}
              onDone={changed}
            />
          ))
        : null}
      <label>
        Effective capacity for user
        <input value={lookup} onChange={(event) => setLookup(event.target.value)} />
      </label>
      {capacity.data ? (
        <DataTable
          rows={[capacity.data]}
          columns={[
            { key: "recorded_total", label: "Recorded" },
            { key: "private_overrides_total", label: "Private overrides" },
            { key: "effective_total", label: "Effective" },
            { key: "model", label: "Model" },
          ]}
        />
      ) : null}
    </section>
  );
}

// ---- reward configuration (D-085) -------------------------------------------------------------
export function RewardsPage() {
  const policy = useLoad<{ versions: Row[]; current_version: number | null; note: string }>(
    "/v1/admin/reward-policy",
  );
  return (
    <>
      <h1>Reward configuration</h1>
      <section className="panel">
        <h2>Global reward rate (versioned)</h2>
        <p className="small">
          A change is a new version from its effective time; orders keep the snapshot taken when
          they were created. {policy.data?.note}
        </p>
        <ErrorNote error={policy.error} />
        <DataTable
          rows={policy.data?.versions ?? []}
          columns={[
            { key: "version", label: "Version" },
            { key: "params", label: "Rate and fixed part" },
            { key: "effective_from", label: "Effective from" },
            { key: "approved_by", label: "By" },
            { key: "reason", label: "Reason" },
          ]}
        />
        <ActionForm
          label="Publish a new global rate"
          path="/v1/admin/reward-policy"
          options={{ idempotent: true }}
          fields={[
            { name: "purchase_rate_bps", label: "Rate (basis points, 620 = 6.2 %)", type: "number", required: true },
            { name: "purchase_fixed_paise", label: "Fixed part (paise, 500 = ₹5)", type: "number", required: true },
            { name: "effective_from", label: "Effective from", type: "datetime-local", required: true },
            REASON,
          ]}
          confirm="Publish this global reward rate?"
          onDone={policy.reload}
        />
      </section>
      <section className="panel">
        <h2>Product or listing overrides (never above the global maximum)</h2>
        <ActionForm
          label="Create an override"
          path="/v1/admin/reward-overrides"
          options={{ idempotent: true }}
          fields={[
            { name: "target_type", label: "Target", type: "select", options: ["PRODUCT", "LISTING"], required: true },
            { name: "target_id", label: "Product or listing ID", required: true },
            { name: "rate_bps", label: "Rate (basis points)", type: "number", required: true },
            { name: "fixed_paise", label: "Fixed part (paise)", type: "number", required: true },
            { name: "expires_at", label: "Expires", type: "datetime-local" },
            REASON,
          ]}
        />
        <PagedTable
          path="/v1/admin/reward-overrides"
          columns={[
            { key: "override_id", label: "Override" },
            { key: "target_type", label: "Target" },
            { key: "target_id", label: "ID" },
            { key: "rate_bps", label: "Rate (bps)" },
            { key: "fixed", label: "Fixed" },
            { key: "revoked", label: "Revoked" },
          ]}
        />
      </section>
    </>
  );
}

// ---- staff (D-012, D-083 item 1) ---------------------------------------------------------------
export function StaffPage() {
  const [issued, setIssued] = useState<Row | null>(null);
  const [staffId, setStaffId] = useState("");
  return (
    <>
      <h1>Staff</h1>
      <p className="small">
        SUPER_ADMIN is the only active role. An approved ADMIN has no permission until the owner
        delegates one.
      </p>
      <PagedTable
        path="/v1/admin/admins"
        columns={[
          { key: "staff_id", label: "Staff ID" },
          { key: "username", label: "Username" },
          { key: "role", label: "Role" },
          { key: "status", label: "Status" },
          { key: "approved_at", label: "Approved" },
        ]}
      />
      <ActionForm
        label="Invite an ADMIN"
        path="/v1/admin/invitations"
        fields={[
          { name: "email", label: "Gmail address", required: true },
          { name: "phone", label: "Phone", required: true },
          { name: "expires_in_hours", label: "Expires in (hours, ≤ 168)", type: "number", required: true },
          REASON,
        ]}
        onDone={(result) => setIssued(result as Row)}
      />
      {issued ? (
        <p role="status">
          Invitation {text(issued.invitation_id)}: give this token to the invitee outside STrading
          (shown once): <code>{text(issued.invitation_token)}</code>
        </p>
      ) : null}
      <PagedTable
        title="Invitations"
        path="/v1/admin/invitations"
        columns={[
          { key: "invitation_id", label: "Invitation" },
          { key: "email", label: "Gmail" },
          { key: "status", label: "Status" },
          { key: "expires_at", label: "Expires" },
        ]}
      />
      <label>
        Staff ID
        <input value={staffId} onChange={(event) => setStaffId(event.target.value)} />
      </label>
      {staffId ? (
        <>
          <ActionForm label="Approve" path={`/v1/admin/admins/${enc(staffId)}/approve`} fields={[REASON]} />
          <ActionForm label="Suspend" path={`/v1/admin/admins/${enc(staffId)}/suspend`} fields={[REASON]} />
          <ActionForm label="Restore" path={`/v1/admin/admins/${enc(staffId)}/restore`} fields={[REASON]} />
        </>
      ) : null}
    </>
  );
}

// ---- audit, configuration, health --------------------------------------------------------------
export function AuditPage() {
  const [action, setAction] = useState("");
  const chain = useLoad<Row>("/v1/admin/audit/verify");
  return (
    <>
      <h1>Audit log</h1>
      <p className="small">Append-only and hash-chained. Chain check: {text(chain.data?.ok)}</p>
      <label>
        Action
        <input value={action} onChange={(event) => setAction(event.target.value)} />
      </label>
      <PagedTable
        path={`/v1/admin/audit${query({ action: action || undefined })}`}
        columns={[
          { key: "chain_position", label: "#" },
          { key: "created_at", label: "At" },
          { key: "actor_type", label: "Actor" },
          { key: "actor_id", label: "Actor ID" },
          { key: "action", label: "Action" },
          { key: "resource_type", label: "Resource" },
          { key: "resource_id", label: "ID" },
          { key: "reason", label: "Reason" },
        ]}
      />
    </>
  );
}

export function ConfigPage() {
  const { data, error, reload } = useLoad<{
    feature_flags: Row[];
    remote_config: Row[];
    policies: Row[];
    fixed_policies: string[];
  }>("/v1/admin/config");
  return (
    <>
      <h1>Configuration</h1>
      <ErrorNote error={error} />
      <h2>Feature flags</h2>
      <DataTable rows={data?.feature_flags ?? []} columns={[{ key: "key", label: "Flag" }, { key: "value", label: "On" }, { key: "version", label: "Version" }]} />
      <ActionForm
        label="Set a feature flag"
        path="/v1/admin/feature-flags"
        options={{ idempotent: true }}
        fields={[
          { name: "key", label: "Flag", type: "select", options: (data?.feature_flags ?? []).map((f) => String(f.key)), required: true },
          { name: "value", label: "On", type: "checkbox" },
          { name: "legal_approval_ref", label: "Legal approval reference (pooled capacity in production)" },
          REASON,
        ]}
        confirm="Change this feature flag?"
        onDone={reload}
      />
      <h2>Remote configuration</h2>
      <DataTable rows={data?.remote_config ?? []} columns={[{ key: "key", label: "Key" }, { key: "value", label: "Value" }, { key: "version", label: "Version" }]} />
      <ActionForm
        label="Set the capacity model"
        path="/v1/admin/config"
        options={{ idempotent: true }}
        fields={[
          { name: "key", label: "Key", type: "select", options: ["resale_capacity.model"], required: true },
          { name: "value", label: "Value", type: "select", options: ["ITEM_BOUND", "POOLED"], required: true },
          REASON,
        ]}
        onDone={reload}
      />
      <MaintenanceSection />
      <h2>Policies</h2>
      <p className="small">Fixed by owner decisions: {(data?.fixed_policies ?? []).join(", ")}</p>
      <DataTable rows={data?.policies ?? []} columns={[{ key: "policy_key", label: "Policy" }, { key: "version", label: "Version" }, { key: "effective_from", label: "Effective from" }]} />
    </>
  );
}

/** Maintenance mode (D-119 item 5): it affects the customer app only, never this panel. */
function MaintenanceSection() {
  const { data, error, reload } = useLoad<Row & { history: Row[] }>("/v1/admin/maintenance");
  return (
    <>
      <h2>Maintenance mode</h2>
      <ErrorNote error={error} />
      <p className="small">
        Now: {data?.active ? "ON" : "off"}
        {data?.active ? ` — "${text(data.message)}"` : ""}. While it is on, the customer app refuses new orders,
        listings, products and sign-ups; orders already running can still finish.
      </p>
      <ActionForm
        label="Switch maintenance"
        path="/v1/admin/maintenance"
        options={{ idempotent: true }}
        fields={[
          { name: "active", label: "On", type: "checkbox" },
          { name: "message", label: "Message users will see (needed to switch on)" },
          REASON,
        ]}
        confirm="Change maintenance mode for every customer?"
        onDone={reload}
      />
      <DataTable
        rows={data?.history ?? []}
        columns={[
          { key: "changed_at", label: "Changed" },
          { key: "active", label: "On" },
          { key: "message", label: "Message" },
          { key: "changed_by", label: "By" },
          { key: "reason", label: "Reason" },
        ]}
      />
    </>
  );
}

export function HealthPage() {
  const { data, error, reload } = useLoad<Row & { checks: Row[] }>("/v1/admin/system-health");
  return (
    <>
      <h1>System health</h1>
      <ErrorNote error={error} />
      <button type="button" onClick={reload}>
        Refresh
      </button>
      {data ? (
        <>
          <DataTable rows={data.checks} columns={[{ key: "name", label: "Check" }, { key: "ok", label: "OK" }]} />
          <DataTable
            rows={[data]}
            columns={[
              { key: "ready", label: "Ready" },
              { key: "outbox_pending", label: "Outbox pending" },
              { key: "outbox_failing", label: "Outbox failing" },
              { key: "outbox_oldest_pending_at", label: "Oldest pending" },
              { key: "audit_chain_head", label: "Audit head" },
            ]}
          />
        </>
      ) : null}
    </>
  );
}

// ---- account -----------------------------------------------------------------------------------
export function AccountPage() {
  const { session, refresh } = useSession();
  const sessions = useLoad<{ items: Row[] }>("/v1/admin/auth/sessions");
  const alerts = useLoad<{ items: Row[] }>("/v1/admin/auth/alerts");
  return (
    <>
      <h1>My account</h1>
      <p>
        Session ends at {text(session?.absolute_expires_at)} at the latest, or after{" "}
        {Math.round((session?.idle_timeout_seconds ?? 900) / 60)} idle minutes.
      </p>
      <h2>Pending recoveries</h2>
      <DataTable
        rows={(session?.pending_recoveries ?? []) as unknown as Row[]}
        columns={[
          { key: "recovery_id", label: "Recovery" },
          { key: "operation", label: "Operation" },
          { key: "effective_at", label: "Effective at" },
        ]}
      />
      {(session?.pending_recoveries ?? []).map((recovery) => (
        <ActionForm
          key={recovery.recovery_id}
          label={`Cancel ${recovery.recovery_id}`}
          path={`/v1/admin/recovery/${enc(recovery.recovery_id)}/cancel`}
          fields={[REASON]}
          onDone={() => void refresh()}
        />
      ))}
      <ActionForm
        label="Change password"
        path="/v1/admin/auth/password"
        fields={[{ name: "new_password", label: "New password", required: true }]}
        onDone={sessions.reload}
      />
      <ActionForm
        label="Sign out every session"
        path="/v1/admin/auth/sessions/revoke-all"
        fields={[]}
        confirm="Sign out every session, including this one?"
        onDone={() => void refresh()}
      />
      <h2>Sessions</h2>
      <DataTable
        rows={sessions.data?.items ?? []}
        columns={[
          { key: "session_id", label: "Session" },
          { key: "created_at", label: "Signed in" },
          { key: "last_seen_at", label: "Last seen" },
          { key: "revoked_at", label: "Ended" },
          { key: "revoke_reason", label: "Why" },
          { key: "current", label: "This one" },
        ]}
      />
      <h2>Security alerts</h2>
      <DataTable
        rows={alerts.data?.items ?? []}
        columns={[
          { key: "alert_type", label: "Alert" },
          { key: "channel", label: "Channel" },
          { key: "created_at", label: "At" },
        ]}
      />
    </>
  );
}
