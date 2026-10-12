/// MY calls (screen spec §8). Reads, plus three user actions the contract supports:
/// the behaviour help request (idempotent on the server), signing out another session,
/// and posting a review (with an `Idempotency-Key`). Nothing here creates, edits,
/// reverses or settles a ledger entry.
library;

import '../../../core/network/api_client.dart';
import '../../../core/network/api_paths.dart';
import '../../../core/network/idempotency.dart';
import '../../../core/network/json_fields.dart';
import '../../home/data/home_models.dart';
import '../../shared/loading.dart';
import 'my_models.dart';

class MyRepository {
  MyRepository(this._api);

  final ApiClient _api;

  static const int pageSize = 20;

  Future<RewardsOverview> rewards() async => RewardsOverview.fromJson((await _api.get(ApiPaths.rewardsSummary)).data);

  Future<PageOf<RewardEntry, RewardHistoryMeta>> rewardHistory(String? cursor) async {
    final json = (await _api.get(ApiPaths.rewardsHistory, query: _query(cursor))).object;
    final bonus = json['promotional_bonus'];
    return PageOf(
      items: [for (final item in json.list('items')) RewardEntry.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
      meta: RewardHistoryMeta(
        bonus: bonus == null ? null : PromotionalBonus.fromJson(bonus),
        label: json.optStr('label'),
      ),
    );
  }

  Future<BehaviourSummary> behaviour() async =>
      BehaviourSummary.fromJson((await _api.get(ApiPaths.behaviourSummary)).data);

  Future<PageOf<BehaviourEvent, Null>> behaviourHistory(String? cursor) async {
    final json = (await _api.get(ApiPaths.behaviourHistory, query: _query(cursor))).object;
    return PageOf(
      items: [for (final item in json.list('items')) BehaviourEvent.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
    );
  }

  /// Asks for help on the open case(s); asking again changes nothing (D-076). Returns
  /// the cases the server now marks as asked.
  Future<List<OpenCase>> requestHelp() async {
    final json = (await _api.send('POST', ApiPaths.behaviourHelpRequest)).object;
    return [for (final item in json.list('requested')) OpenCase.fromJson(item)];
  }

  Future<PageOf<BalanceRecordEvent, BalanceRecordMeta>> balanceRecord(
    RecordSide side,
    RecordCategory category,
    String? cursor,
  ) async {
    final response = await _api.get(
      ApiPaths.balanceRecord,
      query: {'side': side.code, 'category': category.code, ..._query(cursor)},
    );
    final json = response.object;
    // The answer must be for the tab and chip asked for.
    if (RecordSide.of(json.str('side')) != side || RecordCategory.of(json.str('category')) != category) {
      malformedResponse();
    }
    return PageOf(
      items: [for (final item in json.list('items')) BalanceRecordEvent.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
      meta: BalanceRecordMeta(
        remainingShown: json.flag('remaining_shown'),
        remainingLabel: json.str('remaining_label'),
        label: json.optStr('label'),
      ),
    );
  }

  /// Purchases (`role=BUYER`) and Sales (`role=SELLER`).
  Future<PageOf<OrderSummary, Null>> orders(OrderRole role, String? cursor) async {
    final json = (await _api.get(ApiPaths.orders, query: {'role': role.query, ..._query(cursor)})).object;
    return PageOf(
      items: [for (final item in json.list('items')) OrderSummary.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
    );
  }

  Future<List<AccountSession>> sessions() async {
    final json = (await _api.get(ApiPaths.authSessions)).object;
    return [for (final item in json.list('sessions')) AccountSession.fromJson(item)];
  }

  /// Signs out another session (the current one signs out through the session manager).
  Future<void> revokeSession(String sessionId) => _api.send('DELETE', ApiPaths.session(sessionId));

  Future<OrderProduct> orderProduct(String orderId) async =>
      OrderProduct.fromJson((await _api.get(ApiPaths.order(orderId))).data);

  /// Posts a review of a completed purchase; the server decides eligibility (buyer
  /// only, completed and not refunded, one per order and product, final once posted).
  Future<void> postReview({
    required String productId,
    required String orderId,
    required int rating,
    String? text,
    required IdempotentAction action,
  }) async {
    await _api.send(
      'POST',
      ApiPaths.reviews(productId),
      body: {'order_id': orderId, 'rating': rating, 'text': ?text},
      action: action,
    );
  }

  static Map<String, String> _query(String? cursor) => {'limit': '$pageSize', 'cursor': ?cursor};
}
