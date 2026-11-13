/// Money and Purchase Reward as the server returns them (`MoneyOut`, `RewardOut`). The
/// app shows `display` and never formats or computes an amount; `amount_paise` is
/// kept only so a response can be checked, never for arithmetic in the UI.
library;

import '../../core/network/json_fields.dart';

class Money {
  const Money({required this.amountPaise, required this.display});

  factory Money.fromJson(Object? value) {
    final json = asJsonObject(value);
    return Money(amountPaise: json.integer('amount_paise'), display: json.str('display'));
  }

  final int amountPaise;

  /// For example "₹2,129".
  final String display;
}

/// A Purchase Reward: platform credit, never cash (D-065, D-072).
class Reward {
  const Reward({required this.display, required this.label});

  factory Reward.fromJson(Object? value) {
    final json = asJsonObject(value);
    return Reward(display: json.str('display'), label: json.str('label'));
  }

  /// For example "₹136.99".
  final String display;

  /// The server's card format, for example "₹136.99 (6.2% + ₹5)" (UI_SPEC §1).
  final String label;
}
