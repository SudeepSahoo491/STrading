/// Response shapes for MY (UI_SPEC §9; screen spec §8): rewards, the promotional bonus,
/// behaviour points, the Balance Record, sessions and the order detail fields the
/// review composer needs.
///
/// Every value is the server's display string or state. The app never adds rewards
/// up, never derives a remaining capacity, a bonus state or a restriction, and a
/// state the contract does not list is a protocol failure, never a guess.
library;

import '../../../core/network/json_fields.dart';
import '../../shared/value_models.dart';

/// `RewardTotalsOut`: Total Reward = Purchase Rewards + Confirmed Referral Commission,
/// all three supplied by the server (C-014, D-072).
class RewardTotals {
  const RewardTotals({required this.purchaseRewards, required this.confirmedCommission, required this.totalReward});

  factory RewardTotals.fromJson(Object? value) {
    final json = asJsonObject(value);
    return RewardTotals(
      purchaseRewards: Money.fromJson(json['purchase_rewards']),
      confirmedCommission: Money.fromJson(json['confirmed_referral_commission']),
      totalReward: Money.fromJson(json['total_reward']),
    );
  }

  final Money purchaseRewards;
  final Money confirmedCommission;
  final Money totalReward;
}

/// `RewardSummaryOut`.
class RewardsOverview {
  const RewardsOverview({required this.today, required this.total, this.label});

  factory RewardsOverview.fromJson(Object? value) {
    final json = asJsonObject(value);
    return RewardsOverview(
      today: RewardTotals.fromJson(json['today']),
      total: RewardTotals.fromJson(json['total']),
      label: json.optStr('label'),
    );
  }

  final RewardTotals today;
  final RewardTotals total;
  final String? label;
}

T _enumOf<T extends Enum>(List<T> values, String Function(T) code, String value) =>
    values.firstWhere((v) => code(v) == value, orElse: malformedResponse);

/// `RewardEntryOut.entry_type`.
enum RewardEntryType {
  purchaseReward('PURCHASE_REWARD'),
  sellerEvidenceReward('SELLER_EVIDENCE_REWARD'),
  adjustment('ADJUSTMENT'),
  reversal('REVERSAL');

  const RewardEntryType(this.code);

  final String code;

  static RewardEntryType of(String value) => _enumOf(values, (t) => t.code, value);
}

/// `RewardEntryOut`: one reward history line, with the server's description.
class RewardEntry {
  const RewardEntry({
    required this.entryId,
    required this.type,
    required this.description,
    required this.amount,
    required this.orderId,
    required this.createdAt,
  });

  factory RewardEntry.fromJson(Object? value) {
    final json = asJsonObject(value);
    return RewardEntry(
      entryId: json.str('entry_id'),
      type: RewardEntryType.of(json.str('entry_type')),
      description: json.str('description'),
      amount: Money.fromJson(json['amount']),
      orderId: json.optStr('order_id'),
      createdAt: json.time('created_at'),
    );
  }

  final String entryId;
  final RewardEntryType type;
  final String description;
  final Money amount;
  final String? orderId;
  final DateTime createdAt;
}

/// `PromotionalBonusOut.state` (D-073, D-076: every restriction is reversible).
enum BonusState {
  usable('USABLE'),
  locked('LOCKED'),
  revoked('REVOKED');

  const BonusState(this.code);

  final String code;

  static BonusState of(String value) => _enumOf(values, (s) => s.code, value);
}

/// `PromotionalBonusOut`: the first-1000 bonus, a capacity credit (D-070), never cash.
class PromotionalBonus {
  const PromotionalBonus({
    required this.amount,
    required this.state,
    required this.description,
    required this.grantedAt,
  });

  factory PromotionalBonus.fromJson(Object? value) {
    final json = asJsonObject(value);
    return PromotionalBonus(
      amount: Money.fromJson(json['amount']),
      state: BonusState.of(json.str('state')),
      description: json.str('description'),
      grantedAt: json.time('granted_at'),
    );
  }

  final Money amount;
  final BonusState state;

  /// The server's text ("Promotional bonus. Adds to the price you can set when listing. Not cash.").
  final String description;
  final DateTime grantedAt;
}

/// The page metadata of the reward history: the bonus (only on the response) and the
/// server's label.
class RewardHistoryMeta {
  const RewardHistoryMeta({this.bonus, this.label});

  final PromotionalBonus? bonus;
  final String? label;
}

/// `BehaviourSummaryOut.restrictions[]`.
enum RestrictionSource {
  behaviourFloor('BEHAVIOUR_FLOOR'),
  referralAccountability('REFERRAL_ACCOUNTABILITY'),
  adminDecision('ADMIN_DECISION');

  const RestrictionSource(this.code);

  final String code;

  static RestrictionSource of(String value) => _enumOf(values, (s) => s.code, value);
}

/// `OpenCaseOut.case_type`.
enum CaseType {
  intervention('INTERVENTION'),
  referralAccountability('REFERRAL_ACCOUNTABILITY');

  const CaseType(this.code);

  final String code;

  static CaseType of(String value) => _enumOf(values, (t) => t.code, value);
}

/// `OpenCaseOut`: an open intervention or referral-accountability case.
class OpenCase {
  const OpenCase({required this.caseId, required this.type, required this.helpRequested});

  factory OpenCase.fromJson(Object? value) {
    final json = asJsonObject(value);
    return OpenCase(
      caseId: json.str('case_id'),
      type: CaseType.of(json.str('case_type')),
      helpRequested: json.flag('help_requested'),
    );
  }

  final String caseId;
  final CaseType type;
  final bool helpRequested;
}

/// `BehaviourSummaryOut` (D-076).
class BehaviourSummary {
  const BehaviourSummary({
    required this.points,
    required this.display,
    required this.restricted,
    required this.restrictions,
    required this.openCases,
    required this.rulesText,
    required this.rulesVersion,
  });

  factory BehaviourSummary.fromJson(Object? value) {
    final json = asJsonObject(value);
    return BehaviourSummary(
      points: json.str('points'),
      display: json.str('points_display'),
      restricted: json.flag('restricted'),
      restrictions: [
        for (final item in json.list('restrictions')) RestrictionSource.of(item is String ? item : malformedResponse()),
      ],
      openCases: [for (final item in json.list('open_cases')) OpenCase.fromJson(item)],
      rulesText: json.optStr('rules_text'),
      rulesVersion: json.integer('rules_version'),
    );
  }

  /// The server's points ("8.0"), used only to draw the meter.
  final String points;

  /// "8.0 / 10".
  final String display;
  final bool restricted;
  final List<RestrictionSource> restrictions;
  final List<OpenCase> openCases;
  final String? rulesText;
  final int rulesVersion;

  double? get meterPoints => double.tryParse(points);

  /// An open case on which help has not been asked yet: "Ask for help" is offered.
  bool get canAskForHelp => openCases.any((c) => !c.helpRequested);

  bool get helpRequested => openCases.isNotEmpty && openCases.every((c) => c.helpRequested);
}

/// `BehaviourEventOut`: one behaviour change with the server's description.
class BehaviourEvent {
  const BehaviourEvent({
    required this.ruleCode,
    required this.description,
    required this.change,
    required this.pointsBefore,
    required this.pointsAfter,
    required this.orderId,
    required this.createdAt,
  });

  factory BehaviourEvent.fromJson(Object? value) {
    final json = asJsonObject(value);
    return BehaviourEvent(
      ruleCode: json.str('rule_code'),
      description: json.str('description'),
      change: json.str('change'),
      pointsBefore: json.str('points_before'),
      pointsAfter: json.str('points_after'),
      orderId: json.optStr('order_id'),
      createdAt: json.time('created_at'),
    );
  }

  final String ruleCode;
  final String description;

  /// The server's signed change, for example "-2.0".
  final String change;
  final String pointsBefore;
  final String pointsAfter;
  final String? orderId;
  final DateTime createdAt;
}

/// Balance Record tabs (`side`) and chips (`category`), as the contract lists them.
enum RecordSide {
  income('INCOME', 'Income'),
  expense('EXPENSE', 'Expense');

  const RecordSide(this.code, this.label);

  final String code;
  final String label;

  static RecordSide of(String value) => _enumOf(values, (s) => s.code, value);

  /// The documented chips of each tab (UI_SPEC §9).
  List<RecordCategory> get chips => switch (this) {
    RecordSide.income => const [
      RecordCategory.all,
      RecordCategory.buy,
      RecordCategory.reward,
      RecordCategory.commission,
      RecordCategory.system,
    ],
    RecordSide.expense => const [RecordCategory.all, RecordCategory.sell, RecordCategory.system],
  };
}

enum RecordCategory {
  all('ALL', 'All'),
  buy('BUY', 'Buy'),
  reward('REWARD', 'Reward'),
  commission('COMMISSION', 'Commission'),
  system('SYSTEM', 'System'),
  sell('SELL', 'Sell');

  const RecordCategory(this.code, this.label);

  final String code;
  final String label;

  static RecordCategory of(String value) => _enumOf(values, (c) => c.code, value);
}

/// `BalanceRecordEventOut` (D-084): the server's description, signed amount, time and
/// the remaining selling capacity after the event (absent while it is not shown).
class BalanceRecordEvent {
  const BalanceRecordEvent({
    required this.eventId,
    required this.category,
    required this.description,
    required this.signedAmount,
    required this.occurredAt,
    required this.remaining,
  });

  factory BalanceRecordEvent.fromJson(Object? value) {
    final json = asJsonObject(value);
    final remaining = json['remaining_selling_capacity'];
    return BalanceRecordEvent(
      eventId: json.str('event_id'),
      category: RecordCategory.of(json.str('category')),
      description: json.str('description'),
      signedAmount: json.str('signed_amount'),
      occurredAt: json.time('occurred_at'),
      remaining: remaining == null ? null : Money.fromJson(remaining),
    );
  }

  final String eventId;
  final RecordCategory category;
  final String description;

  /// "+₹500.00" / "-₹299.00".
  final String signedAmount;
  final DateTime occurredAt;
  final Money? remaining;
}

/// The Balance Record page metadata: whether the remaining line is shown at all, its
/// label and the footer (all the server's).
class BalanceRecordMeta {
  const BalanceRecordMeta({required this.remainingShown, required this.remainingLabel, this.label});

  final bool remainingShown;
  final String remainingLabel;
  final String? label;
}

/// `SessionOut`: the permitted session metadata only (no IP, token or device ID).
class AccountSession {
  const AccountSession({
    required this.sessionId,
    required this.platform,
    required this.appVersion,
    required this.createdAt,
    required this.lastSeenAt,
    required this.current,
  });

  factory AccountSession.fromJson(Object? value) {
    final json = asJsonObject(value);
    return AccountSession(
      sessionId: json.str('session_id'),
      platform: json.str('platform'),
      appVersion: json.str('app_version'),
      createdAt: json.time('created_at'),
      lastSeenAt: json.time('last_seen_at'),
      current: json.flag('current'),
    );
  }

  final String sessionId;
  final String platform;
  final String appVersion;
  final DateTime createdAt;
  final DateTime lastSeenAt;
  final bool current;
}

/// The two fields of `OrderOut` the review composer needs (the product to review).
class OrderProduct {
  const OrderProduct({required this.orderId, required this.productId});

  factory OrderProduct.fromJson(Object? value) {
    final json = asJsonObject(value);
    return OrderProduct(orderId: json.str('order_id'), productId: json.str('product_id'));
  }

  final String orderId;
  final String productId;
}
