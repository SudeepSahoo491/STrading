/// HOME reads (screen spec §3): the reward summary, the user's orders as buyer and as
/// seller, and the user's listings. Reads only; nothing here changes server state.
library;

import '../../../core/network/api_client.dart';
import '../../../core/network/api_paths.dart';
import '../../../core/network/json_fields.dart';
import '../../shared/loading.dart';
import 'home_models.dart';

class HomeRepository {
  HomeRepository(this._api);

  final ApiClient _api;

  static const int pageSize = 20;

  Future<RewardSummary> rewardSummary() async => RewardSummary.fromJson((await _api.get(ApiPaths.rewardsSummary)).data);

  Future<PageOf<OrderSummary, Null>> orders(OrderRole role, String? cursor) async {
    final response = await _api.get(ApiPaths.orders, query: _query(cursor, {'role': role.query}));
    final json = response.object;
    return PageOf(
      items: [for (final item in json.list('items')) OrderSummary.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
    );
  }

  Future<PageOf<ListingSummary, Null>> myListings(String? cursor) async {
    final response = await _api.get(ApiPaths.myListings, query: _query(cursor));
    final json = response.object;
    return PageOf(
      items: [for (final item in json.list('items')) ListingSummary.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
    );
  }

  static Map<String, String> _query(String? cursor, [Map<String, String> extra = const {}]) => {
    ...extra,
    'limit': '$pageSize',
    if (cursor != null) 'cursor': cursor,
  };
}
