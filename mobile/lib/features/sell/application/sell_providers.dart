/// SELL state (Riverpod, D-090). Every provider is scoped to the signed-in account, so
/// another account starts empty; detail providers are dropped when their screen closes,
/// so statuses are always re-read from the server.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/providers.dart';
import '../../auth/data/auth_models.dart';
import '../../home/application/home_providers.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../data/sell_models.dart';
import '../data/sell_repository.dart';

final sellRepositoryProvider = Provider<SellRepository>((ref) => SellRepository(ref.watch(apiClientProvider)));

/// Whether, and why not, the account may sell (state spec §2 CAPABILITY OFF, §3). The
/// inputs are the server's (`status`, `capabilities.can_create` / `can_sell`,
/// `terms_required`); the app only chooses the words.
enum SellBlock { none, restricted, termsRequired, unavailable }

/// [create] asks about creating products (`can_create`); otherwise listing and payment
/// destinations (`can_sell`).
SellBlock sellBlockFor(Account? account, {bool create = false}) {
  if (account == null) return SellBlock.unavailable;
  if (account.isRestricted || !account.isActive) return SellBlock.restricted;
  if (create ? account.canCreate : account.canSell) return SellBlock.none;
  return account.termsRequired.isNotEmpty ? SellBlock.termsRequired : SellBlock.unavailable;
}

abstract final class SellBlockText {
  static const String restricted = 'Selling is paused while your account is restricted.';
  static const String termsRequired = 'Accept the seller terms to sell.';
  static const String unavailable = "Selling isn't available for this account right now.";

  static String? of(SellBlock block) => switch (block) {
    SellBlock.none => null,
    SellBlock.restricted => restricted,
    SellBlock.termsRequired => termsRequired,
    SellBlock.unavailable => unavailable,
  };
}

class MyProductsNotifier extends PagedNotifier<ProductSummary, Null> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<ProductSummary, Null>> fetchPage(String? cursor) => ref.read(sellRepositoryProvider).myProducts(cursor);
}

final myProductsProvider = NotifierProvider<MyProductsNotifier, PagedState<ProductSummary, Null>>(
  MyProductsNotifier.new,
);

class SellerListingsNotifier extends PagedNotifier<SellerListingSummary, Null> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<SellerListingSummary, Null>> fetchPage(String? cursor) =>
      ref.read(sellRepositoryProvider).myListings(cursor);
}

final sellerListingsProvider = NotifierProvider<SellerListingsNotifier, PagedState<SellerListingSummary, Null>>(
  SellerListingsNotifier.new,
);

class SellerListingNotifier extends LoadNotifier<SellerListing> {
  SellerListingNotifier(this.listingId);

  final String listingId;

  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<SellerListing> fetch() => ref.read(sellRepositoryProvider).listing(listingId);
}

final sellerListingProvider = NotifierProvider.autoDispose
    .family<SellerListingNotifier, Loadable<SellerListing>, String>(SellerListingNotifier.new);

class SellerProductNotifier extends LoadNotifier<SellerProduct> {
  SellerProductNotifier(this.productId);

  final String productId;

  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<SellerProduct> fetch() => ref.read(sellRepositoryProvider).product(productId);
}

final sellerProductProvider = NotifierProvider.autoDispose
    .family<SellerProductNotifier, Loadable<SellerProduct>, String>(SellerProductNotifier.new);

class DestinationsNotifier extends LoadNotifier<DestinationList> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<DestinationList> fetch() => ref.read(sellRepositoryProvider).destinations();
}

final destinationsProvider = NotifierProvider<DestinationsNotifier, Loadable<DestinationList>>(
  DestinationsNotifier.new,
);

/// After a listing changed on the server: the SELL list and HOME › Listed re-read it.
void listingsChanged(Ref ref) {
  ref.invalidate(sellerListingsProvider);
  ref.invalidate(myListingsProvider);
}

/// The same from a widget.
void listingsChangedFrom(WidgetRef ref) {
  ref.invalidate(sellerListingsProvider);
  ref.invalidate(myListingsProvider);
  // D-156: a cancelled ORIGINAL listing deletes its product too.
  ref.invalidate(myProductsProvider);
}
