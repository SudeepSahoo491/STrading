/// HOME state (Riverpod, D-090). Every provider is scoped to the signed-in account
/// (`accountScopeProvider`), so a new account starts empty.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_failure.dart';
import '../../../core/providers.dart';
import '../../auth/application/auth_providers.dart';
import '../../auth/application/session_controller.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../data/home_models.dart';
import '../data/home_repository.dart';

final homeRepositoryProvider = Provider<HomeRepository>((ref) => HomeRepository(ref.watch(apiClientProvider)));

class RewardSummaryNotifier extends LoadNotifier<RewardSummary> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<RewardSummary> fetch() => ref.read(homeRepositoryProvider).rewardSummary();
}

final rewardSummaryProvider = NotifierProvider<RewardSummaryNotifier, Loadable<RewardSummary>>(
  RewardSummaryNotifier.new,
);

class HomeOrdersNotifier extends PagedNotifier<OrderSummary, Null> {
  HomeOrdersNotifier(this.role);

  final OrderRole role;

  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<OrderSummary, Null>> fetchPage(String? cursor) => ref.read(homeRepositoryProvider).orders(role, cursor);
}

/// Bought (`role=BUYER`) and Sold (`role=SELLER`).
final homeOrdersProvider = NotifierProvider.family<HomeOrdersNotifier, PagedState<OrderSummary, Null>, OrderRole>(
  HomeOrdersNotifier.new,
);

class MyListingsNotifier extends PagedNotifier<ListingSummary, Null> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<ListingSummary, Null>> fetchPage(String? cursor) => ref.read(homeRepositoryProvider).myListings(cursor);
}

final myListingsProvider = NotifierProvider<MyListingsNotifier, PagedState<ListingSummary, Null>>(
  MyListingsNotifier.new,
);

/// Re-reads `GET /v1/me` for the identity block. A failure keeps the session's account
/// (an ended session is handled by the API client and the session manager).
Future<void> refreshAccount(WidgetRef ref) async {
  try {
    final account = await ref.read(authRepositoryProvider).me();
    ref.read(sessionControllerProvider.notifier).accountRefreshed(account);
  } on ApiFailure {
    // The screen's own requests show the failure.
  }
}
