/// Response shapes for orders, evidence and refunds (UI_SPEC §6, §7, §9; API_CONTRACT §6, §7).
/// Every status, message and action is the server's; the app decides nothing from them.
library;

import '../../../core/network/json_fields.dart';
import '../../shared/value_models.dart';

/// The frozen payment instruction (`InstructionOut`). The full details arrive only for the buyer
/// while the order awaits payment; otherwise the masked values.
class PaymentInstruction {
  const PaymentInstruction({
    required this.route,
    required this.amount,
    required this.expiresAt,
    required this.note,
    this.beneficiaryName,
    this.accountNumber,
    this.accountLast4,
    this.ifsc,
    this.upiVpa,
    this.upiVpaMasked,
    this.qrUrl,
  });

  factory PaymentInstruction.fromJson(Object? value) {
    final json = asJsonObject(value);
    return PaymentInstruction(
      route: json.str('route'),
      amount: Money.fromJson(json['amount']),
      expiresAt: json.time('expires_at'),
      note: json.str('note'),
      beneficiaryName: json.optStr('beneficiary_name'),
      accountNumber: json.optStr('account_number'),
      accountLast4: json.optStr('account_last4'),
      ifsc: json.optStr('ifsc'),
      upiVpa: json.optStr('upi_vpa'),
      upiVpaMasked: json.optStr('upi_vpa_masked'),
      qrUrl: json.optStr('qr_url'),
    );
  }

  final String route;
  final Money amount;
  final DateTime expiresAt;
  final String note;
  final String? beneficiaryName;
  final String? accountNumber;
  final String? accountLast4;
  final String? ifsc;
  final String? upiVpa;
  final String? upiVpaMasked;
  final String? qrUrl;

  /// True when the server sent the details needed to pay.
  bool get canPay => accountNumber != null || upiVpa != null || qrUrl != null;
}

/// The buyer's separate account penalty (D-076 item 4), never merged into the order amount.
class OutstandingPenalty {
  const OutstandingPenalty({
    required this.penalty,
    required this.totalObligation,
    required this.payableToSeller,
    required this.note,
  });

  factory OutstandingPenalty.fromJson(Object? value) {
    final json = asJsonObject(value);
    return OutstandingPenalty(
      penalty: Money.fromJson(json['penalty']),
      totalObligation: Money.fromJson(json['total_obligation']),
      payableToSeller: Money.fromJson(json['payable_to_seller']),
      note: json.str('note'),
    );
  }

  final Money penalty;
  final Money totalObligation;
  final Money payableToSeller;
  final String note;
}

/// What stays pending until the backend completes the order (§62).
class PendingFlags {
  const PendingFlags({
    required this.productAccess,
    required this.licence,
    required this.reward,
    required this.resaleCapacity,
  });

  factory PendingFlags.fromJson(Object? value) {
    final json = asJsonObject(value);
    return PendingFlags(
      productAccess: json.flag('product_access'),
      licence: json.flag('licence'),
      reward: json.flag('reward'),
      resaleCapacity: json.flag('resale_capacity'),
    );
  }

  final bool productAccess;
  final bool licence;
  final bool reward;
  final bool resaleCapacity;

  bool get any => productAccess || licence || reward || resaleCapacity;
}

/// When a seller who missed the deadline may still send evidence (`LateWindowOut`, D-119).
class LateWindow {
  const LateWindow({required this.state, required this.opensAt, required this.closesAt, required this.note});

  factory LateWindow.fromJson(Object? value) {
    final json = asJsonObject(value);
    return LateWindow(
      state: json.str('state'),
      opensAt: json.time('opens_at'),
      closesAt: json.time('closes_at'),
      note: json.str('note'),
    );
  }

  /// `NOT_YET`, `LATE` or `CLOSED`.
  final String state;
  final DateTime opensAt;
  final DateTime closesAt;
  final String note;
}

/// One order for its buyer or seller (`OrderOut`).
class OrderDetail {
  const OrderDetail({
    required this.orderId,
    required this.isBuyer,
    required this.status,
    required this.message,
    required this.nextAction,
    required this.title,
    required this.amount,
    required this.paymentRoute,
    required this.pending,
    required this.buyerEvidenceStatus,
    required this.sellerEvidenceStatus,
    required this.lockExpiresAt,
    required this.createdAt,
    this.purchaseReward,
    this.sellerBonus,
    this.outstandingPenalty,
    this.paymentShortfall,
    this.instruction,
    this.reviewRequest,
    this.reviewCaseId,
    this.sellerEvidenceDeadline,
    this.sellerLateWindow,
    this.settlementStatus,
    this.completedAt,
  });

  factory OrderDetail.fromJson(Object? value) {
    final json = asJsonObject(value);
    final penalty = json['outstanding_penalty'];
    final shortfall = json['payment_shortfall'];
    final instruction = json['instruction'];
    final reward = json['purchase_reward'];
    final bonus = json['seller_bonus'];
    final late = json['seller_late_window'];
    return OrderDetail(
      orderId: json.str('order_id'),
      isBuyer: json.str('role') == 'BUYER',
      status: json.str('status'),
      message: json.optStr('message') ?? '',
      nextAction: json.str('next_action'),
      title: json.str('title'),
      amount: Money.fromJson(json['amount']),
      paymentRoute: json.str('payment_route'),
      pending: PendingFlags.fromJson(json['pending']),
      buyerEvidenceStatus: json.str('buyer_evidence_status'),
      sellerEvidenceStatus: json.str('seller_evidence_status'),
      lockExpiresAt: json.time('lock_expires_at'),
      createdAt: json.time('created_at'),
      purchaseReward: reward == null ? null : Money.fromJson(reward),
      sellerBonus: bonus == null ? null : Money.fromJson(bonus),
      outstandingPenalty: penalty == null ? null : OutstandingPenalty.fromJson(penalty),
      paymentShortfall: shortfall == null ? null : Money.fromJson(shortfall),
      instruction: instruction == null ? null : PaymentInstruction.fromJson(instruction),
      reviewRequest: json.optStr('review_request'),
      reviewCaseId: json.optStr('review_case_id'),
      sellerEvidenceDeadline: json.optTime('seller_evidence_deadline'),
      sellerLateWindow: late == null ? null : LateWindow.fromJson(late),
      settlementStatus: json.optStr('settlement_status'),
      completedAt: json.optTime('completed_at'),
    );
  }

  final String orderId;
  final bool isBuyer;
  final String status;
  final String message;
  final String nextAction;
  final String title;
  final Money amount;
  final String paymentRoute;
  final PendingFlags pending;
  final String buyerEvidenceStatus;
  final String sellerEvidenceStatus;
  final DateTime lockExpiresAt;
  final DateTime createdAt;
  final Money? purchaseReward;
  final Money? sellerBonus;
  final OutstandingPenalty? outstandingPenalty;
  final Money? paymentShortfall;
  final PaymentInstruction? instruction;
  final String? reviewRequest;
  final String? reviewCaseId;
  final DateTime? sellerEvidenceDeadline;
  final LateWindow? sellerLateWindow;
  final String? settlementStatus;
  final DateTime? completedAt;

  /// The server is working or waiting; the screen refreshes itself while this is true.
  bool get waiting => nextAction.startsWith('WAIT_');
}

/// A refund evidence file's state (state spec §9).
class RefundEvidence {
  const RefundEvidence({required this.evidenceId, required this.status});

  factory RefundEvidence.fromJson(Object? value) {
    final json = asJsonObject(value);
    return RefundEvidence(evidenceId: json.str('evidence_id'), status: json.str('status'));
  }

  final String evidenceId;
  final String status;
}

/// One refund or pricing-dispute case as the caller may see it (`RefundCaseOut`).
class RefundCase {
  const RefundCase({
    required this.refundId,
    required this.orderId,
    required this.isBuyer,
    required this.status,
    required this.message,
    required this.createdAt,
    required this.evidence,
    this.refundAmount,
    this.amountOnHold,
  });

  factory RefundCase.fromJson(Object? value) {
    final json = asJsonObject(value);
    final amount = json['refund_amount'];
    final hold = json['amount_on_hold'];
    return RefundCase(
      refundId: json.str('refund_id'),
      orderId: json.str('order_id'),
      isBuyer: json.str('role') == 'BUYER',
      status: json.str('status'),
      message: json.optStr('message') ?? '',
      createdAt: json.time('created_at'),
      evidence: [for (final item in json.list('evidence')) RefundEvidence.fromJson(item)],
      refundAmount: amount == null ? null : Money.fromJson(amount),
      amountOnHold: hold == null ? null : Money.fromJson(hold),
    );
  }

  final String refundId;
  final String orderId;
  final bool isBuyer;
  final String status;
  final String message;
  final DateTime createdAt;
  final List<RefundEvidence> evidence;
  final Money? refundAmount;
  final Money? amountOnHold;

  /// The server asks this seller for refund evidence.
  bool get sellerMayAddEvidence => !isBuyer && status == 'AWAITING_SELLER_REFUND';
}
