/// The active-order strip's data source (C-12; screen spec §2.1). The strip appears on
/// HOME and BUY only while one of the user's orders needs their action, as reported by
/// the backend's `next_action`.
///
/// The order list (`GET /v1/orders`) carries neither `next_action` nor
/// `lock_expires_at` today, and the app must not infer them from the generic order
/// status (D-4). Until the contract supplies them, the only source reports no order,
/// so the strip is never shown on guessed data. The live source replaces
/// [AwaitingContractActiveOrderSource] once the order summary carries the fields.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

/// An order that needs the user's action, exactly as the server describes it.
class ActiveOrder {
  const ActiveOrder({required this.orderId, required this.title, required this.nextAction});

  final String orderId;
  final String title;

  /// The server's `next_action` code.
  final String nextAction;
}

abstract interface class ActiveOrderSource {
  /// The order that needs the user's action, or null.
  Future<ActiveOrder?> current();
}

/// The source while the order summary lacks `next_action` (D-4): never an order.
class AwaitingContractActiveOrderSource implements ActiveOrderSource {
  const AwaitingContractActiveOrderSource();

  @override
  Future<ActiveOrder?> current() async => null;
}

final activeOrderSourceProvider = Provider<ActiveOrderSource>((ref) => const AwaitingContractActiveOrderSource());

final activeOrderProvider = FutureProvider.autoDispose<ActiveOrder?>(
  (ref) => ref.watch(activeOrderSourceProvider).current(),
);

/// The next action in words (state spec §4.3), for the strip.
String nextActionText(String nextAction) => switch (nextAction) {
  'PAY_AND_SUBMIT_EVIDENCE' => 'Pay and submit your payment evidence',
  'SUBMIT_EVIDENCE' => 'Submit your evidence',
  'SUBMIT_ADDITIONAL_EVIDENCE' => 'Add the evidence that was asked for',
  'PAY_REMAINING_AMOUNT' => 'Pay the remaining amount',
  'REQUEST_HELP' => 'Ask for help with this order',
  'OPEN_OWNED_ITEM' => 'Open it in Owned Things',
  _ => 'Open the order',
};
