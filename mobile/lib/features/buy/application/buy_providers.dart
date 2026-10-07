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
/// the selected band clears it) and one sort order (D-049 item 3).
class DiscoveryQuery {
  const DiscoveryQuery({this.bandId, this.sort = DiscoverySort.newest});

  final String? bandId;
  final DiscoverySort sort;
}

class DiscoveryQueryNotifier extends Notifier<DiscoveryQuery> {
  @override
  DiscoveryQuery build() {
    ref.watch(accountScopeProvider);
    return const DiscoveryQuery();
  }

  void toggleBand(String bandId) =>
      state = DiscoveryQuery(bandId: state.bandId == bandId ? null : bandId, sort: state.sort);

  void sortBy(DiscoverySort sort) {
    if (sort != state.sort) state = DiscoveryQuery(bandId: state.bandId, sort: sort);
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
  Future<PageOf<ListingCard, DiscoveryMeta>> fetchPage(String? cursor) =>
      ref.read(buyRepositoryProvider).discover(bandId: _query.bandId, sort: _query.sort, cursor: cursor);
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
