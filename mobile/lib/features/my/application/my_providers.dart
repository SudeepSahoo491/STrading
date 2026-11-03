/// MY state (Riverpod, D-090). Every provider is scoped to the signed-in account
/// (`accountScopeProvider`), so a new account starts empty.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/providers.dart';
import '../../home/data/home_models.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../data/my_models.dart';
import '../data/my_repository.dart';

final myRepositoryProvider = Provider<MyRepository>((ref) => MyRepository(ref.watch(apiClientProvider)));

class RewardsOverviewNotifier extends LoadNotifier<RewardsOverview> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<RewardsOverview> fetch() => ref.read(myRepositoryProvider).rewards();
}

final rewardsOverviewProvider = NotifierProvider<RewardsOverviewNotifier, Loadable<RewardsOverview>>(
  RewardsOverviewNotifier.new,
);

class RewardHistoryNotifier extends PagedNotifier<RewardEntry, RewardHistoryMeta> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<RewardEntry, RewardHistoryMeta>> fetchPage(String? cursor) =>
      ref.read(myRepositoryProvider).rewardHistory(cursor);
}

/// The reward history; its first page also carries the promotional bonus (MY's bonus line).
final rewardHistoryProvider = NotifierProvider<RewardHistoryNotifier, PagedState<RewardEntry, RewardHistoryMeta>>(
  RewardHistoryNotifier.new,
);

class BehaviourNotifier extends LoadNotifier<BehaviourSummary> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<BehaviourSummary> fetch() => ref.read(myRepositoryProvider).behaviour();
}

final behaviourProvider = NotifierProvider<BehaviourNotifier, Loadable<BehaviourSummary>>(BehaviourNotifier.new);

class BehaviourHistoryNotifier extends PagedNotifier<BehaviourEvent, Null> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<BehaviourEvent, Null>> fetchPage(String? cursor) =>
      ref.read(myRepositoryProvider).behaviourHistory(cursor);
}

final behaviourHistoryProvider = NotifierProvider<BehaviourHistoryNotifier, PagedState<BehaviourEvent, Null>>(
  BehaviourHistoryNotifier.new,
);

typedef RecordQuery = (RecordSide, RecordCategory);

class BalanceRecordNotifier extends PagedNotifier<BalanceRecordEvent, BalanceRecordMeta> {
  BalanceRecordNotifier(this.query);

  final RecordQuery query;

  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<BalanceRecordEvent, BalanceRecordMeta>> fetchPage(String? cursor) =>
      ref.read(myRepositoryProvider).balanceRecord(query.$1, query.$2, cursor);
}

/// One list per tab and chip; switching back shows the list already loaded.
final balanceRecordProvider = NotifierProvider.autoDispose
    .family<BalanceRecordNotifier, PagedState<BalanceRecordEvent, BalanceRecordMeta>, RecordQuery>(
      BalanceRecordNotifier.new,
    );

class OrderHistoryNotifier extends PagedNotifier<OrderSummary, Null> {
  OrderHistoryNotifier(this.role);

  final OrderRole role;

  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<OrderSummary, Null>> fetchPage(String? cursor) => ref.read(myRepositoryProvider).orders(role, cursor);
}

/// Purchases (buyer) and Sales (seller).
final orderHistoryProvider = NotifierProvider.autoDispose
    .family<OrderHistoryNotifier, PagedState<OrderSummary, Null>, OrderRole>(OrderHistoryNotifier.new);

class SessionsNotifier extends LoadNotifier<List<AccountSession>> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<List<AccountSession>> fetch() => ref.read(myRepositoryProvider).sessions();
}

final sessionsProvider = NotifierProvider.autoDispose<SessionsNotifier, Loadable<List<AccountSession>>>(
  SessionsNotifier.new,
);
