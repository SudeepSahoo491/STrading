/**
 * The work queues and read views: payment reviews, orders, refunds, moderation, reports,
 * reviews, fraud, behaviour, referral accountability, Customer Care, the Message Box and the
 * per-user ledgers (PDF §35, §59; A-002). Every action posts to admin-api, which decides.
 */

import { useState } from "react";
import { useParams } from "react-router";

import { query } from "../api/client";
import type { Row } from "../api/types";
import {
  ActionForm,
  type Column,
  DataTable,
  ErrorNote,
  EvidenceButton,
  PagedTable,
  REASON,
  RowAction,
  text,
  useLoad,
} from "../components/ui";

const enc = encodeURIComponent;

// ---- dashboard ---------------------------------------------------------------------------------
export function DashboardPage() {
  const { data, error } = useLoad<Record<string, number | string | null>>("/v1/admin/dashboard");
  return (
    <section>
      <h1>Dashboard</h1>
      <ErrorNote error={error} />
      {data ? (
        <dl className="cards">
          {Object.entries(data).map(([key, value]) => (
            <div key={key}>
              <dt>{key.replaceAll("_", " ")}</dt>
              <dd>{text(value)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </section>
  );
}

// ---- payments (§15–§18) --------------------------------------------------------------------------
const caseLink = (row: Row) => `/verification/${enc(String(row.case_id))}`;
const orderLink = (row: Row) => `/orders/${enc(String(row.order_id))}`;

export function VerificationPage() {
  const [status, setStatus] = useState("OPEN");
  return (
    <>
      <h1>Payment reviews</h1>
      <p className="small">
        Evidence is not proof of payment. You decide every case; there is no second approval.
      </p>
      <label>
        Status
        <select value={status} onChange={(event) => setStatus(event.target.value)}>
          {["OPEN", "AWAITING_EVIDENCE", "APPROVED", "REJECTED", "CANCELLED", ""].map((s) => (
            <option key={s} value={s}>
              {s || "Any"}
            </option>
          ))}
        </select>
      </label>
      <PagedTable
        path={`/v1/admin/verification${query({ status })}`}
        columns={[
          { key: "case_id", label: "Case", link: caseLink },
          { key: "order_id", label: "Order", link: orderLink },
          { key: "status", label: "Status" },
          { key: "reasons", label: "Reasons" },
          { key: "detected_paid_amount", label: "Paid (detected)" },
          { key: "payment_shortfall", label: "Shortfall" },
          { key: "opened_at", label: "Opened" },
        ]}
      />
    </>
  );
}

export function ReviewCasePage() {
  const { caseId = "" } = useParams();
  const { data, error, reload } = useLoad<{ case: Row; order: Row & { evidence: Row[] } }>(
    `/v1/admin/payment-review-cases/${enc(caseId)}`,
  );
  return (
    <section>
      <h1>Payment review {caseId}</h1>
      <ErrorNote error={error} />
      {data ? (
        <>
          <DataTable
            rows={[data.case]}
            columns={[
              { key: "status", label: "Status" },
              { key: "reasons", label: "Reasons" },
              { key: "requested_party", label: "Requested from" },
              { key: "detected_paid_amount", label: "Paid (detected)" },
              { key: "payment_shortfall", label: "Shortfall" },
            ]}
          />
          <h2>Order {text(data.order.order_id)}</h2>
          <DataTable
            rows={[data.order]}
            columns={[
              { key: "status", label: "Status" },
              { key: "amount", label: "Amount" },
              { key: "buyer_id", label: "Buyer" },
              { key: "seller_id", label: "Seller" },
            ]}
          />
          <h2>Evidence (OCR readings and integrity signals; never proof)</h2>
          <DataTable
            rows={data.order.evidence}
            columns={[
              { key: "evidence_id", label: "Evidence" },
              { key: "role", label: "Party" },
              { key: "amount_claimed", label: "Amount claimed" },
              { key: "utr_reference", label: "UTR" },
              { key: "ocr", label: "OCR" },
              { key: "integrity", label: "Integrity" },
            ]}
          />
          {data.order.evidence.map((row) => (
            <EvidenceButton key={String(row.evidence_id)} evidenceId={String(row.evidence_id)} />
          ))}
          <ActionForm
            label="Verify payment"
            path={`/v1/admin/payment-review-cases/${enc(caseId)}/decision`}
            options={{ idempotent: true }}
            fields={[
              { name: "decision", label: "Decision", type: "select", options: ["VERIFY", "REJECT"], required: true },
              { name: "amount_received_paise", label: "Amount received (paise)", type: "number" },
              REASON,
            ]}
            confirm="Record this decision? Verifying completes the order."
            onDone={reload}
          />
          <ActionForm
            label="Request more evidence"
            path={`/v1/admin/payment-review-cases/${enc(caseId)}/request-evidence`}
            fields={[
              { name: "party", label: "From", type: "select", options: ["BUYER", "SELLER"], required: true },
              { name: "note", label: "What is needed", type: "textarea", required: true },
            ]}
            onDone={reload}
          />
        </>
      ) : null}
    </section>
  );
}

export function OrdersPage() {
  const [user, setUser] = useState("");
  return (
    <>
      <h1>Orders</h1>
      <label>
        User ID
        <input value={user} onChange={(event) => setUser(event.target.value)} />
      </label>
      <PagedTable
        path={`/v1/admin/orders${query({ user_id: user || undefined })}`}
        columns={[
          { key: "order_id", label: "Order", link: orderLink },
          { key: "status", label: "Status" },
          { key: "amount", label: "Amount" },
          { key: "buyer_id", label: "Buyer" },
          { key: "seller_id", label: "Seller" },
          { key: "created_at", label: "Created" },
        ]}
      />
    </>
  );
}

export function OrderPage() {
  const { orderId = "" } = useParams();
  const { data, error, reload } = useLoad<Row & { history: Row[]; evidence: Row[] }>(
    `/v1/admin/orders/${enc(orderId)}`,
  );
  return (
    <section>
      <h1>Order {orderId}</h1>
      <ErrorNote error={error} />
      {data ? (
        <>
          <DataTable
            rows={[data]}
            columns={[
              { key: "status", label: "Status" },
              { key: "amount", label: "Amount" },
              { key: "purchase_reward", label: "Reward (snapshot)" },
              { key: "settlement", label: "Settlement" },
              { key: "payment", label: "Payment" },
            ]}
          />
          {data.evidence.map((row) => (
            <EvidenceButton key={String(row.evidence_id)} evidenceId={String(row.evidence_id)} />
          ))}
          <ActionForm
            label="Run automatic verification again"
            path={`/v1/admin/orders/${enc(orderId)}/verification/run`}
            fields={[]}
            onDone={reload}
          />
          <h2>History</h2>
          <DataTable
            rows={data.history}
            columns={[
              { key: "from_status", label: "From" },
              { key: "to_status", label: "To" },
              { key: "reason", label: "Reason" },
              { key: "created_at", label: "At" },
            ]}
          />
          <ActionForm
            label="Open review (a party asked)"
            path={`/v1/admin/orders/${enc(orderId)}/open-review`}
            fields={[REASON]}
            onDone={reload}
          />
          <ActionForm
            label="Freeze order and settlement"
            path="/v1/admin/freezes"
            options={{ idempotent: true }}
            fields={[
              { name: "subject_type", label: "Subject", type: "select", options: ["ORDER", "SETTLEMENT"], required: true },
              { name: "subject_id", label: "Order ID", required: true },
              { name: "action", label: "Action", type: "select", options: ["FREEZE", "UNFREEZE"], required: true },
              REASON,
            ]}
            onDone={reload}
          />
          <ActionForm
            label="Cancel order"
            path={`/v1/admin/orders/${enc(orderId)}/cancel`}
            options={{ idempotent: true }}
            fields={[
              {
                name: "reason_code",
                label: "Reason code",
                type: "select",
                options: ["SELLER_EVIDENCE_MISSING", "STAFF_DECISION"],
                required: true,
              },
              REASON,
            ]}
            confirm="Cancel this order?"
            onDone={reload}
          />
          <ActionForm
            label="Mark false UTR (buyer)"
            path={`/v1/admin/orders/${enc(orderId)}/false-utr`}
            fields={[REASON]}
            onDone={reload}
          />
        </>
      ) : null}
    </section>
  );
}

// ---- refunds and disputes (§38, §64) -----------------------------------------------------------
export function RefundsPage() {
  return (
    <>
      <h1>Refunds and pricing disputes</h1>
      <ActionForm
        label="Open a case from the buyer's ticket"
        path="/v1/admin/refunds"
        options={{ idempotent: true }}
        fields={[
          { name: "ticket_id", label: "Ticket ID", required: true },
          { name: "order_id", label: "Order ID", required: true },
          { name: "kind", label: "Kind", type: "select", options: ["REFUND", "PRICING_DISPUTE"], required: true },
          REASON,
        ]}
      />
      <PagedTable
        path="/v1/admin/refunds"
        columns={[
          { key: "refund_id", label: "Case", link: (row) => `/refunds/${enc(String(row.refund_id))}` },
          { key: "kind", label: "Kind" },
          { key: "status", label: "Status" },
          { key: "order_id", label: "Order", link: orderLink },
          { key: "refund_amount", label: "Refund" },
          { key: "created_at", label: "Opened" },
        ]}
      />
      <h2>Refund obligations</h2>
      <PagedTable
        path="/v1/admin/refund-obligations"
        columns={LEDGER_COLUMNS}
      />
      <ActionForm
        label="Settle a refund obligation"
        path="/v1/admin/refund-obligations/settle"
        options={{ idempotent: true }}
        confirm="This records a settlement against the seller's obligation. Money moves outside the app."
        fields={SETTLE_FIELDS}
      />
      <RowAction
        label="Reverse an obligation entry"
        idLabel="Entry ID"
        path={(id) => `/v1/admin/refund-obligations/${id}/reverse`}
        confirm="This adds a reversing entry. The original stays in the ledger."
      />
    </>
  );
}

// ---- false UTR and penalties (D-076 item 4: the admin enters the exact amount) ------------------
const LEDGER_COLUMNS: Column[] = [
  { key: "entry_id", label: "Entry" },
  { key: "user_id", label: "User" },
  { key: "entry_type", label: "Type" },
  { key: "amount", label: "Amount" },
  { key: "reason", label: "Reason" },
  { key: "created_at", label: "At" },
];
const SETTLE_FIELDS = [
  { name: "user_id", label: "User ID", required: true },
  { name: "amount_paise", label: "Amount (paise)", type: "number" as const, required: true },
  REASON,
];

export function PenaltiesPage() {
  return (
    <>
      <h1>False UTR & penalties</h1>
      <h2>Incidents</h2>
      <PagedTable
        path="/v1/admin/false-utr-incidents"
        columns={[
          { key: "incident_id", label: "Incident" },
          { key: "user_id", label: "User" },
          { key: "incident_no", label: "No." },
          { key: "attempted_amount", label: "Attempted" },
          { key: "reason", label: "Reason" },
          { key: "created_at", label: "At" },
        ]}
      />
      <h2>Penalties</h2>
      <PagedTable path="/v1/admin/penalties" columns={LEDGER_COLUMNS} />
      <ActionForm
        label="Set the exact penalty"
        path="/v1/admin/penalties"
        options={{ idempotent: true }}
        confirm="This adds the penalty to the user's separate account obligation."
        fields={[
          { name: "incident_id", label: "Incident ID", required: true },
          { name: "amount_paise", label: "Amount (paise)", type: "number", required: true },
          REASON,
        ]}
      />
      <RowAction
        label="No penalty"
        idLabel="Incident ID"
        path={(id) => `/v1/admin/penalties/incidents/${id}/no-penalty`}
      />
      <ActionForm
        label="Settle a penalty"
        path="/v1/admin/penalties/settlements"
        options={{ idempotent: true }}
        confirm="This records a settlement against the user's penalty obligation."
        fields={SETTLE_FIELDS}
      />
      <RowAction
        label="Reverse a penalty entry"
        idLabel="Entry ID"
        path={(id) => `/v1/admin/penalties/${id}/reverse`}
        confirm="This adds a reversing entry. The original stays in the ledger."
      />
    </>
  );
}

export function RefundPage() {
  const { refundId = "" } = useParams();
  const { data, error, reload } = useLoad<Row & { events: Row[]; holds: Row[] }>(
    `/v1/admin/refunds/${enc(refundId)}`,
  );
  const base = `/v1/admin/refunds/${enc(refundId)}`;
  const amount = { name: "amount_paise", label: "Amount (paise)", type: "number" as const, required: true };
  return (
    <section>
      <h1>Case {refundId}</h1>
      <ErrorNote error={error} />
      {data ? (
        <>
          <DataTable
            rows={[data]}
            columns={[
              { key: "kind", label: "Kind" },
              { key: "status", label: "Status" },
              { key: "order_id", label: "Order" },
              { key: "refund_amount", label: "Refund" },
            ]}
          />
          <h2>Events</h2>
          <DataTable
            rows={data.events}
            columns={[
              { key: "event_code", label: "Event" },
              { key: "to_status", label: "Status" },
              { key: "created_at", label: "At" },
            ]}
          />
          <ActionForm label="Hold seller-side amount" path={`${base}/hold`} options={{ idempotent: true }} fields={[amount, REASON]} onDone={reload} />
          <ActionForm label="Release hold" path={`${base}/release-hold`} fields={[REASON]} onDone={reload} />
          <ActionForm
            label="Instruct the seller to refund"
            path={`${base}/instruct`}
            options={{ idempotent: true }}
            fields={[amount, REASON, { name: "note", label: "Note to the seller", type: "textarea" }]}
            onDone={reload}
          />
          <ActionForm
            label="Verify the seller's refund evidence"
            path={`${base}/verify-evidence`}
            fields={[{ name: "accept", label: "Accept", type: "checkbox" }, REASON]}
            onDone={reload}
          />
          <ActionForm label="Record seller default" path={`${base}/seller-default`} options={{ idempotent: true }} fields={[REASON]} onDone={reload} />
          <ActionForm label="Reject the case" path={`${base}/reject`} fields={[REASON]} onDone={reload} />
        </>
      ) : null}
    </section>
  );
}

// ---- moderation, reports, reviews, fraud -------------------------------------------------------
export function ModerationPage() {
  return (
    <>
      <h1>Moderation queue</h1>
      <PagedTable
        path="/v1/admin/products?moderation_status=PENDING"
        columns={[
          { key: "product_id", label: "Product" },
          { key: "title", label: "Title" },
          { key: "creator_id", label: "Creator" },
          { key: "product_type", label: "Type" },
          { key: "created_at", label: "Created" },
        ]}
      />
      <ModerationDecision />
      <PagedTable
        title="Listings"
        path="/v1/admin/listings"
        columns={[
          { key: "listing_id", label: "Listing" },
          { key: "status", label: "Status" },
          { key: "price", label: "Price" },
          { key: "seller_id", label: "Seller" },
        ]}
      />
    </>
  );
}

function ModerationDecision() {
  const [product, setProduct] = useState("");
  return (
    <div>
      <label>
        Product ID
        <input value={product} onChange={(event) => setProduct(event.target.value)} />
      </label>
      {product ? (
        <ActionForm
          label="Decide"
          path={`/v1/admin/moderation/${enc(product)}/decision`}
          fields={[{ name: "decision", label: "Decision", type: "select", options: ["APPROVED", "REJECTED"], required: true }, REASON]}
        />
      ) : null}
    </div>
  );
}

export function ReportsPage() {
  return (
    <>
      <h1>Product reports</h1>
      <p className="small">A report never punishes anyone by itself (§11).</p>
      <PagedTable
        path="/v1/admin/reports"
        columns={[
          { key: "report_id", label: "Report" },
          { key: "product_id", label: "Product" },
          { key: "category", label: "Category" },
          { key: "reason", label: "Reason" },
          { key: "status", label: "Status" },
          { key: "case_id", label: "Case" },
        ]}
      />
      <CaseAction />
    </>
  );
}

function CaseAction() {
  const [caseId, setCaseId] = useState("");
  return (
    <div>
      <label>
        Case ID
        <input value={caseId} onChange={(event) => setCaseId(event.target.value)} />
      </label>
      {caseId ? (
        <ActionForm
          label="Act on the report case"
          path={`/v1/admin/reports/${enc(caseId)}/action`}
          fields={[
            { name: "action", label: "Action", type: "select", options: ["ESCALATE", "CLOSE"], required: true },
            { name: "status", label: "Escalate to", type: "select", options: ["UNDER_REVIEW", "ACTION_REQUIRED"] },
            { name: "blocking", label: "Blocking (hold listings)", type: "checkbox" },
            { name: "outcome", label: "Close as", type: "select", options: ["RESOLVED", "REJECTED"] },
            {
              name: "block_product",
              label: "Block the product: cancel its listings and send this reason to the seller",
              type: "checkbox",
            },
            REASON,
          ]}
        />
      ) : null}
    </div>
  );
}

export function ReviewsPage() {
  const [review, setReview] = useState("");
  return (
    <>
      <h1>Reviews</h1>
      <p className="small">Never hide a review for being negative (§74).</p>
      <PagedTable
        path="/v1/admin/reviews"
        columns={[
          { key: "review_id", label: "Review" },
          { key: "product_id", label: "Product" },
          { key: "rating", label: "Rating" },
          { key: "body", label: "Text" },
          { key: "status", label: "Status" },
        ]}
      />
      <label>
        Review ID
        <input value={review} onChange={(event) => setReview(event.target.value)} />
      </label>
      {review ? (
        <>
          <ActionForm
            label="Hide review"
            path={`/v1/admin/reviews/${enc(review)}/hide`}
            fields={[
              {
                name: "reason_code",
                label: "Reason code",
                type: "select",
                options: ["SPAM", "ABUSIVE_LANGUAGE", "PERSONAL_DATA", "ILLEGAL_CONTENT", "OFF_TOPIC", "MANIPULATION"],
                required: true,
              },
              REASON,
            ]}
          />
          <ActionForm label="Unhide review" path={`/v1/admin/reviews/${enc(review)}/unhide`} fields={[REASON]} />
        </>
      ) : null}
    </>
  );
}

export function FraudPage() {
  const [caseId, setCaseId] = useState("");
  return (
    <>
      <h1>Fraud</h1>
      <p className="small">Signals are inputs to human review, never punishments by themselves.</p>
      <PagedTable
        title="Signals"
        path="/v1/admin/fraud"
        columns={[
          { key: "signal_code", label: "Signal" },
          { key: "severity", label: "Severity" },
          { key: "user_id", label: "User" },
          { key: "order_id", label: "Order" },
          { key: "created_at", label: "At" },
        ]}
      />
      <PagedTable
        title="Risk reviews"
        path="/v1/admin/risk-reviews"
        columns={[
          { key: "case_id", label: "Case" },
          { key: "reason_code", label: "Reason" },
          { key: "risk_class", label: "Risk" },
          { key: "status", label: "Status" },
        ]}
      />
      <label>
        Risk review case ID
        <input value={caseId} onChange={(event) => setCaseId(event.target.value)} />
      </label>
      {caseId ? (
        <ActionForm
          label="Decide listing review"
          path={`/v1/admin/risk-reviews/${enc(caseId)}/decision`}
          fields={[{ name: "approve", label: "Approve", type: "checkbox" }, REASON]}
        />
      ) : null}
    </>
  );
}

// ---- behaviour and referral accountability (§21A, D-076) ----------------------------------------
export function BehaviourPage() {
  const [user, setUser] = useState("");
  return (
    <>
      <h1>Behaviour</h1>
      <PagedTable
        title="Intervention cases (4.0 floor)"
        path="/v1/admin/intervention-cases?status=OPEN"
        columns={[
          { key: "case_id", label: "Case" },
          { key: "user_id", label: "User", link: (row) => `/users/${enc(String(row.user_id))}` },
          { key: "points_at_trigger", label: "Points (tenths)" },
          { key: "created_at", label: "Opened" },
        ]}
      />
      <label>
        User ID
        <input value={user} onChange={(event) => setUser(event.target.value)} />
      </label>
      {user ? (
        <>
          <ActionForm
            label="Restore points (first time exactly +0.5)"
            path={`/v1/admin/behaviour/${enc(user)}/restore`}
            fields={[
              { name: "case_id", label: "Case ID", required: true },
              { name: "amount_tenths", label: "Amount (tenths)", type: "number", required: true },
              REASON,
            ]}
          />
          <ActionForm
            label="Keep restricted"
            path={`/v1/admin/behaviour/${enc(user)}/keep-restricted`}
            fields={[{ name: "case_id", label: "Case ID", required: true }, REASON]}
          />
        </>
      ) : null}
    </>
  );
}

export function ReferralAccountabilityPage() {
  const [caseId, setCaseId] = useState("");
  return (
    <>
      <h1>Referral accountability</h1>
      <PagedTable
        path="/v1/admin/referral-accountability"
        columns={[
          { key: "case_id", label: "Case" },
          { key: "referrer_id", label: "Referrer", link: (row) => `/users/${enc(String(row.referrer_id))}` },
          { key: "rule_code", label: "Rule" },
          { key: "qualifying_count", label: "Count" },
          { key: "status", label: "Status" },
        ]}
      />
      <label>
        Case ID
        <input value={caseId} onChange={(event) => setCaseId(event.target.value)} />
      </label>
      {caseId ? (
        <ActionForm
          label="Decide"
          path={`/v1/admin/referral-accountability/${enc(caseId)}/decision`}
          fields={[
            { name: "lift_restriction", label: "Lift the freeze", type: "checkbox" },
            { name: "unblock_link", label: "Unblock the referral link", type: "checkbox" },
            REASON,
          ]}
        />
      ) : null}
    </>
  );
}

// ---- Customer Care and the Message Box ---------------------------------------------------------
export function SupportPage() {
  return (
    <>
      <h1>Customer Care</h1>
      <PagedTable
        path="/v1/admin/support?status=OPEN"
        columns={[
          { key: "ticket_id", label: "Ticket", link: (row) => `/support/${enc(String(row.ticket_id))}` },
          { key: "category", label: "Category" },
          { key: "subject", label: "Subject" },
          { key: "priority", label: "Priority" },
          { key: "status", label: "Status" },
          { key: "last_message_at", label: "Last message" },
        ]}
      />
    </>
  );
}

export function TicketPage() {
  const { ticketId = "" } = useParams();
  const { data, error, reload } = useLoad<Row & { messages: (Row & { revisions: Row[] })[] }>(
    `/v1/admin/support/tickets/${enc(ticketId)}`,
  );
  const base = `/v1/admin/support/tickets/${enc(ticketId)}`;
  return (
    <section>
      <h1>Ticket {ticketId}</h1>
      <ErrorNote error={error} />
      {data ? (
        <>
          <p>
            {text(data.subject)} · {text(data.status)} · {text(data.priority)}
          </p>
          <ol className="messages">
            {data.messages.map((message) => {
              const latest = message.revisions[message.revisions.length - 1];
              return (
                <li key={String(message.message_id)}>
                  <strong>{message.author_type === "STAFF" ? "Customer Care" : "User"}</strong>
                  {/* Rendered as text: user content can never inject markup (XSS, §49). */}
                  <p className="body">{text(latest?.body)}</p>
                  {message.revisions.length > 1 ? <span className="small">edited</span> : null}
                </li>
              );
            })}
          </ol>
          <ActionForm
            label="Reply"
            path={`${base}/messages`}
            fields={[
              { name: "body", label: "Message", type: "textarea", required: true },
              { name: "status_after", label: "Then", type: "select", options: ["AWAITING_USER", "IN_PROGRESS", "RESOLVED"] },
            ]}
            onDone={reload}
          />
          <ActionForm
            label="Set status"
            path={`${base}/status`}
            fields={[
              { name: "status", label: "Status", type: "select", options: ["IN_PROGRESS", "AWAITING_USER", "RESOLVED", "CLOSED"], required: true },
              REASON,
            ]}
            onDone={reload}
          />
          <ActionForm
            label="Set priority"
            path={`${base}/priority`}
            fields={[
              { name: "priority", label: "Priority", type: "select", options: ["LOW", "NORMAL", "HIGH", "URGENT"], required: true },
              REASON,
            ]}
            onDone={reload}
          />
        </>
      ) : null}
    </section>
  );
}

export function MessagesPage() {
  const { data } = useLoad<{ alerts: Row[]; broadcasts: string[] }>(
    "/v1/admin/notification-templates",
  );
  return (
    <>
      <h1>Message Box</h1>
      <p className="small">Read-only messages in the user's Message Box. Push is not sent from here.</p>
      <ActionForm
        label="Send a targeted alert"
        path="/v1/admin/alerts"
        fields={[
          { name: "user_id", label: "User ID", required: true },
          {
            name: "template_code",
            label: "Template",
            type: "select",
            options: (data?.alerts ?? []).map((t) => String(t.code)),
            required: true,
          },
          REASON,
        ]}
      />
      <ActionForm
        label="Send a broadcast"
        path="/v1/admin/broadcasts"
        fields={[
          { name: "template_code", label: "Type", type: "select", options: data?.broadcasts ?? [], required: true },
          { name: "title", label: "Title", required: true },
          { name: "body", label: "Text", type: "textarea", required: true },
          REASON,
        ]}
      />
      <PagedTable
        title="Alerts"
        path="/v1/admin/alerts"
        columns={[
          { key: "alert_id", label: "Alert" },
          { key: "user_id", label: "User" },
          { key: "title", label: "Title" },
          { key: "created_at", label: "Sent" },
        ]}
      />
      <PagedTable
        title="Broadcasts"
        path="/v1/admin/broadcasts"
        columns={[
          { key: "broadcast_id", label: "Broadcast" },
          { key: "title", label: "Title" },
          { key: "recipient_count", label: "Recipients" },
          { key: "created_at", label: "Sent" },
        ]}
      />
    </>
  );
}

// ---- users and per-user ledgers (A-002) -----------------------------------------------------------
export function UsersPage() {
  const [q, setQ] = useState("");
  return (
    <>
      <h1>Users</h1>
      <label>
        Search (user ID or username)
        <input value={q} onChange={(event) => setQ(event.target.value)} />
      </label>
      <PagedTable
        path={`/v1/admin/users${query({ q: q.length >= 2 ? q : undefined })}`}
        columns={[
          { key: "user_id", label: "User", link: (row) => `/users/${enc(String(row.user_id))}` },
          { key: "username", label: "Username" },
          { key: "status", label: "Status" },
          { key: "phone_last4", label: "Phone (last 4)" },
          { key: "created_at", label: "Joined" },
        ]}
      />
    </>
  );
}

const LEDGERS: { title: string; path: string; columns: Column[] }[] = [
  { title: "Orders", path: "/v1/admin/orders", columns: [
    { key: "order_id", label: "Order", link: orderLink }, { key: "status", label: "Status" }, { key: "amount", label: "Amount" }] },
  { title: "Rewards", path: "/v1/admin/rewards", columns: [
    { key: "entry_id", label: "Entry" }, { key: "entry_type", label: "Type" }, { key: "amount", label: "Amount" }, { key: "created_at", label: "At" }] },
  { title: "Commissions", path: "/v1/admin/commissions", columns: [
    { key: "commission_id", label: "Commission" }, { key: "amount", label: "Amount" }, { key: "created_at", label: "At" }] },
  { title: "Recorded adjustments", path: "/v1/admin/adjustments", columns: [
    { key: "adjustment_id", label: "Adjustment" }, { key: "kind", label: "Kind" }, { key: "amount", label: "Amount" }, { key: "reason", label: "Reason" }] },
  { title: "Behaviour", path: "/v1/admin/behaviour", columns: [
    { key: "rule_code", label: "Rule" }, { key: "points_change", label: "Change (tenths)" }, { key: "points_after", label: "After" }, { key: "created_at", label: "At" }] },
  { title: "Licences", path: "/v1/admin/licenses", columns: [
    { key: "licence_id", label: "Licence" }, { key: "status", label: "Status" }, { key: "product_id", label: "Product" }] },
  { title: "Owned Things", path: "/v1/admin/owned-items", columns: [
    { key: "product_id", label: "Product" }, { key: "access_status", label: "Access" }, { key: "created_at", label: "Since" }] },
  { title: "Support tickets", path: "/v1/admin/support", columns: [
    { key: "ticket_id", label: "Ticket" }, { key: "subject", label: "Subject" }, { key: "status", label: "Status" }] },
];

export function UserPage() {
  const { userId = "" } = useParams();
  const { data, error, reload } = useLoad<Row>(`/v1/admin/users/${enc(userId)}`);
  const [side, setSide] = useState("INCOME");
  const [phone, setPhone] = useState<string | null>(null);
  return (
    <section>
      <h1>User {userId}</h1>
      <ErrorNote error={error} />
      {data ? (
        <DataTable
          rows={[data]}
          columns={[
            { key: "username", label: "Username" },
            { key: "status", label: "Status" },
            { key: "behaviour_points", label: "Behaviour" },
            { key: "capacity", label: "Recorded capacity" },
            { key: "purchase_rewards_total", label: "Rewards" },
            { key: "commission_total", label: "Commission" },
            { key: "outstanding_penalty", label: "Penalty due" },
            { key: "refund_obligation", label: "Refund obligation" },
          ]}
        />
      ) : null}
      <ActionForm
        label="Reveal the full phone number (audited)"
        path={`/v1/admin/users/${enc(userId)}/reveal-phone`}
        fields={[REASON]}
        onDone={(result) => setPhone(String((result as { phone: string }).phone))}
      />
      {phone ? <p>Phone: {phone}</p> : null}
      <ActionForm
        label="Block this phone"
        path={`/v1/admin/users/${enc(userId)}/phone-block`}
        options={{ idempotent: true }}
        confirm="This stops this phone number from signing in. It can be lifted later."
        fields={[REASON]}
      />
      <ActionForm
        label="Lift the phone block"
        path={`/v1/admin/users/${enc(userId)}/phone-block/lift`}
        options={{ idempotent: true }}
        fields={[REASON]}
      />
      <ActionForm
        label="Freeze, block or restore the account"
        path="/v1/admin/freezes"
        options={{ idempotent: true }}
        fields={[
          { name: "subject_type", label: "Subject", type: "select", options: ["USER"], required: true },
          { name: "subject_id", label: "User ID", required: true },
          { name: "action", label: "Action", type: "select", options: ["FREEZE", "UNFREEZE", "BLOCK", "UNBLOCK"], required: true },
          REASON,
        ]}
        onDone={reload}
      />
      <ActionForm
        label="Rename username"
        path={`/v1/admin/users/${enc(userId)}/username`}
        fields={[{ name: "new_username", label: "New username", required: true }, REASON]}
        onDone={reload}
      />
      <h2>Balance Record (as the user sees it)</h2>
      <label>
        Tab
        <select value={side} onChange={(event) => setSide(event.target.value)}>
          <option value="INCOME">Income</option>
          <option value="EXPENSE">Expense</option>
        </select>
      </label>
      <BalanceRecord userId={userId} side={side} />
      {LEDGERS.map((ledger) => (
        <PagedTable
          key={ledger.title}
          title={ledger.title}
          path={`${ledger.path}${query({ user_id: userId })}`}
          columns={ledger.columns}
        />
      ))}
    </section>
  );
}

function BalanceRecord({ userId, side }: { userId: string; side: string }) {
  const { data, error } = useLoad<{ items: Row[]; remaining_shown: boolean }>(
    `/v1/admin/users/${enc(userId)}/balance-record${query({ side })}`,
  );
  return (
    <>
      <ErrorNote error={error} />
      {data && !data.remaining_shown ? (
        <p className="small">Pooled capacity is not legally enabled: no remaining value is shown.</p>
      ) : null}
      <DataTable
        rows={data?.items ?? []}
        columns={[
          { key: "description", label: "Event" },
          { key: "signed_amount", label: "Amount" },
          { key: "occurred_at", label: "At" },
          { key: "remaining_selling_capacity", label: "Remaining selling capacity" },
        ]}
      />
    </>
  );
}
