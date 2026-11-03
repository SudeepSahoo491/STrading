/// BUY state (Riverpod, D-090). Discovery, the listing detail and reviews are scoped
/// to the signed-in account; the detail and reviews are dropped when their screen
/// closes, so availability is always re-read from the server.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/providers.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../data/buy_models.dart';
import '../data/buy_repository.dart';

final buyRepositoryProvider = Provider<BuyRepository>((ref) => BuyRepository(ref.watch(apiClientProvider)));

/// What discovery asks the server for: at most one price band (no "All" chip; tapping
/// the selected band clears it), one sort order (D-049 item 3) and an optional search by
/// product title (owner D-124). The server searches; the app never filters locally.
class DiscoveryQuery {
  const DiscoveryQuery({this.bandId, this.sort = DiscoverySort.newest, this.search});

  final String? bandId;
  final DiscoverySort sort;

  /// The title search the server applies; null without one (fewer than [minSearch] letters).
  final String? search;

  static const int minSearch = 2;
  static const int maxSearch = 60;

  /// Spaces collapsed, at most [maxSearch] characters; null when too short to search.
  static String? normalize(String text) {
    final words = text.trim().split(RegExp(r'\s+')).join(' ');
    final cut = words.length > maxSearch ? words.substring(0, maxSearch).trimRight() : words;
    return cut.length < minSearch ? null : cut;
  }
}

class DiscoveryQueryNotifier extends Notifier<DiscoveryQuery> {
  @override
  DiscoveryQuery build() {
    ref.watch(accountScopeProvider);
    return const DiscoveryQuery();
  }

  void toggleBand(String bandId) =>
      state = DiscoveryQuery(bandId: state.bandId == bandId ? null : bandId, sort: state.sort, search: state.search);

  void sortBy(DiscoverySort sort) {
    if (sort != state.sort) state = DiscoveryQuery(bandId: state.bandId, sort: sort, search: state.search);
  }

  /// Searches by product title; text too short to search clears the search.
  void search(String text) {
    final search = DiscoveryQuery.normalize(text);
    if (search != state.search) state = DiscoveryQuery(bandId: state.bandId, sort: state.sort, search: search);
  }
}

final discoveryQueryProvider = NotifierProvider<DiscoveryQueryNotifier, DiscoveryQuery>(DiscoveryQueryNotifier.new);

class DiscoveryNotifier extends PagedNotifier<ListingCard, DiscoveryMeta> {
  DiscoveryQuery _query = const DiscoveryQuery();

  @override
  bool get keepsMetaOnRebuild => true;

  @override
  bool prepare() {
    _query = ref.watch(discoveryQueryProvider);
    return ref.watch(accountScopeProvider) != null;
  }

  @override
  Future<PageOf<ListingCard, DiscoveryMeta>> fetchPage(String? cursor) => ref
      .read(buyRepositoryProvider)
      .discover(bandId: _query.bandId, sort: _query.sort, search: _query.search, cursor: cursor);
}

final discoveryProvider = NotifierProvider<DiscoveryNotifier, PagedState<ListingCard, DiscoveryMeta>>(
  DiscoveryNotifier.new,
);

class ListingDetailNotifier extends LoadNotifier<ListingDetail> {
  ListingDetailNotifier(this.listingId);

  final String listingId;

  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<ListingDetail> fetch() => ref.read(buyRepositoryProvider).listing(listingId);
}

final listingDetailProvider = NotifierProvider.autoDispose
    .family<ListingDetailNotifier, Loadable<ListingDetail>, String>(ListingDetailNotifier.new);

class ReviewsNotifier extends PagedNotifier<Review, ReviewSummary> {
  ReviewsNotifier(this.productId);

  final String productId;

  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<Review, ReviewSummary>> fetchPage(String? cursor) =>
      ref.read(buyRepositoryProvider).reviews(productId, cursor: cursor);
}

/// The product's reviews: the first page on the detail, all pages on the full list.
final reviewsProvider = NotifierProvider.autoDispose.family<ReviewsNotifier, PagedState<Review, ReviewSummary>, String>(
  ReviewsNotifier.new,
);
