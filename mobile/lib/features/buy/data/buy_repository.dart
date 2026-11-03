/// BUY requests (screen spec §4). Discovery filters, the title search (owner D-124) and
/// sorting are applied by the server (D-049 item 3): the app sends the band, the search
/// and the sort and never filters locally.
/// A report is not a money, entitlement or evidence mutation, so it carries no
/// idempotency key; the server returns the same open report when it is repeated.
library;

import '../../../core/network/api_client.dart';
import '../../../core/network/api_paths.dart';
import '../../../core/network/json_fields.dart';
import '../../shared/loading.dart';
import 'buy_models.dart';

class BuyRepository {
  BuyRepository(this._api);

  final ApiClient _api;

  static const int pageSize = 20;

  Future<PageOf<ListingCard, DiscoveryMeta>> discover({
    required String? bandId,
    required DiscoverySort sort,
    required String? cursor,
    String? search,
  }) async {
    final response = await _api.get(
      ApiPaths.listings,
      query: {
        'sort': sort.query,
        'limit': '$pageSize',
        if (bandId != null) 'price_band': bandId,
        if (search != null) 'q': search,
        if (cursor != null) 'cursor': cursor,
      },
    );
    final json = response.object;
    return PageOf(
      items: [for (final item in json.list('items')) ListingCard.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
      meta: DiscoveryMeta(bands: [for (final band in json.list('price_bands')) PriceBand.fromJson(band)]),
    );
  }

  Future<ListingDetail> listing(String listingId) async =>
      ListingDetail.fromJson((await _api.get(ApiPaths.listing(listingId))).data);

  Future<PageOf<Review, ReviewSummary>> reviews(String productId, {String? cursor, int limit = pageSize}) async {
    final response = await _api.get(
      ApiPaths.reviews(productId),
      query: {'limit': '$limit', if (cursor != null) 'cursor': cursor},
    );
    final json = response.object;
    return PageOf(
      items: [for (final item in json.list('items')) Review.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
      meta: ReviewSummary.fromJson(json['summary']),
    );
  }

  Future<ReportReceipt> report({
    required String productId,
    required String listingId,
    required ReportCategory category,
    required String reason,
    List<String> uploadIds = const [],
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.report(productId),
      body: {
        'category': category.code,
        'reason': reason,
        'listing_id': listingId,
        if (uploadIds.isNotEmpty) 'attachment_upload_ids': uploadIds,
      },
    );
    return ReportReceipt.fromJson(response.data);
  }
}
