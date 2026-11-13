/// The backend session on this device (D-005, D-042; state spec §2).
///
/// * Tokens live only in the Keystore-backed [TokenStore]; nothing else holds them.
/// * One refresh at a time: concurrent callers share it, because presenting the same
///   refresh token twice is reuse and ends the session (D-042).
/// * A refresh is never retried automatically. If it fails on the network, times out,
///   is rate limited (B6) or the server is unavailable, the tokens are kept and the
///   failure is returned; the caller shows it and the user retries.
/// * `UNAUTHENTICATED`, `SESSION_REVOKED` or `INTEGRITY_CHECK_FAILED` on refresh, or
///   `SESSION_REVOKED` on any request, end the session: [SessionCleanup] clears the
///   tokens and protected caches first, then listeners are told why.
/// * Signing out asks the server to revoke the session, then always clears locally.
library;

import 'dart:async';

import '../../../core/logging/app_logger.dart';
import '../../../core/network/api_client.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/security/token_store.dart';
import 'auth_repository.dart';

enum SessionEndReason {
  /// The session expired, was revoked or replaced: "Please sign in again".
  ended,

  /// The integrity verdict failed on refresh (the server revoked the session, B5).
  integrityFailed,

  /// The user signed out.
  signedOut,
}

class SessionManager implements SessionGuard {
  SessionManager({
    required TokenStore tokens,
    required SessionCleanup cleanup,
    required AuthRepository Function() repository,
    required AppLogger logger,
  }) : _tokens = tokens,
       _cleanup = cleanup,
       _repository = repository,
       _logger = logger;

  final TokenStore _tokens;
  final SessionCleanup _cleanup;
  final AuthRepository Function() _repository;
  final AppLogger _logger;
  final StreamController<SessionEndReason> _ended = StreamController<SessionEndReason>.broadcast();
  Future<void>? _refreshing;

  /// Why the session ended; the app returns to sign-in.
  Stream<SessionEndReason> get ended => _ended.stream;

  Future<bool> hasStoredSession() async => (await _tokens.refreshToken()) != null;

  /// Stores the tokens of a successful sign-in or registration.
  Future<void> establish(SessionTokens tokens) => _tokens.save(tokens);

  /// Rotates the refresh token. Shared by concurrent callers.
  Future<void> refresh() => _refreshing ??= _refresh().whenComplete(() => _refreshing = null);

  Future<void> _refresh() async {
    final refreshToken = await _tokens.refreshToken();
    if (refreshToken == null) {
      await _end(SessionEndReason.ended);
      throw const ApiFailure(kind: ApiFailureKind.unauthenticated);
    }
    try {
      await _tokens.save(await _repository().refresh(refreshToken));
    } on ApiFailure catch (failure) {
      switch (failure.kind) {
        case ApiFailureKind.unauthenticated || ApiFailureKind.sessionRevoked:
          await _end(SessionEndReason.ended);
        case ApiFailureKind.integrityFailed:
          await _end(SessionEndReason.integrityFailed);
        default:
          _logger.info('Session refresh failed (${failure.kind.name}); tokens kept');
      }
      rethrow;
    }
  }

  @override
  Future<void> refreshAfterUnauthenticated({String? rejectedAccessToken}) async {
    // Another request already refreshed: just send again with the newer token.
    if (rejectedAccessToken != null && await _tokens.accessToken() != rejectedAccessToken) return;
    await refresh();
  }

  @override
  Future<void> sessionRevoked() => _end(SessionEndReason.ended);

  /// Revokes the session on the server when possible, then always clears it here.
  Future<void> signOut() async {
    try {
      if (await hasStoredSession()) await _repository().logout();
    } on ApiFailure catch (failure) {
      _logger.info('Server sign-out did not complete (${failure.kind.name}); cleared locally');
    } finally {
      await _end(SessionEndReason.signedOut);
    }
  }

  Future<void> _end(SessionEndReason reason) async {
    final hadSession = await hasStoredSession();
    await _cleanup.run();
    if (hadSession || reason == SessionEndReason.signedOut || reason == SessionEndReason.integrityFailed) {
      _ended.add(reason);
    }
  }

  Future<void> dispose() => _ended.close();
}
