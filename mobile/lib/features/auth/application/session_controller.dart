/// The app-level session state that routing follows (UI_SPEC §2; state spec §2, §3).
///
/// The app is signed in only after the backend has issued tokens for this session and
/// answered with the account. Nothing local grants it: a stored token alone is not a
/// session until a refresh succeeds, and a network failure, timeout or rate limit
/// during that check leaves the app signed out (with the tokens kept for a retry).
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_failure.dart';
import '../data/auth_models.dart';
import '../data/session_manager.dart';
import 'auth_providers.dart';

/// Why the user is back at sign-in.
enum SignedOutNotice { none, sessionEnded, signedOut }

sealed class SessionState {
  const SessionState();
}

/// Splash: the stored session is being checked.
class SessionChecking extends SessionState {
  const SessionChecking();
}

class SignedOut extends SessionState {
  const SignedOut({this.notice = SignedOutNotice.none});

  final SignedOutNotice notice;
}

/// The stored session could not be checked (offline, timeout, rate limited, server
/// unavailable). Not signed in; the tokens are kept and the user can retry.
class SessionUnavailable extends SessionState {
  const SessionUnavailable(this.failure);

  final ApiFailure failure;
}

/// The device integrity verdict failed (state spec §2).
class IntegrityBlocked extends SessionState {
  const IntegrityBlocked();
}

class SignedInSession extends SessionState {
  const SignedInSession(this.account, {this.restrictionSeen = false, this.termsDeferred = false});

  final Account account;

  /// The account status interstitial is shown once per session (state spec §3).
  final bool restrictionSeen;

  /// "Not now" on the terms gate: marketplace features stay blocked by the server.
  final bool termsDeferred;

  SignedInSession copyWith({Account? account, bool? restrictionSeen, bool? termsDeferred}) => SignedInSession(
    account ?? this.account,
    restrictionSeen: restrictionSeen ?? this.restrictionSeen,
    termsDeferred: termsDeferred ?? this.termsDeferred,
  );
}

class SessionController extends Notifier<SessionState> {
  StreamSubscription<SessionEndReason>? _ended;

  SessionManager get _manager => ref.read(sessionManagerProvider);

  @override
  SessionState build() {
    _ended = ref.watch(sessionManagerProvider).ended.listen(_onEnded);
    ref.onDispose(() => _ended?.cancel());
    scheduleMicrotask(restore);
    return const SessionChecking();
  }

  /// Splash: a stored refresh token → `POST /v1/auth/refresh` → `GET /v1/me`.
  Future<void> restore() async {
    state = const SessionChecking();
    if (!await _manager.hasStoredSession()) {
      state = const SignedOut();
      return;
    }
    try {
      await _manager.refresh();
      final account = await ref.read(authRepositoryProvider).me();
      state = SignedInSession(account);
    } on ApiFailure catch (failure) {
      state = switch (failure.kind) {
        ApiFailureKind.integrityFailed => const IntegrityBlocked(),
        ApiFailureKind.unauthenticated ||
        ApiFailureKind.sessionRevoked => const SignedOut(notice: SignedOutNotice.sessionEnded),
        _ => SessionUnavailable(failure),
      };
    }
  }

  /// A completed sign-in or registration: the tokens are stored first.
  Future<void> signedIn(SignedIn result) async {
    await _manager.establish(result.tokens);
    state = SignedInSession(result.account);
  }

  /// A newer `GET /v1/me` answer (HOME refresh). A changed status or new required
  /// documents route to the interstitial or the terms gate as usual.
  void accountRefreshed(Account account) {
    final current = state;
    if (current is SignedInSession && current.account.publicId == account.publicId) {
      state = current.copyWith(account: account);
    }
  }

  /// From a "review the terms" link: the terms gate opens again (it was deferred).
  void reviewTerms() {
    final current = state;
    if (current is SignedInSession && current.account.termsRequired.isNotEmpty) {
      state = current.copyWith(termsDeferred: false);
    }
  }

  void acknowledgeRestriction() {
    final current = state;
    if (current is SignedInSession) state = current.copyWith(restrictionSeen: true);
  }

  void deferTerms() {
    final current = state;
    if (current is SignedInSession) state = current.copyWith(termsDeferred: true);
  }

  Future<void> signOut() => _manager.signOut();

  /// `INTEGRITY_CHECK_FAILED` during sign-in.
  void integrityFailed() => state = const IntegrityBlocked();

  /// From the integrity screen: back to sign-in.
  void leaveIntegrityFailure() => state = const SignedOut();

  void _onEnded(SessionEndReason reason) {
    state = switch (reason) {
      SessionEndReason.integrityFailed => const IntegrityBlocked(),
      SessionEndReason.signedOut => const SignedOut(notice: SignedOutNotice.signedOut),
      SessionEndReason.ended => state is SignedOut ? state : const SignedOut(notice: SignedOutNotice.sessionEnded),
    };
  }
}

final sessionControllerProvider = NotifierProvider<SessionController, SessionState>(SessionController.new);
