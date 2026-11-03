"""D-109: the owner's Terms & Conditions and Privacy Policy as a versioned policy.

The texts are the owner's, word for word, including the bracketed contact details the owner has
yet to supply. They live in the append-only ``core.policy_versions`` as ``legal.documents``, so a
text can only change as a new version. This migration does not publish ``consent.requirements``:
which documents gate which capability stays a runtime policy, and the app fails closed until it
is published (D-031).

Revision ID: 0017_legal_documents
Revises: 0016_android_admin_sessions
Create Date: 2026-11-01
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_legal_documents"
down_revision: str | None = "0016_android_admin_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VERSION = "2026-11-01"

TERMS = """**Last updated: 1 November 2026**

Welcome to STrading. By creating an account or using the STrading application, you agree to the following terms.

### 1. Our Platform
STrading provides a digital marketplace where users can discover products, interact with other users, buy and sell products, and manage orders. Unless a listing explicitly identifies STrading as the seller, the sale is between the buyer and the respective seller.

### 2. User Responsibilities
You agree to provide accurate information, maintain the security of your account, and use the platform lawfully. You must not post misleading listings, submit false payment evidence, engage in fraud, harass other users, or misuse platform features.

### 3. Orders and Payments
Orders are subject to the applicable listing details, availability and order confirmation.

Payments are made outside the STrading application using the payment method shown for the relevant order. STrading does not provide an integrated payment gateway. Buyers may be required to submit a transaction reference or payment screenshot for manual verification.

Submitting payment proof does not automatically mean that payment has been confirmed. Order progress depends on the applicable verification and approval process.

Never share your UPI PIN, banking password, card PIN or OTP with another user or anyone claiming to represent STrading.

### 4. Disputes, Refunds and Moderation
Order problems, payment disputes, refund requests and reports can be submitted through the available support facilities. STrading may review relevant records and take appropriate action under its policies and applicable law.

### 5. Account Restrictions
We may investigate suspected fraud, abuse, false information or violations of these terms. Depending on the findings, we may restrict or suspend relevant account features, subject to applicable law and appropriate review.

### 6. Platform Availability
We work to keep STrading reliable and secure, but uninterrupted availability cannot be guaranteed. We may update or temporarily suspend features for maintenance, security or operational reasons.

### 7. Changes and Contact
We may update these terms when our services or legal requirements change. Material changes will be communicated appropriately.

For assistance or complaints, contact:

**STrading Support:** [Support Email]
**Grievance Officer:** [Name and Contact Details]

These terms are governed by applicable laws of India. Nothing in these terms removes rights that consumers have under applicable law.

By selecting **Accept & Continue**, you confirm that you have read and agree to these Terms & Conditions."""  # noqa: E501

PRIVACY = """**Last updated: 1 November 2026**

Your privacy matters to us. This policy explains how STrading collects, uses, stores and shares information when you use our application.

### 1. Information We Collect
Depending on how you use STrading, we may collect:

- **Account information:** Name, phone number, email address and profile details.
- **Transaction information:** Listings, orders, payment references, submitted payment screenshots and order history.
- **Communication information:** Messages, support requests, complaints and feedback.
- **Technical information:** Device details, application logs, diagnostic information and security-related records.

### 2. How We Use Your Information
We use information to:

- Create and manage accounts.
- Enable buying, selling and order management.
- Verify submitted payment evidence.
- Prevent fraud and investigate suspicious activity.
- Provide customer support and resolve disputes.
- Maintain application security and improve our services.
- Meet applicable legal and regulatory obligations.

### 3. When Information Is Shared
We may share relevant information with:

- Buyers and sellers when necessary to complete an order.
- Authorised STrading staff for support, verification, moderation and security.
- Trusted service providers that help operate our application, infrastructure and storage.
- Government or legal authorities when required by law.

We do not sell your personal information.

### 4. Payment Information
Payments are completed outside the STrading application. We may receive transaction references and screenshots submitted for verification.

Never upload your UPI PIN, password, OTP, complete card credentials or unrelated banking information. Please hide unrelated personal or financial details before submitting a screenshot.

### 5. Data Security and Retention
We use appropriate safeguards designed to protect your information against unauthorised access, misuse, alteration and disclosure.

We retain information only for as long as reasonably necessary for providing our services, maintaining transaction records, resolving disputes, security and legal obligations. Information may be deleted or anonymised when it is no longer required, subject to applicable law.

### 6. Your Choices and Requests
You may contact us to request access to, correction of or deletion of your personal information, or to withdraw consent where applicable. Certain transaction, security or legally required records may need to be retained.

### 7. Contact and Privacy Complaints
For privacy questions, data-related requests or complaints, contact:

**STrading Privacy Support:** [Privacy Email]
**Grievance Officer:** [Name and Contact Details]
**Business Address:** [Registered Business Address]

We will review and respond to requests in accordance with applicable law.

By continuing to use STrading, you acknowledge that you have read this Privacy Policy."""  # noqa: E501

PARAMS = {
    "documents": {
        "TERMS": {"version": VERSION, "title": "Terms & Conditions", "body": TERMS},
        "PRIVACY": {"version": VERSION, "title": "Privacy Policy", "body": PRIVACY},
    }
}


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "
            "approved_by, reason) VALUES ('legal.documents', 1, CAST(:params AS jsonb), now(), "
            "'owner', 'The owner''s Terms & Conditions and Privacy Policy (D-109)') "
            "ON CONFLICT DO NOTHING"
        ),
        {"params": json.dumps(PARAMS, sort_keys=True)},
    )


def downgrade() -> None:
    """Nothing to undo: ``core.policy_versions`` is append-only, and the upgrade tolerates the
    row already being there."""
