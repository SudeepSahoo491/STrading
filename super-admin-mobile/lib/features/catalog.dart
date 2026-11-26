/// Every Super Admin queue, record and action on admin-api, as data (P11A, D-106). The screens are
/// generic, so a rule lives in one place and the app only ever shows server data and posts forms.
/// Showing or hiding something here is not a control: admin-api authorizes every call, and it
/// alone decides when step-up is needed. `test/catalog_test.dart` proves against the OpenAPI
/// contract that no operation is missing.
library;

/// `money` is rupees typed by a person and sent as whole paise; `signedMoney` may be negative.
enum FieldKind {
  text,
  number,
  money,
  signedMoney,
  checkbox,
  multiline,
  select,
  dateTime,
  reversals,
  secret,
}

class FieldSpec {
  const FieldSpec(
    this.name,
    this.label, {
    this.kind = FieldKind.text,
    this.options = const [],
    this.required = false,
  });

  final String name;
  final String label;
  final FieldKind kind;
  final List<String> options;
  final bool required;
}

class ActionSpec {
  const ActionSpec(
    this.label,
    this.path, {
    this.method = 'POST',
    this.fields = const [],
    this.confirm,
    this.endsSession = false,
    this.showResult = false,
    this.eligible = const {},
  });

  final String label;
  final String method;

  /// `{name}` placeholders come from the route, otherwise the form asks for them.
  final String path;
  final List<FieldSpec> fields;
  final String? confirm;

  /// The server ended this session (password change, sign out everywhere).
  final bool endsSession;

  /// Shows the server's answer once, for example a revealed phone number.
  final bool showResult;

  /// Offers this action only for a record with one of these values. A convenience that mirrors
  /// the server's state rules, never a control: admin-api still refuses an ineligible action.
  final Map<String, List<Object?>> eligible;

  bool appliesTo(Map<String, dynamic> record) => eligible.entries.every(
    (rule) => !record.containsKey(rule.key) || rule.value.contains(record[rule.key]),
  );
}

class ListSpec {
  const ListSpec(
    this.title,
    this.path, {
    required this.columns,
    this.filters = const [],
    this.openScreen,
    this.openParam,
    this.openKey,
    this.orOpen,
    this.evidenceKey,
    this.paged = true,
    this.emptyMessage,
  });

  final String title;
  final String path;

  /// The first column is the row's title.
  final List<String> columns;
  final List<FieldSpec> filters;
  final String? openScreen;
  final String? openParam;
  final String? openKey;

  /// Where a row opens when it has no [openKey] value: (screen, param, key).
  final (String, String, String)? orOpen;

  /// A row with this key opens the protected screenshot view.
  final String? evidenceKey;
  final bool paged;

  /// Says what an empty list means here.
  final String? emptyMessage;
}

class ObjectSpec {
  const ObjectSpec(this.title, this.path, {this.filters = const []});

  final String title;
  final String path;
  final List<FieldSpec> filters;
}

class ScreenSpec {
  const ScreenSpec(
    this.id,
    this.title, {
    required this.capability,
    this.group,
    this.note,
    this.objects = const [],
    this.lists = const [],
    this.actions = const [],
  });

  final String id;
  final String title;

  /// Only a display hint; the server checks the capability on every request.
  final String capability;

  /// Null for detail screens, which open from a row.
  final String? group;
  final String? note;
  final List<ObjectSpec> objects;
  final List<ListSpec> lists;
  final List<ActionSpec> actions;
}

const FieldSpec reason = FieldSpec('reason', 'Reason', kind: FieldKind.multiline, required: true);
const FieldSpec _userId = FieldSpec('user_id', 'User ID');
const Map<String, List<Object?>> _refundActive = {
  'status': ['INVESTIGATING', 'AWAITING_SELLER_REFUND'],
};
const FieldSpec _userIdRequired = FieldSpec('user_id', 'User ID', required: true);
const FieldSpec _caseId = FieldSpec('case_id', 'Case ID', required: true);
const FieldSpec _amount = FieldSpec(
  'amount_paise',
  'Amount (₹)',
  kind: FieldKind.money,
  required: true,
);

FieldSpec _statusOf(List<String> options) =>
    FieldSpec('status', 'Status', kind: FieldKind.select, options: options);

const List<String> _orderStatuses = [
  'AWAITING_BUYER_EVIDENCE',
  'AWAITING_SELLER_EVIDENCE',
  'VERIFYING',
  'UNDER_REVIEW',
  'COMPLETED',
  'REJECTED',
  'EXPIRED',
  'CANCELLED',
  'FROZEN',
];
const List<Object?> _orderOpen = [
  'AWAITING_BUYER_EVIDENCE',
  'AWAITING_SELLER_EVIDENCE',
  'VERIFYING',
  'UNDER_REVIEW',
  'FROZEN',
];
const List<String> _caseStatuses = [
  'OPEN',
  'UNDER_REVIEW',
  'ACTION_REQUIRED',
  'RESOLVED',
  'REJECTED',
];
const List<Object?> _caseOpen = ['OPEN', 'UNDER_REVIEW', 'ACTION_REQUIRED'];
const List<String> _userStatuses = [
  'ACTIVE',
  'FROZEN',
  'BLOCKED',
  'SUSPENDED',
  'DELETION_PENDING',
  'DELETED',
];
const List<String> _listingStatuses = [
  'DRAFT',
  'PENDING_CONTROLS',
  'PUBLISHED',
  'LOCKED',
  'SOLD',
  'CANCELLED',
  'FROZEN',
  'REMOVED',
];
const List<String> _ticketStatuses = ['OPEN', 'IN_PROGRESS', 'AWAITING_USER', 'RESOLVED', 'CLOSED'];
const List<String> _priorities = ['LOW', 'NORMAL', 'HIGH', 'URGENT'];

const String _money = 'Money & Reviews';
const String _people = 'People & Conduct';
const String _content = 'Content';
const String _care = 'Customer Care';
const String _control = 'Control';

final List<ScreenSpec> screens = [
  ScreenSpec(
    'dashboard',
    'Dashboard',
    capability: 'dashboard.read',
    group: 'Overview',
    objects: [ObjectSpec('Overview', '/v1/admin/dashboard')],
  ),
  ScreenSpec(
    'health',
    'System health',
    capability: 'system.read',
    group: 'Overview',
    objects: [ObjectSpec('Status', '/v1/admin/system-health')],
  ),
  ScreenSpec(
    'verification',
    'Payment Reviews',
    capability: 'payments.read',
    group: _money,
    note: 'Evidence is not proof of payment. You decide every case; there is no second approval.',
    lists: [
      ListSpec(
        'Cases',
        '/v1/admin/verification',
        emptyMessage: 'No payment cases need review.',
        columns: [
          'case_id',
          'order_id',
          'status',
          'reasons',
          'detected_paid_amount',
          'payment_shortfall',
          'opened_at',
        ],
        filters: [
          FieldSpec(
            'status',
            'Status',
            kind: FieldKind.select,
            options: [
              'OPEN',
              'AWAITING_EVIDENCE',
              'RESOLVED_VERIFIED',
              'RESOLVED_REJECTED',
              'CLOSED_CANCELLED',
            ],
          ),
        ],
        openScreen: 'case',
        openParam: 'case_id',
        openKey: 'case_id',
      ),
      ListSpec(
        'Payments',
        '/v1/admin/payments',
        columns: ['payment_id', 'order_id', 'amount', 'amount_received', 'verified_at'],
        filters: [_userId],
      ),
      ListSpec(
        'Payment evidence',
        '/v1/admin/payment-evidence',
        columns: [
          'evidence_id',
          'order_id',
          'role',
          'status',
          'amount_claimed',
          'utr_reference',
          'created_at',
        ],
        filters: [_userId, FieldSpec('order_id', 'Order ID')],
        evidenceKey: 'evidence_id',
      ),
    ],
  ),
  ScreenSpec(
    'case',
    'Payment review',
    capability: 'payments.read',
    note: 'OCR readings and integrity signals are never proof.',
    objects: [ObjectSpec('Case and order', '/v1/admin/payment-review-cases/{case_id}')],
    actions: [
      ActionSpec(
        'Decide payment',
        '/v1/admin/payment-review-cases/{case_id}/decision',
        eligible: {
          'status': ['OPEN', 'AWAITING_EVIDENCE'],
        },
        fields: [
          FieldSpec(
            'decision',
            'Decision',
            kind: FieldKind.select,
            options: ['VERIFY', 'REJECT'],
            required: true,
          ),
          FieldSpec('amount_received_paise', 'Amount received (₹)', kind: FieldKind.money),
          reason,
        ],
        confirm:
            'Verifying completes the order. Rejecting releases it. This cannot be undone here.',
      ),
      ActionSpec(
        'Request more evidence',
        '/v1/admin/payment-review-cases/{case_id}/request-evidence',
        eligible: {
          'status': ['OPEN', 'AWAITING_EVIDENCE'],
        },
        fields: [
          FieldSpec(
            'party',
            'From',
            kind: FieldKind.select,
            options: ['BUYER', 'SELLER'],
            required: true,
          ),
          FieldSpec('note', 'What is needed', kind: FieldKind.multiline, required: true),
        ],
      ),
    ],
  ),
  ScreenSpec(
    'orders',
    'Orders',
    capability: 'orders.read',
    group: _money,
    note:
        'Search an order ID to see everything about it: the listing, the payment details, both parties\' evidence and its cases.',
    lists: [
      // D-122: locked orders that did not succeed come first, marked in red.
      ListSpec(
        'Not successful',
        '/v1/admin/orders?attention=true',
        columns: ['order_id', 'status', 'amount', 'buyer_id', 'seller_id', 'created_at'],
        filters: [FieldSpec('order_id', 'Order ID'), _userId],
        emptyMessage: 'Every locked order succeeded.',
        openScreen: 'order',
        openParam: 'order_id',
        openKey: 'order_id',
      ),
      ListSpec(
        'All orders',
        '/v1/admin/orders',
        columns: ['order_id', 'status', 'amount', 'buyer_id', 'seller_id', 'created_at'],
        filters: [FieldSpec('order_id', 'Order ID'), _userId, _statusOf(_orderStatuses)],
        openScreen: 'order',
        openParam: 'order_id',
        openKey: 'order_id',
      ),
    ],
  ),
  ScreenSpec(
    'order',
    'Order',
    capability: 'orders.read',
    objects: [ObjectSpec('Order', '/v1/admin/orders/{order_id}')],
    actions: [
      ActionSpec(
        'Open review (a party asked)',
        '/v1/admin/orders/{order_id}/open-review',
        fields: [reason],
        eligible: {
          'status': ['VERIFYING', 'UNDER_REVIEW'],
        },
        confirm: 'This opens a review case for an order a party asked about. No money moves.',
      ),
      ActionSpec(
        'Run verification again',
        '/v1/admin/orders/{order_id}/verification/run',
        eligible: {
          'status': ['VERIFYING'],
        },
        confirm: 'This repeats the automatic matching. It cannot change an order already held.',
      ),
      ActionSpec(
        'Cancel order',
        '/v1/admin/orders/{order_id}/cancel',
        fields: [
          FieldSpec(
            'reason_code',
            'Reason code',
            kind: FieldKind.select,
            options: ['SELLER_EVIDENCE_MISSING', 'STAFF_DECISION'],
            required: true,
          ),
          reason,
        ],
        eligible: {'status': _orderOpen},
        confirm: 'This ends the order. It does not delete the order or its history.',
      ),
      ActionSpec(
        'Mark false UTR (buyer)',
        '/v1/admin/orders/{order_id}/false-utr',
        fields: [reason],
        eligible: {
          'status': ['UNDER_REVIEW'],
        },
        confirm:
            'This records a false-UTR incident against the buyer. From the third, a penalty '
            'case opens.',
      ),
    ],
  ),
  ScreenSpec(
    'freezes',
    'Freezes & Blocks',
    capability: 'freezes.manage',
    group: _money,
    note: 'Records in a frozen or blocked state. Reasons and history are on each full record.',
    lists: [
      ListSpec(
        'Accounts',
        '/v1/admin/users',
        columns: ['user_id', 'username', 'status', 'phone_last4', 'created_at'],
        filters: [
          FieldSpec(
            'status',
            'Status',
            kind: FieldKind.select,
            options: ['FROZEN', 'BLOCKED', 'SUSPENDED'],
          ),
        ],
        emptyMessage: 'No accounts in this state.',
      ),
      ListSpec(
        'Orders and settlements',
        '/v1/admin/orders',
        columns: ['order_id', 'status', 'amount', 'buyer_id', 'seller_id', 'created_at'],
        filters: [_userId],
        emptyMessage: 'No orders are frozen.',
      ),
      ListSpec(
        'Listings',
        '/v1/admin/listings',
        columns: ['listing_id', 'status', 'price', 'seller_id', 'created_at'],
        filters: [_userId],
        emptyMessage: 'No listings are frozen.',
      ),
    ],
    actions: [
      ActionSpec(
        'Freeze, unfreeze, block or unblock',
        '/v1/admin/freezes',
        fields: [
          FieldSpec(
            'subject_type',
            'Subject',
            kind: FieldKind.select,
            options: ['USER', 'LISTING', 'SETTLEMENT', 'ORDER', 'REFERRAL_CODE'],
            required: true,
          ),
          FieldSpec('subject_id', 'Subject ID', required: true),
          FieldSpec(
            'action',
            'Action',
            kind: FieldKind.select,
            options: ['FREEZE', 'UNFREEZE', 'BLOCK', 'UNBLOCK'],
            required: true,
          ),
          reason,
        ],
        confirm: 'This takes effect immediately and is recorded with your reason.',
      ),
    ],
  ),
  ScreenSpec(
    'refunds',
    'Refunds & Disputes',
    capability: 'refunds.read',
    group: _money,
    lists: [
      ListSpec(
        'Cases',
        '/v1/admin/refunds',
        columns: ['refund_id', 'kind', 'status', 'order_id', 'refund_amount', 'created_at'],
        filters: [
          _statusOf(const [
            'INVESTIGATING',
            'AWAITING_SELLER_REFUND',
            'REFUND_VERIFIED',
            'SELLER_DEFAULTED',
            'RESOLVED',
            'REJECTED',
          ]),
          _userId,
        ],
        emptyMessage: 'No refund or dispute cases match this view.',
        openScreen: 'refund',
        openParam: 'refund_id',
        openKey: 'refund_id',
      ),
      ListSpec(
        'Refund obligations',
        '/v1/admin/refund-obligations',
        columns: ['entry_id', 'user_id', 'entry_type', 'amount', 'reason', 'created_at'],
        filters: [_userId],
      ),
    ],
    actions: [
      ActionSpec(
        'Open a case from the buyer\'s ticket',
        '/v1/admin/refunds',
        fields: [
          FieldSpec('ticket_id', 'Ticket ID', required: true),
          FieldSpec('order_id', 'Order ID', required: true),
          FieldSpec(
            'kind',
            'Kind',
            kind: FieldKind.select,
            options: ['REFUND', 'PRICING_DISPUTE'],
            required: true,
          ),
          reason,
        ],
      ),
      ActionSpec(
        'Settle a refund obligation',
        '/v1/admin/refund-obligations/settle',
        fields: [_userIdRequired, _amount, reason],
        confirm:
            'This records a settlement against the seller\'s obligation. Money moves outside '
            'the app.',
      ),
      ActionSpec(
        'Reverse an obligation entry',
        '/v1/admin/refund-obligations/{entry_id}/reverse',
        fields: [reason],
        eligible: {
          'entry_type': ['REFUND_OBLIGATION'],
        },
        confirm: 'This adds a reversing entry. The original stays in the ledger.',
      ),
    ],
  ),
  ScreenSpec(
    'refund',
    'Refund case',
    capability: 'refunds.read',
    objects: [ObjectSpec('Case', '/v1/admin/refunds/{refund_id}')],
    actions: [
      ActionSpec(
        'Hold seller-side amount',
        '/v1/admin/refunds/{refund_id}/hold',
        fields: [_amount, reason],
        eligible: _refundActive,
        confirm: 'This holds the amount from the seller\'s side until the case ends.',
      ),
      ActionSpec(
        'Release hold',
        '/v1/admin/refunds/{refund_id}/release-hold',
        fields: [reason],
        confirm: 'This releases the held amount back to the seller.',
      ),
      ActionSpec(
        'Instruct the seller to refund',
        '/v1/admin/refunds/{refund_id}/instruct',
        eligible: {
          'status': ['INVESTIGATING'],
        },
        confirm: 'The seller is told to refund this amount outside the app.',
        fields: [
          _amount,
          reason,
          FieldSpec('note', 'Note to the seller', kind: FieldKind.multiline),
        ],
      ),
      ActionSpec(
        'Verify the seller\'s refund evidence',
        '/v1/admin/refunds/{refund_id}/verify-evidence',
        eligible: {
          'status': ['AWAITING_SELLER_REFUND'],
        },
        fields: [
          FieldSpec('accept', 'Accept', kind: FieldKind.checkbox),
          reason,
        ],
      ),
      ActionSpec(
        'Complete with reversals',
        '/v1/admin/refunds/{refund_id}/complete',
        fields: [
          FieldSpec('reversals', 'Reversals', kind: FieldKind.reversals),
          reason,
        ],
        eligible: {
          'status': ['REFUND_VERIFIED', 'SELLER_DEFAULTED'],
        },
        confirm:
            'Each chosen reversal is written as an audited adjustment. Existing entries are '
            'never edited.',
      ),
      ActionSpec(
        'Record seller default',
        '/v1/admin/refunds/{refund_id}/seller-default',
        fields: [reason],
        eligible: {
          'status': ['AWAITING_SELLER_REFUND'],
        },
        confirm: 'This records that the seller did not refund, and opens their obligation.',
      ),
      ActionSpec(
        'Reject the case',
        '/v1/admin/refunds/{refund_id}/reject',
        fields: [reason],
        eligible: _refundActive,
        confirm: 'This closes the case with no refund.',
      ),
    ],
  ),
  ScreenSpec(
    'users',
    'Users',
    capability: 'users.read',
    group: _people,
    lists: [
      ListSpec(
        'Users',
        '/v1/admin/users',
        columns: ['user_id', 'username', 'status', 'phone_last4', 'created_at'],
        filters: [FieldSpec('q', 'Search by user ID or username'), _statusOf(_userStatuses)],
        emptyMessage: 'No users match this search.',
        openScreen: 'user',
        openParam: 'user_id',
        openKey: 'user_id',
      ),
    ],
  ),
  ScreenSpec(
    'user',
    'User',
    capability: 'users.read',
    objects: [ObjectSpec('Summary', '/v1/admin/users/{user_id}')],
    lists: [
      ListSpec(
        'Income',
        '/v1/admin/users/{user_id}/balance-record?side=INCOME',
        columns: ['description', 'signed_amount', 'category', 'occurred_at'],
        emptyMessage: 'No income events recorded.',
      ),
      ListSpec(
        'Expense',
        '/v1/admin/users/{user_id}/balance-record?side=EXPENSE',
        columns: ['description', 'signed_amount', 'category', 'occurred_at'],
        emptyMessage: 'No expense events recorded.',
      ),
      ListSpec(
        'Orders',
        '/v1/admin/orders?user_id={user_id}',
        columns: ['order_id', 'status', 'amount', 'listing_type', 'created_at'],
        openScreen: 'order',
        openParam: 'order_id',
        openKey: 'order_id',
      ),
      ListSpec(
        'Listings',
        '/v1/admin/listings?user_id={user_id}',
        columns: ['listing_id', 'status', 'price', 'listing_type', 'created_at'],
      ),
      ListSpec(
        'Referrals',
        '/v1/admin/referrals?referrer_id={user_id}',
        columns: ['sequence_no', 'referred_user_id', 'status', 'confirmed_at'],
        paged: false,
        emptyMessage: 'This user has no direct referrals.',
        openScreen: 'user',
        openParam: 'user_id',
        openKey: 'referred_user_id',
      ),
      ListSpec(
        'Rewards',
        '/v1/admin/rewards?user_id={user_id}',
        columns: ['entry_id', 'entry_type', 'amount', 'created_at'],
      ),
      ListSpec(
        'Commissions',
        '/v1/admin/commissions?user_id={user_id}',
        columns: ['commission_id', 'amount', 'order_id', 'created_at'],
      ),
      ListSpec(
        'Recorded adjustments',
        '/v1/admin/adjustments?user_id={user_id}',
        columns: ['adjustment_id', 'kind', 'amount', 'reason'],
      ),
      ListSpec(
        'Behaviour',
        '/v1/admin/behaviour?user_id={user_id}',
        columns: ['rule_code', 'points_change', 'points_after', 'created_at'],
      ),
      ListSpec(
        'Licences',
        '/v1/admin/licenses?user_id={user_id}',
        columns: ['licence_id', 'status', 'product_id'],
        openScreen: 'licence',
        openParam: 'licence_id',
        openKey: 'licence_id',
      ),
      ListSpec(
        'Owned Things',
        '/v1/admin/owned-items?user_id={user_id}',
        columns: ['product_id', 'access_status', 'licence_id', 'created_at'],
      ),
      ListSpec(
        'Support tickets',
        '/v1/admin/support?user_id={user_id}',
        columns: ['ticket_id', 'subject', 'status', 'priority', 'last_message_at'],
        openScreen: 'ticket',
        openParam: 'ticket_id',
        openKey: 'ticket_id',
      ),
    ],
    actions: [
      ActionSpec(
        'Reveal the full phone number (audited)',
        '/v1/admin/users/{user_id}/reveal-phone',
        fields: [reason],
        showResult: true,
      ),
      ActionSpec(
        'Rename username',
        '/v1/admin/users/{user_id}/username',
        fields: [FieldSpec('new_username', 'New username', required: true), reason],
      ),
      ActionSpec(
        'Block this phone',
        '/v1/admin/users/{user_id}/phone-block',
        fields: [reason],
        eligible: {
          'phone_blocked': [false],
        },
        confirm: 'This stops this phone number from signing in. It can be lifted later.',
      ),
      ActionSpec(
        'Lift the phone block',
        '/v1/admin/users/{user_id}/phone-block/lift',
        fields: [reason],
        eligible: {
          'phone_blocked': [true],
        },
      ),
    ],
  ),
  ScreenSpec(
    'licences',
    'Licences and Owned Things',
    capability: 'licences.read',
    lists: [
      ListSpec(
        'Licences',
        '/v1/admin/licenses',
        columns: ['licence_id', 'status', 'product_id'],
        filters: [_userId],
        openScreen: 'licence',
        openParam: 'licence_id',
        openKey: 'licence_id',
      ),
      ListSpec(
        'Owned Things',
        '/v1/admin/owned-items',
        columns: ['product_id', 'access_status', 'created_at'],
        filters: [_userId],
      ),
    ],
  ),
  ScreenSpec(
    'licence',
    'Licence',
    capability: 'licences.read',
    objects: [ObjectSpec('Licence', '/v1/admin/licenses/{licence_id}')],
  ),
  ScreenSpec(
    'behaviour',
    'Behaviour',
    capability: 'behaviour.read',
    group: _people,
    lists: [
      ListSpec(
        'Intervention cases (4.0 floor)',
        '/v1/admin/intervention-cases',
        columns: ['case_id', 'status', 'user_id', 'points_at_trigger', 'decision', 'created_at'],
        filters: [_statusOf(_caseStatuses)],
        emptyMessage: 'No accounts are waiting at the 4.0 floor.',
      ),
      ListSpec(
        'Behaviour history',
        '/v1/admin/behaviour',
        columns: [
          'rule_code',
          'points_change',
          'points_after',
          'actor_type',
          'user_id',
          'created_at',
        ],
        filters: [_userId],
      ),
    ],
    actions: [
      ActionSpec(
        'Restore points (first time exactly +0.5)',
        '/v1/admin/behaviour/{user_id}/restore',
        eligible: {'status': _caseOpen},
        confirm: 'This raises the user\'s behaviour points.',
        fields: [
          _caseId,
          FieldSpec('amount_tenths', 'Amount (tenths)', kind: FieldKind.number, required: true),
          reason,
        ],
      ),
      ActionSpec(
        'Keep restricted',
        '/v1/admin/behaviour/{user_id}/keep-restricted',
        fields: [_caseId, reason],
        eligible: {'status': _caseOpen},
      ),
    ],
  ),
  ScreenSpec(
    'penalties',
    'False UTR & Penalties',
    capability: 'penalties.manage',
    group: _people,
    lists: [
      ListSpec(
        'Incidents',
        '/v1/admin/false-utr-incidents',
        columns: [
          'incident_id',
          'user_id',
          'incident_no',
          'attempted_amount',
          'reason',
          'created_at',
        ],
        filters: [_userId],
      ),
      ListSpec(
        'Penalties',
        '/v1/admin/penalties',
        columns: ['entry_id', 'user_id', 'entry_type', 'amount', 'reason', 'created_at'],
        filters: [_userId],
      ),
    ],
    actions: [
      ActionSpec(
        'Set the exact penalty',
        '/v1/admin/penalties',
        fields: [FieldSpec('incident_id', 'Incident ID', required: true), _amount, reason],
        confirm: 'This adds the penalty to the user\'s separate account obligation.',
      ),
      ActionSpec(
        'No penalty',
        '/v1/admin/penalties/incidents/{incident_id}/no-penalty',
        fields: [reason],
      ),
      ActionSpec(
        'Settle a penalty',
        '/v1/admin/penalties/settlements',
        fields: [_userIdRequired, _amount, reason],
        confirm: 'This records a settlement against the user\'s penalty obligation.',
      ),
      ActionSpec(
        'Reverse a penalty entry',
        '/v1/admin/penalties/{entry_id}/reverse',
        fields: [reason],
        eligible: {
          'entry_type': ['FALSE_UTR_PENALTY'],
        },
        confirm: 'This adds a reversing entry. The original stays in the ledger.',
      ),
    ],
  ),
  ScreenSpec(
    'referrals',
    'Referrals',
    capability: 'referrals.read',
    group: _people,
    lists: [
      ListSpec(
        'Accountability cases',
        '/v1/admin/referral-accountability',
        columns: [
          'case_id',
          'status',
          'referrer_id',
          'rule_code',
          'qualifying_count',
          'created_at',
        ],
        filters: [_statusOf(_caseStatuses)],
        emptyMessage: 'No accountability cases match this view.',
      ),
      ListSpec(
        'Referrals',
        '/v1/admin/referrals',
        columns: ['sequence_no', 'referred_user_id', 'status', 'confirmed_at'],
        filters: [FieldSpec('referrer_id', 'Referrer user ID', required: true)],
        paged: false,
        emptyMessage: 'This user has no direct referrals.',
      ),
    ],
    actions: [
      ActionSpec(
        'Decide a case',
        '/v1/admin/referral-accountability/{case_id}/decision',
        eligible: {'status': _caseOpen},
        confirm: 'This closes the case with the choices above.',
        fields: [
          FieldSpec('lift_restriction', 'Lift the freeze', kind: FieldKind.checkbox),
          FieldSpec('unblock_link', 'Unblock the referral link', kind: FieldKind.checkbox),
          reason,
        ],
      ),
    ],
  ),
  ScreenSpec(
    'moderation',
    'Moderation',
    capability: 'products.read',
    group: _content,
    lists: [
      ListSpec(
        'Products',
        '/v1/admin/products',
        emptyMessage: 'No items currently require review.',
        columns: [
          'title',
          'product_id',
          'moderation_status',
          'product_type',
          'creator_id',
          'created_at',
        ],
        filters: [
          FieldSpec(
            'moderation_status',
            'Moderation',
            kind: FieldKind.select,
            options: ['NOT_SUBMITTED', 'PENDING', 'APPROVED', 'REJECTED'],
          ),
        ],
        openScreen: 'product',
        openParam: 'product_id',
        openKey: 'product_id',
      ),
      ListSpec(
        'Listings',
        '/v1/admin/listings',
        columns: ['listing_id', 'status', 'price', 'listing_type', 'seller_id', 'created_at'],
        filters: [_statusOf(_listingStatuses), _userId],
      ),
    ],
  ),
  ScreenSpec(
    'product',
    'Product',
    capability: 'products.read',
    objects: [ObjectSpec('Product', '/v1/admin/products/{product_id}')],
    actions: [
      ActionSpec(
        'Decide',
        '/v1/admin/moderation/{product_id}/decision',
        eligible: {
          'moderation_status': ['PENDING'],
        },
        confirm: 'An approved product can be listed. A rejected one cannot.',
        fields: [
          FieldSpec(
            'decision',
            'Decision',
            kind: FieldKind.select,
            options: ['APPROVED', 'REJECTED'],
            required: true,
          ),
          reason,
        ],
      ),
    ],
  ),
  ScreenSpec(
    'reports',
    'Product Reports',
    capability: 'reports.manage',
    group: _content,
    note: 'A report never punishes anyone by itself.',
    lists: [
      ListSpec(
        'Reports',
        '/v1/admin/reports',
        columns: [
          'report_id',
          'status',
          'category',
          'reason',
          'product_id',
          'case_id',
          'created_at',
        ],
        filters: [_statusOf(_caseStatuses)],
        emptyMessage: 'No reports match this view.',
        openScreen: 'report',
        openParam: 'report_id',
        openKey: 'report_id',
      ),
    ],
  ),
  ScreenSpec(
    'report',
    'Product report',
    capability: 'reports.manage',
    note:
        'Check the files, the listings and the orders before you act. A report never punishes anyone by itself.',
    objects: [ObjectSpec('Report', '/v1/admin/reports/{report_id}')],
    actions: [
      ActionSpec(
        'Act on a report case',
        '/v1/admin/reports/{case_id}/action',
        eligible: {'status': _caseOpen},
        fields: [
          FieldSpec(
            'action',
            'Action',
            kind: FieldKind.select,
            options: ['ESCALATE', 'CLOSE'],
            required: true,
          ),
          FieldSpec(
            'status',
            'Escalate to',
            kind: FieldKind.select,
            options: ['UNDER_REVIEW', 'ACTION_REQUIRED'],
          ),
          FieldSpec('blocking', 'Blocking (hold listings)', kind: FieldKind.checkbox),
          FieldSpec(
            'block_product',
            'Block the product: cancel its listings and send this reason to the seller',
            kind: FieldKind.checkbox,
          ),
          FieldSpec(
            'outcome',
            'Close as',
            kind: FieldKind.select,
            options: ['RESOLVED', 'REJECTED'],
          ),
          reason,
        ],
      ),
    ],
  ),
  ScreenSpec(
    'reviews',
    'Reviews',
    capability: 'reviews.manage',
    group: _content,
    note: 'Never hide a review for being negative.',
    lists: [
      ListSpec(
        'Reviews',
        '/v1/admin/reviews',
        columns: [
          'review_id',
          'status',
          'rating',
          'body',
          'product_id',
          'reviewer_id',
          'created_at',
        ],
        filters: [
          FieldSpec('status', 'Status', kind: FieldKind.select, options: ['VISIBLE', 'HIDDEN']),
        ],
        emptyMessage: 'No reviews match this view.',
      ),
    ],
    actions: [
      ActionSpec(
        'Hide a review',
        '/v1/admin/reviews/{review_id}/hide',
        eligible: {
          'status': ['VISIBLE'],
        },
        confirm: 'The review is hidden from buyers. It is kept and can be unhidden.',
        fields: [
          FieldSpec(
            'reason_code',
            'Reason code',
            kind: FieldKind.select,
            options: [
              'SPAM',
              'ABUSIVE_LANGUAGE',
              'PERSONAL_DATA',
              'ILLEGAL_CONTENT',
              'OFF_TOPIC',
              'MANIPULATION',
            ],
            required: true,
          ),
          reason,
        ],
      ),
      ActionSpec(
        'Unhide a review',
        '/v1/admin/reviews/{review_id}/unhide',
        fields: [reason],
        eligible: {
          'status': ['HIDDEN'],
        },
      ),
    ],
  ),
  ScreenSpec(
    'fraud',
    'Fraud & Risk',
    capability: 'fraud.read',
    group: _content,
    note: 'Signals are inputs to human review, never punishments by themselves.',
    lists: [
      ListSpec(
        'Signals',
        '/v1/admin/fraud',
        columns: [
          'signal_code',
          'severity',
          'user_id',
          'order_id',
          'blocking',
          'score',
          'created_at',
        ],
        filters: [
          _userId,
          FieldSpec(
            'severity',
            'Severity',
            kind: FieldKind.select,
            options: ['LOW', 'MEDIUM', 'HIGH'],
          ),
        ],
        emptyMessage: 'No signals match this view.',
        // D-121: a signal opens the order behind it (screenshots and UTRs), else the user.
        openScreen: 'order',
        openParam: 'order_id',
        openKey: 'order_id',
        orOpen: ('user', 'user_id', 'user_id'),
      ),
      ListSpec(
        'Risk reviews',
        '/v1/admin/risk-reviews',
        columns: ['case_id', 'status', 'reason_code', 'risk_class', 'subject_type', 'created_at'],
        filters: [_statusOf(_caseStatuses)],
        emptyMessage: 'No risk reviews match this view.',
        openScreen: 'risk',
        openParam: 'case_id',
        openKey: 'case_id',
      ),
    ],
  ),
  ScreenSpec(
    'risk',
    'Risk review',
    capability: 'fraud.read',
    note: 'Open each order to see the screenshots and UTRs before you decide.',
    objects: [ObjectSpec('Risk review', '/v1/admin/risk-reviews/{case_id}')],
    actions: [
      ActionSpec(
        'Decide a listing review',
        '/v1/admin/risk-reviews/{case_id}/decision',
        eligible: {
          'status': _caseOpen,
          'subject_type': ['LISTING'],
        },
        confirm: 'This decides whether the held listing can return to sale.',
        fields: [
          FieldSpec('approve', 'Approve', kind: FieldKind.checkbox),
          reason,
        ],
      ),
      // D-156: a seller who keeps cancelling (10 own cancels in a row with no sale) or who hit
      // the 30-listings-per-hour limit. Give free only once: that account is never flagged
      // for the same pattern again.
      ActionSpec(
        'Decide a seller conduct review',
        '/v1/admin/risk-reviews/{case_id}/conduct-decision',
        eligible: {
          'status': _caseOpen,
          'reason_code': ['LISTING_CANCEL_PATTERN', 'LISTING_CREATE_RATE'],
        },
        confirm:
            'Warn sends a message to the seller; Block blocks the account; Give free closes the '
            'case and this account is never flagged for this again.',
        fields: [
          FieldSpec(
            'decision',
            'Decision',
            kind: FieldKind.select,
            options: ['WARN', 'BLOCK', 'GIVE_FREE'],
            required: true,
          ),
          reason,
        ],
      ),
    ],
  ),
  ScreenSpec(
    'support',
    'Customer Care',
    capability: 'support.read',
    group: _care,
    lists: [
      ListSpec(
        'Tickets',
        '/v1/admin/support',
        emptyMessage: 'No tickets match this view.',
        columns: [
          'subject',
          'ticket_id',
          'status',
          'priority',
          'category',
          'user_id',
          'last_message_at',
        ],
        filters: [
          _statusOf(_ticketStatuses),
          FieldSpec('priority', 'Priority', kind: FieldKind.select, options: _priorities),
          _userId,
        ],
        openScreen: 'ticket',
        openParam: 'ticket_id',
        openKey: 'ticket_id',
      ),
    ],
  ),
  ScreenSpec(
    'ticket',
    'Ticket',
    capability: 'support.read',
    objects: [ObjectSpec('Ticket', '/v1/admin/support/tickets/{ticket_id}')],
    actions: [
      ActionSpec(
        'Reply',
        '/v1/admin/support/tickets/{ticket_id}/messages',
        fields: [
          FieldSpec('body', 'Message', kind: FieldKind.multiline, required: true),
          FieldSpec(
            'status_after',
            'Then',
            kind: FieldKind.select,
            options: ['IN_PROGRESS', 'AWAITING_USER', 'RESOLVED'],
          ),
        ],
      ),
      ActionSpec(
        'Edit my reply',
        '/v1/admin/support/tickets/{ticket_id}/messages/{message_id}',
        method: 'PATCH',
        fields: [
          FieldSpec('body', 'New text', kind: FieldKind.multiline, required: true),
          reason,
        ],
      ),
      ActionSpec(
        'Set status',
        '/v1/admin/support/tickets/{ticket_id}/status',
        fields: [
          FieldSpec(
            'status',
            'Status',
            kind: FieldKind.select,
            options: ['IN_PROGRESS', 'AWAITING_USER', 'RESOLVED', 'CLOSED'],
            required: true,
          ),
          reason,
        ],
      ),
      ActionSpec(
        'Set priority',
        '/v1/admin/support/tickets/{ticket_id}/priority',
        fields: [
          FieldSpec(
            'priority',
            'Priority',
            kind: FieldKind.select,
            options: ['LOW', 'NORMAL', 'HIGH', 'URGENT'],
            required: true,
          ),
          reason,
        ],
      ),
    ],
  ),
  ScreenSpec(
    'messages',
    'Message Box',
    capability: 'notifications.manage',
    group: _care,
    note: 'Read-only messages in a user\'s Message Box. Push is not sent from here.',
    objects: [ObjectSpec('Templates', '/v1/admin/notification-templates')],
    lists: [
      ListSpec(
        'Alerts',
        '/v1/admin/alerts',
        columns: ['title', 'alert_id', 'user_id', 'template_code', 'created_at'],
        filters: [_userId],
        emptyMessage: 'No alerts have been sent.',
      ),
      ListSpec(
        'Broadcasts',
        '/v1/admin/broadcasts',
        columns: ['title', 'broadcast_id', 'audience', 'recipient_count', 'created_at'],
        emptyMessage: 'No broadcasts have been sent.',
      ),
    ],
    actions: [
      ActionSpec(
        'Send a targeted alert',
        '/v1/admin/alerts',
        fields: [_userIdRequired, FieldSpec('template_code', 'Template', required: true), reason],
      ),
      ActionSpec(
        'Revise an alert',
        '/v1/admin/alerts/{alert_id}',
        method: 'PATCH',
        fields: [reason],
      ),
      ActionSpec(
        'Send a broadcast',
        '/v1/admin/broadcasts',
        fields: [
          FieldSpec(
            'template_code',
            'Type',
            kind: FieldKind.select,
            options: ['ANNOUNCEMENT', 'NEW_VERSION', 'MAINTENANCE'],
            required: true,
          ),
          FieldSpec('title', 'Title', required: true),
          FieldSpec('body', 'Text', kind: FieldKind.multiline, required: true),
          reason,
        ],
        confirm: 'This goes to every user\'s Message Box and cannot be recalled.',
      ),
    ],
  ),
  ScreenSpec(
    'capacity',
    'Record an Adjustment',
    capability: 'adjustments.read',
    group: _control,
    note:
        'Method 1. Selling capacity is a listing limit, not cash. A message, if you write one, '
        'is shown to the user with this change.',
    lists: [
      ListSpec(
        'Adjustments',
        '/v1/admin/adjustments',
        columns: ['adjustment_id', 'user_id', 'kind', 'amount', 'case_ref', 'hidden', 'created_at'],
        emptyMessage: 'No adjustments have been recorded.',
        filters: [
          _userId,
          FieldSpec('include_hidden', 'Include hidden', kind: FieldKind.checkbox),
        ],
      ),
    ],
    actions: [
      ActionSpec(
        'Record an adjustment',
        '/v1/admin/adjustments',
        fields: [
          _userIdRequired,
          FieldSpec(
            'kind',
            'Kind',
            kind: FieldKind.select,
            options: ['DELTA', 'SET_TO_TARGET'],
            required: true,
          ),
          FieldSpec('amount_paise', 'Amount (₹)', kind: FieldKind.signedMoney, required: true),
          // D-153 (owner): both optional; the message is shown to the user in their history.
          FieldSpec('case_id', 'Case or ticket ID (optional)'),
          FieldSpec('reason', 'Message for the user (optional)', kind: FieldKind.multiline),
        ],
      ),
      ActionSpec(
        'Hide from admin views',
        '/v1/admin/adjustments/{adjustment_id}/hide',
        fields: [reason],
        eligible: {
          'hidden': [false],
        },
      ),
      ActionSpec(
        'Unhide',
        '/v1/admin/adjustments/{adjustment_id}/unhide',
        fields: [reason],
        eligible: {
          'hidden': [true],
        },
      ),
    ],
  ),
  ScreenSpec(
    'overrides',
    'Private Balance Overrides',
    capability: 'private_overrides.manage',
    note: 'Method 2. Never in any user or ordinary admin history. Nothing is deleted.',
    objects: [
      ObjectSpec('Chain check', '/v1/admin/private-overrides/verify'),
      ObjectSpec(
        'Effective capacity for a user',
        '/v1/admin/private-overrides/users/{user_id}/capacity',
      ),
      ObjectSpec('Actions on an override', '/v1/admin/private-overrides/{override_id}/actions'),
    ],
    lists: [
      ListSpec(
        'Overrides',
        '/v1/admin/private-overrides',
        columns: [
          'override_id',
          'user_id',
          'amount',
          'previous_total',
          'new_total',
          'active',
          'hidden',
          'created_at',
        ],
        emptyMessage: 'No private overrides.',
        filters: [FieldSpec('include_hidden', 'Include hidden', kind: FieldKind.checkbox)],
        paged: false,
      ),
    ],
    actions: [
      ActionSpec(
        'Apply a private override',
        '/v1/admin/private-overrides',
        fields: [
          _userIdRequired,
          FieldSpec(
            'amount_paise',
            'Change (₹, + or -)',
            kind: FieldKind.signedMoney,
            required: true,
          ),
          reason,
        ],
        confirm: 'This changes the selling capacity immediately.',
      ),
      ActionSpec(
        'Hide, unhide, revoke or reinstate',
        '/v1/admin/private-overrides/{override_id}/{action}',
        fields: [reason],
      ),
    ],
  ),
  ScreenSpec(
    'rewards',
    'Rewards',
    capability: 'rewards.read',
    group: _control,
    objects: [ObjectSpec('Global reward policy', '/v1/admin/reward-policy')],
    lists: [
      ListSpec(
        'Overrides',
        '/v1/admin/reward-overrides',
        columns: ['override_id', 'target_type', 'target_id', 'rate_bps', 'fixed', 'revoked'],
        paged: false,
        emptyMessage: 'No reward overrides.',
      ),
      ListSpec(
        'Reward ledger',
        '/v1/admin/rewards',
        columns: ['entry_id', 'entry_type', 'amount', 'created_at'],
        filters: [_userId],
      ),
      ListSpec(
        'Commissions',
        '/v1/admin/commissions',
        columns: ['commission_id', 'amount', 'created_at'],
        filters: [_userId],
      ),
    ],
    actions: [
      ActionSpec(
        'Publish a new global rate',
        '/v1/admin/reward-policy',
        fields: [
          FieldSpec(
            'purchase_rate_bps',
            'Rate (basis points, 620 = 6.2 %)',
            kind: FieldKind.number,
            required: true,
          ),
          FieldSpec(
            'purchase_fixed_paise',
            'Fixed part (₹)',
            kind: FieldKind.money,
            required: true,
          ),
          FieldSpec('effective_from', 'Effective from', kind: FieldKind.dateTime, required: true),
          reason,
        ],
        confirm:
            'New orders use this rate from its effective time. Existing orders keep their '
            'snapshot.',
      ),
      ActionSpec(
        'Create an override',
        '/v1/admin/reward-overrides',
        confirm:
            'This changes the reward on one product or listing. It cannot exceed the global '
            'rate.',
        fields: [
          FieldSpec(
            'target_type',
            'Target',
            kind: FieldKind.select,
            options: ['PRODUCT', 'LISTING'],
            required: true,
          ),
          FieldSpec('target_id', 'Product or listing ID', required: true),
          FieldSpec('rate_bps', 'Rate (basis points)', kind: FieldKind.number, required: true),
          FieldSpec('fixed_paise', 'Fixed part (₹)', kind: FieldKind.money, required: true),
          FieldSpec('expires_at', 'Expires', kind: FieldKind.dateTime),
          reason,
        ],
      ),
      ActionSpec(
        'Revoke an override',
        '/v1/admin/reward-overrides/{override_id}/revoke',
        fields: [reason],
        eligible: {
          'revoked': [false],
        },
      ),
    ],
  ),
  ScreenSpec(
    'staff',
    'Staff',
    capability: 'staff.read',
    group: _control,
    note:
        'SUPER_ADMIN is the only active role. An approved ADMIN has no permission until the '
        'owner delegates one. Invitees accept on the admin web.',
    lists: [
      ListSpec(
        'Admins',
        '/v1/admin/admins',
        columns: ['username', 'staff_id', 'role', 'status', 'approved_at'],
        paged: false,
        openScreen: 'admin',
        openParam: 'staff_id',
        openKey: 'staff_id',
      ),
      ListSpec(
        'Invitations',
        '/v1/admin/invitations',
        columns: ['invitation_id', 'status', 'email', 'phone_last4', 'expires_at'],
        paged: false,
        emptyMessage: 'No invitations.',
      ),
    ],
    actions: [
      ActionSpec(
        'Invite an ADMIN',
        '/v1/admin/invitations',
        fields: [
          FieldSpec('email', 'Gmail address', required: true),
          FieldSpec('phone', 'Phone', required: true),
          FieldSpec(
            'expires_in_hours',
            'Expires in (hours, up to 168)',
            kind: FieldKind.number,
            required: true,
          ),
          reason,
        ],
        showResult: true,
      ),
      ActionSpec(
        'Revoke an invitation',
        '/v1/admin/invitations/{invitation_id}/revoke',
        fields: [reason],
        eligible: {
          'status': ['OPEN'],
        },
      ),
    ],
  ),
  ScreenSpec(
    'admin',
    'Admin',
    capability: 'staff.read',
    objects: [ObjectSpec('Admin', '/v1/admin/admins/{staff_id}')],
    actions: [
      ActionSpec(
        'Approve',
        '/v1/admin/admins/{staff_id}/approve',
        fields: [reason],
        eligible: {
          'status': ['PENDING_APPROVAL'],
        },
        confirm: 'An approved ADMIN still has no permissions.',
      ),
      ActionSpec(
        'Suspend',
        '/v1/admin/admins/{staff_id}/suspend',
        fields: [reason],
        eligible: {
          'status': ['ACTIVE'],
        },
        confirm: 'This ends the admin\'s access until restored.',
      ),
      ActionSpec(
        'Restore',
        '/v1/admin/admins/{staff_id}/restore',
        fields: [reason],
        eligible: {
          'status': ['SUSPENDED'],
        },
      ),
      ActionSpec(
        'Record a delegation',
        '/v1/admin/admins/{staff_id}/capabilities',
        fields: [
          FieldSpec('capability', 'Capability', required: true),
          FieldSpec(
            'action',
            'Action',
            kind: FieldKind.select,
            options: ['GRANT', 'REVOKE'],
            required: true,
          ),
          reason,
        ],
      ),
    ],
  ),
  ScreenSpec(
    'audit',
    'Audit Log',
    capability: 'audit.read',
    group: _control,
    note: 'Append-only and hash-chained.',
    objects: [ObjectSpec('Chain check', '/v1/admin/audit/verify')],
    lists: [
      ListSpec(
        'Entries',
        '/v1/admin/audit',
        columns: ['action', 'created_at', 'actor_type', 'actor_id', 'resource_type', 'resource_id'],
        filters: [
          FieldSpec('action', 'Action'),
          FieldSpec('actor_id', 'Actor ID'),
          FieldSpec('resource_id', 'Record ID'),
        ],
      ),
    ],
  ),
  ScreenSpec(
    'config',
    'Configuration',
    capability: 'config.read',
    group: _control,
    objects: [
      ObjectSpec('Flags, configuration and policies', '/v1/admin/config'),
      ObjectSpec('Maintenance history', '/v1/admin/maintenance'),
    ],
    actions: [
      // D-119: affects the customer app only; running orders can still finish.
      ActionSpec(
        'Switch maintenance',
        '/v1/admin/maintenance',
        fields: [
          FieldSpec('active', 'On', kind: FieldKind.checkbox),
          FieldSpec('message', 'Message users will see (needed to switch on)'),
          reason,
        ],
        confirm: 'Change maintenance mode for every customer?',
      ),
      ActionSpec(
        'Set a feature flag',
        '/v1/admin/feature-flags',
        fields: [
          FieldSpec('key', 'Flag', required: true),
          FieldSpec('value', 'On', kind: FieldKind.checkbox),
          FieldSpec(
            'legal_approval_ref',
            'Legal approval reference (pooled capacity in production)',
          ),
          reason,
        ],
        confirm: 'Change this feature flag?',
      ),
      ActionSpec(
        'Set the capacity model',
        '/v1/admin/config',
        fields: [
          FieldSpec(
            'key',
            'Key',
            kind: FieldKind.select,
            options: ['resale_capacity.model'],
            required: true,
          ),
          FieldSpec(
            'value',
            'Value',
            kind: FieldKind.select,
            options: ['ITEM_BOUND', 'POOLED'],
            required: true,
          ),
          reason,
        ],
      ),
    ],
  ),
  // D-155: the tutorial behind the customer Home Tutorial button (its own page, TutorialsPage).
  ScreenSpec(
    'tutorials',
    'Tutorial',
    capability: 'config.read',
    group: _control,
    note: 'Up to 3 parts behind the customer Home Tutorial button.',
  ),
  ScreenSpec(
    'account',
    'My Account & Security',
    capability: '',
    group: 'Account',
    note:
        'Sign-in uses your password, phone code, primary Gmail and authenticator code. Fingerprint '
        'or screen lock only unlocks this app on this phone. Keep your authenticator on a separate '
        'device. To end a lost phone, revoke its device here or on the admin web.',
    objects: [ObjectSpec('This session', '/v1/admin/auth/session')],
    lists: [
      ListSpec(
        'Devices',
        '/v1/admin/auth/devices',
        columns: ['device_id', 'current', 'key_security_level', 'last_seen_at', 'revoked_at'],
        paged: false,
      ),
      ListSpec(
        'Sessions',
        '/v1/admin/auth/sessions',
        columns: [
          'session_id',
          'client_type',
          'created_at',
          'last_seen_at',
          'revoke_reason',
          'current',
        ],
        paged: false,
      ),
      ListSpec(
        'Security alerts',
        '/v1/admin/auth/alerts',
        columns: ['alert_type', 'channel', 'created_at'],
        paged: false,
      ),
      ListSpec(
        'Recoveries',
        '/v1/admin/recovery',
        columns: ['recovery_id', 'operation', 'status', 'effective_at'],
        paged: false,
      ),
    ],
    actions: [
      ActionSpec(
        'Change password',
        '/v1/admin/auth/password',
        fields: [FieldSpec('new_password', 'New password', kind: FieldKind.secret, required: true)],
        confirm: 'Changing the password ends this session. You will sign in again.',
        endsSession: true,
      ),
      ActionSpec(
        'Revoke this device',
        '/v1/admin/auth/devices/{device_id}/revoke',
        eligible: {
          'revoked_at': [null],
        },
        confirm: 'This ends the device\'s sessions. It must sign in with every factor again.',
      ),
      ActionSpec(
        'Cancel this recovery',
        '/v1/admin/recovery/{recovery_id}/cancel',
        fields: [reason],
        eligible: {
          'status': ['PENDING'],
        },
      ),
      ActionSpec(
        'Sign out every session',
        '/v1/admin/auth/sessions/revoke-all',
        confirm: 'Sign out every session, including this one?',
        endsSession: true,
      ),
    ],
  ),
];

/// The sidebar's groups, in order. Detail screens have no group.
Map<String, List<ScreenSpec>> get navigationGroups {
  final groups = <String, List<ScreenSpec>>{};
  for (final screen in screens) {
    final group = screen.group;
    if (group != null) (groups[group] ??= []).add(screen);
  }
  return groups;
}

ScreenSpec screenById(String id) => screens.firstWhere((screen) => screen.id == id);

/// `{name}` placeholders in a path.
Iterable<String> placeholders(String path) =>
    RegExp(r'\{(\w+)\}').allMatches(path).map((match) => match.group(1)!);
