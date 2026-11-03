/// The promotional bonus the user claims (owner D-124), shaped like the consumer contract
/// (`BonusStatusOut`, `BonusOut`, `BonusClaimOut`). The amount is the server's display
/// string; the campaign's size is never sent to the app.
library;

import '../../../core/network/json_fields.dart';
import '../../shared/value_models.dart';

enum BonusUsableState {
  usable('USABLE'),
  locked('LOCKED'),
  revoked('REVOKED');

  const BonusUsableState(this.code);

  final String code;

  static BonusUsableState of(String code) => values.firstWhere((s) => s.code == code, orElse: malformedResponse);
}

/// `BonusOut`.
class WelcomeBonus {
  const WelcomeBonus({required this.bonusId, required this.amount, required this.state, required this.claimed});

  factory WelcomeBonus.fromJson(Object? value) {
    final json = asJsonObject(value);
    return WelcomeBonus(
      bonusId: json.str('bonus_id'),
      amount: Money.fromJson(json['amount']),
      state: BonusUsableState.of(json.str('state')),
      claimed: json.flag('claimed'),
    );
  }

  final String bonusId;
  final Money amount;
  final BonusUsableState state;
  final bool claimed;
}

/// `BonusStatusOut`: [claimable] is the server's decision to show the claim screen.
class BonusStatus {
  const BonusStatus({required this.claimable, this.bonus});

  factory BonusStatus.fromJson(Object? value) {
    final json = asJsonObject(value);
    final bonus = json['bonus'];
    return BonusStatus(claimable: json.flag('claimable'), bonus: bonus == null ? null : WelcomeBonus.fromJson(bonus));
  }

  static const BonusStatus none = BonusStatus(claimable: false);

  final bool claimable;
  final WelcomeBonus? bonus;
}

/// `BonusClaimOut`.
class BonusClaim {
  const BonusClaim({required this.bonusId, required this.claimId, required this.amount});

  factory BonusClaim.fromJson(Object? value) {
    final json = asJsonObject(value);
    return BonusClaim(
      bonusId: json.str('bonus_id'),
      claimId: json.str('claim_id'),
      amount: Money.fromJson(json['amount']),
    );
  }

  final String bonusId;
  final String claimId;
  final Money amount;
}
