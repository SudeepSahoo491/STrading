/// The active-order strip's data source (C-12; screen spec §2.1). The strip appears on
/// HOME and BUY only while one of the user's orders needs their action, as reported by
/// the backend's `next_action`.
///
/// The order list carries `next_action` (D-4), so nothing is inferred from a status.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/network/api_client.dart';
import '../../core/network/api_paths.dart';
import '../../core/network/json_fields.dart';
import '../../core/providers.dart';
import 'account_scope.dart';

/// The API client already retries reads, so a provider never adds its own retry timer.
Duration? noProviderRetry(int _, Object _) => null;

/// An order that needs the user's action, exactly as the server describes it.
class ActiveOrder {
  const ActiveOrder({required this.orderId, required this.title, required this.nextAction, this.amount});

  final String orderId;
  final String title;

  /// The server's `next_action` code.
  final String nextAction;

  /// The server's display string, for example "₹1,000".
  final String? amount;
}

abstract interface class ActiveOrderSource {
  /// The order that needs the user's action, or null.
  Future<ActiveOrder?> current();
}

/// The newest order that asks something of this user, from `GET /v1/orders`.
class LiveActiveOrderSource implements ActiveOrderSource {
  const LiveActiveOrderSource(this._api);

  final ApiClient _api;

  static const Set<String> _needsYou = {
    'PAY_AND_SUBMIT_EVIDENCE',
    'SUBMIT_EVIDENCE',
    'SUBMIT_ADDITIONAL_EVIDENCE',
    'PAY_REMAINING_AMOUNT',
    'REQUEST_HELP',
  };

  @override
  Future<ActiveOrder?> current() async {
    final json = (await _api.get(ApiPaths.orders, query: {'limit': '20'})).object;
    for (final item in json.list('items')) {
      final row = asJsonObject(item);
      final action = row.str('next_action');
      if (_needsYou.contains(action)) {
        return ActiveOrder(
          orderId: row.str('order_id'),
          title: row.str('title'),
          nextAction: action,
          amount: row.obj('amount').str('display'),
        );
      }
    }
    return null;
  }
}

final activeOrderSourceProvider = Provider<ActiveOrderSource>(
  (ref) => LiveActiveOrderSource(ref.watch(apiClientProvider)),
);

final activeOrderProvider = FutureProvider.autoDispose<ActiveOrder?>((ref) {
  ref.watch(accountScopeProvider);
  return ref.watch(activeOrderSourceProvider).current();
}, retry: noProviderRetry);

/// The next action in words (state spec §4.3), for the strip.
String nextActionText(String nextAction) => switch (nextAction) {
  'PAY_AND_SUBMIT_EVIDENCE' => 'Pay and submit your payment evidence',
  'SUBMIT_EVIDENCE' => 'Buyer has paid. Submit your UTR and screenshot',
  'SUBMIT_ADDITIONAL_EVIDENCE' => 'Add the evidence that was asked for',
  'PAY_REMAINING_AMOUNT' => 'Pay the remaining amount',
  'REQUEST_HELP' => 'Ask for help with this order',
  'OPEN_OWNED_ITEM' => 'Open it in Owned Things',
  _ => 'Open the order',
};
