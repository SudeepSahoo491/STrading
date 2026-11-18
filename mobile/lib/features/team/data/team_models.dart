/// Response shapes for TEAM (`/v1/team`, `/v1/referral/*`; UI_SPEC §8, D-069, D-080).
///
/// Every value is the server's: counts, commission amounts, statuses and milestone
/// states. The app never adds commission up, never decides who qualifies and never
/// reads a Level B amount (the contract has none: masked usernames and a count only).
library;

import '../../../core/network/json_fields.dart';
import '../../shared/value_models.dart';

/// `ReferralCodeOut`: the caller's code and, once the referral domain exists (D-6),
/// the App Link that carries it.
class ReferralCode {
  const ReferralCode({required this.code, required this.shareLink, required this.status});

  factory ReferralCode.fromJson(Object? value) {
    final json = asJsonObject(value);
    return ReferralCode(
      code: json.str('code'),
      shareLink: json.optStr('share_link'),
      status: ReferralCodeStatus.of(json.str('status')),
    );
  }

  final String code;
  final String? shareLink;
  final ReferralCodeStatus status;
}

/// `ReferralCodeOut.status`; any other value is a protocol failure, never guessed.
enum ReferralCodeStatus {
  active('ACTIVE'),
  blocked('BLOCKED');

  const ReferralCodeStatus(this.code);

  final String code;

  static ReferralCodeStatus of(String code) => values.firstWhere((s) => s.code == code, orElse: malformedResponse);
}

/// `ReferralDashboardOut` (§29; D-080 item 5: commission is credited at completion).
class ReferralDashboard {
  const ReferralDashboard({
    required this.totalDirectReferrals,
    required this.activeDirectReferrals,
    required this.levelATransactions,
    required this.eligibleVolume,
    required this.commissionToday,
    required this.commissionTotal,
    required this.commissionPending,
    required this.commissionReversed,
    required this.label,
    this.commissionRateBps,
  });

  factory ReferralDashboard.fromJson(Object? value) {
    final json = asJsonObject(value);
    return ReferralDashboard(
      totalDirectReferrals: json.integer('total_direct_referrals'),
      activeDirectReferrals: json.integer('active_direct_referrals'),
      levelATransactions: json.integer('level_a_transactions'),
      eligibleVolume: Money.fromJson(json['eligible_volume']),
      commissionToday: Money.fromJson(json['commission_earned_today']),
      commissionTotal: Money.fromJson(json['commission_earned_total']),
      commissionPending: Money.fromJson(json['commission_pending']),
      commissionReversed: Money.fromJson(json['commission_reversed']),
      label: json.optStr('label'),
      commissionRateBps: json.optInt('commission_rate_bps'),
    );
  }

  final int totalDirectReferrals;
  final int activeDirectReferrals;
  final int levelATransactions;
  final Money eligibleVolume;
  final Money commissionToday;
  final Money commissionTotal;

  /// Shown only when the server reports a pending amount (state spec §10).
  final Money commissionPending;
  final Money commissionReversed;

  /// The server's note on commission (platform credit, not cash).
  final String? label;

  /// The published Level A commission rate in basis points (250 = 2.5 %), or null
  /// (owner change request #15). Shown once, on the Team page.
  final int? commissionRateBps;
}

/// `TeamOut`: the TEAM tab's code and dashboard in one read.
class Team {
  const Team({required this.referral, required this.dashboard});

  factory Team.fromJson(Object? value) {
    final json = asJsonObject(value);
    return Team(
      referral: ReferralCode.fromJson(json['referral']),
      dashboard: ReferralDashboard.fromJson(json['dashboard']),
    );
  }

  final ReferralCode referral;
  final ReferralDashboard dashboard;
}

/// `LevelAItemOut`: a direct referral (D-069 allows the username; never a phone number).
class LevelAReferral {
  const LevelAReferral({
    required this.sequenceNo,
    required this.username,
    required this.eligiblePurchases,
    required this.commission,
    required this.joinedAt,
  });

  factory LevelAReferral.fromJson(Object? value) {
    final json = asJsonObject(value);
    return LevelAReferral(
      sequenceNo: json.integer('sequence_no'),
      username: json.str('username'),
      eligiblePurchases: json.integer('eligible_purchase_count'),
      commission: Money.fromJson(json['commission_earned']),
      joinedAt: json.time('joined_at'),
    );
  }

  final int sequenceNo;
  final String username;
  final int eligiblePurchases;

  /// The caller's own commission from this referral (platform credit).
  final Money commission;
  final DateTime joinedAt;
}

/// `LevelBItemOut`: display only. The contract carries a masked username and nothing
/// else, so no amount, commission or phone number can ever be shown (D-069).
class LevelBReferral {
  const LevelBReferral({required this.maskedUsername});

  factory LevelBReferral.fromJson(Object? value) =>
      LevelBReferral(maskedUsername: asJsonObject(value).str('masked_username'));

  final String maskedUsername;
}

/// The page metadata of Level B: the server's total count.
class LevelBMeta {
  const LevelBMeta({required this.totalCount});

  final int totalCount;
}

/// `CommissionOut.status`. PENDING is shown only when the server returns it (since D-080
/// commission is credited when the purchase completes).
enum CommissionStatus {
  pending('PENDING'),
  confirmed('CONFIRMED'),
  cancelled('CANCELLED'),
  reversed('REVERSED');

  const CommissionStatus(this.code);

  final String code;

  static CommissionStatus of(String code) => values.firstWhere((s) => s.code == code, orElse: malformedResponse);
}

/// `CommissionOut`: one Level A commission (0.5 %, one level only).
class Commission {
  const Commission({
    required this.commissionId,
    required this.referredUsername,
    required this.amount,
    required this.status,
    required this.createdAt,
    required this.statusAt,
  });

  factory Commission.fromJson(Object? value) {
    final json = asJsonObject(value);
    return Commission(
      commissionId: json.str('commission_id'),
      referredUsername: json.str('referred_username'),
      amount: Money.fromJson(json['amount']),
      status: CommissionStatus.of(json.str('status')),
      createdAt: json.time('created_at'),
      statusAt: json.time('status_at'),
    );
  }

  final String commissionId;
  final String referredUsername;
  final Money amount;
  final CommissionStatus status;
  final DateTime createdAt;
  final DateTime statusAt;
}

/// The page metadata of the commission history: the server's note.
class CommissionMeta {
  const CommissionMeta({this.label});

  final String? label;
}

/// `MilestoneOut.status`.
enum MilestoneStatus {
  locked('LOCKED'),
  claimable('CLAIMABLE'),
  claimed('CLAIMED');

  const MilestoneStatus(this.code);

  final String code;

  static MilestoneStatus of(String code) => values.firstWhere((s) => s.code == code, orElse: malformedResponse);
}

/// `MilestoneOut`: one referral milestone box (D-080 item 8), with the server's counts.
class Milestone {
  const Milestone({
    required this.code,
    required this.requiredReferrals,
    required this.completedReferrals,
    required this.reward,
    required this.status,
  });

  factory Milestone.fromJson(Object? value) {
    final json = asJsonObject(value);
    return Milestone(
      code: json.str('code'),
      requiredReferrals: json.integer('required_referrals'),
      completedReferrals: json.integer('completed_referrals'),
      reward: Money.fromJson(json['reward']),
      status: MilestoneStatus.of(json.str('status')),
    );
  }

  /// The path code for a claim (`^[A-Za-z]{1,4}$`).
  final String code;
  final int requiredReferrals;
  final int completedReferrals;
  final Money reward;
  final MilestoneStatus status;
}

/// `MilestonesOut`.
class Milestones {
  const Milestones({required this.completedReferrals, required this.milestones, this.note});

  factory Milestones.fromJson(Object? value) {
    final json = asJsonObject(value);
    return Milestones(
      completedReferrals: json.integer('completed_referrals'),
      milestones: [for (final item in json.list('milestones')) Milestone.fromJson(item)],
      note: json.optStr('note'),
    );
  }

  final int completedReferrals;
  final List<Milestone> milestones;
  final String? note;

  /// The first box the server has not marked claimed, in the server's order (the TEAM
  /// link card shows its progress, C-10).
  Milestone? get nearest {
    for (final milestone in milestones) {
      if (milestone.status != MilestoneStatus.claimed) return milestone;
    }
    return null;
  }
}

/// `MilestoneClaimOut`.
class MilestoneClaim {
  const MilestoneClaim({required this.claimId, required this.reward, this.note});

  factory MilestoneClaim.fromJson(Object? value) {
    final json = asJsonObject(value);
    if (json['status'] != null && json['status'] != 'CLAIMED') malformedResponse();
    return MilestoneClaim(
      claimId: json.str('claim_id'),
      reward: Money.fromJson(json['reward']),
      note: json.optStr('note'),
    );
  }

  final String claimId;
  final Money reward;
  final String? note;
}
