/// TEAM state (Riverpod, D-090). Every provider is scoped to the signed-in account
/// (`accountScopeProvider`), so another account never sees this one's referrals.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/providers.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../data/team_models.dart';
import '../data/team_repository.dart';

final teamRepositoryProvider = Provider<TeamRepository>((ref) => TeamRepository(ref.watch(apiClientProvider)));

class TeamNotifier extends LoadNotifier<Team> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<Team> fetch() => ref.read(teamRepositoryProvider).team();
}

final teamProvider = NotifierProvider<TeamNotifier, Loadable<Team>>(TeamNotifier.new);

class LevelANotifier extends PagedNotifier<LevelAReferral, Null> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<LevelAReferral, Null>> fetchPage(String? cursor) => ref.read(teamRepositoryProvider).levelA(cursor);
}

final levelAProvider = NotifierProvider<LevelANotifier, PagedState<LevelAReferral, Null>>(LevelANotifier.new);

class LevelBNotifier extends PagedNotifier<LevelBReferral, LevelBMeta> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<LevelBReferral, LevelBMeta>> fetchPage(String? cursor) =>
      ref.read(teamRepositoryProvider).levelB(cursor);
}

final levelBProvider = NotifierProvider<LevelBNotifier, PagedState<LevelBReferral, LevelBMeta>>(LevelBNotifier.new);

class CommissionsNotifier extends PagedNotifier<Commission, CommissionMeta> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<PageOf<Commission, CommissionMeta>> fetchPage(String? cursor) =>
      ref.read(teamRepositoryProvider).commissions(cursor);
}

final commissionsProvider = NotifierProvider<CommissionsNotifier, PagedState<Commission, CommissionMeta>>(
  CommissionsNotifier.new,
);

class MilestonesNotifier extends LoadNotifier<Milestones> {
  @override
  bool prepare() => ref.watch(accountScopeProvider) != null;

  @override
  Future<Milestones> fetch() => ref.read(teamRepositoryProvider).milestones();
}

final milestonesProvider = NotifierProvider<MilestonesNotifier, Loadable<Milestones>>(MilestonesNotifier.new);
