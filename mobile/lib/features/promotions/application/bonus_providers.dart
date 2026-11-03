/// The welcome bonus state (owner D-124), scoped to the signed-in account and refreshed on
/// resume and on reconnect, so the claim screen appears as soon as the server reports a
/// claimable bonus and disappears once the server confirms the claim.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/providers.dart';
import '../../messages/application/message_providers.dart';
import '../../my/application/my_providers.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../../shared/resume_refresh.dart';
import '../data/bonus_models.dart';
import '../data/bonus_repository.dart';

final bonusRepositoryProvider = Provider<BonusRepository>((ref) => BonusRepository(ref.watch(apiClientProvider)));

class WelcomeBonusNotifier extends LoadNotifier<BonusStatus> {
  @override
  bool prepare() {
    final signedIn = ref.watch(accountScopeProvider) != null;
    if (signedIn) refreshOnResumeAndReconnect(ref, refresh);
    return signedIn;
  }

  @override
  Future<BonusStatus> fetch() => ref.read(bonusRepositoryProvider).status();

  /// The server confirmed the claim: the screen closes at once, without another read. The
  /// reward history is re-read, and the Message Box badge a moment later, once the server
  /// has written "You have claimed …".
  void claimed() {
    state = const Loadable(phase: LoadPhase.ready, value: BonusStatus.none);
    unawaited(ref.read(rewardHistoryProvider.notifier).refresh());
    unawaited(
      Future<void>.delayed(messageDelay, () {
        if (ref.mounted) unawaited(ref.read(unreadCountProvider.notifier).refresh());
      }),
    );
  }

  static const Duration messageDelay = Duration(seconds: 4);
}

final welcomeBonusProvider = NotifierProvider<WelcomeBonusNotifier, Loadable<BonusStatus>>(WelcomeBonusNotifier.new);
