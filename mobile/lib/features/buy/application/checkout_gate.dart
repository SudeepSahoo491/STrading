/// Where "Lock order" leads from the Buy confirmation sheet (screen spec §4.5).
///
/// Checkout (`POST /v1/orders`, the payment instruction and the evidence form) is a
/// later feature gate, and the payment route chosen at Buy is an open owner decision
/// (D-5: UI_SPEC §6 shows route tabs on the instruction screen, while D-062 and the
/// built API freeze one route when the order is created). Until both are settled the
/// only gate stops here: no order is created, no listing is locked, no idempotency
/// key is spent and no payment route is chosen or guessed.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

/// What the user confirmed: the listing only. Price and reward stay server values.
class BuyIntent {
  const BuyIntent({required this.listingId});

  final String listingId;
}

sealed class CheckoutStart {
  const CheckoutStart();
}

/// Checkout cannot start in this version; nothing happened on the server.
class CheckoutNotAvailable extends CheckoutStart {
  const CheckoutNotAvailable();

  static const String message =
      "Checkout isn't available in this version of the app yet. No order was created and nothing was reserved.";
}

abstract interface class CheckoutGate {
  CheckoutStart start(BuyIntent intent);
}

/// The gate while checkout and D-5 are pending.
class PendingCheckoutGate implements CheckoutGate {
  const PendingCheckoutGate();

  @override
  CheckoutStart start(BuyIntent intent) => const CheckoutNotAvailable();
}

final checkoutGateProvider = Provider<CheckoutGate>((ref) => const PendingCheckoutGate());
