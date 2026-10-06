/// Session tokens (D-005, D-042). The backend issues a short-lived access token and
/// a rotating refresh token; both are stored only in the Keystore-backed store. The
/// sign-in and refresh flows that fill it are in `features/auth` (session manager).
library;

import 'secure_store.dart';

/// What the API client needs to authenticate a request.
abstract interface class AccessTokenSource {
  Future<String?> accessToken();
}

class SessionTokens {
  const SessionTokens({required this.accessToken, required this.refreshToken});

  final String accessToken;
  final String refreshToken;

  @override
  String toString() => 'SessionTokens([redacted])';
}

class TokenStore implements AccessTokenSource {
  TokenStore(this._store);

  static const String _accessKey = 'session.access_token';
  static const String _refreshKey = 'session.refresh_token';

  final SecureKeyValueStore _store;

  @override
  Future<String?> accessToken() => _store.read(_accessKey);

  Future<String?> refreshToken() => _store.read(_refreshKey);

  Future<void> save(SessionTokens tokens) async {
    await _store.write(_accessKey, tokens.accessToken);
    await _store.write(_refreshKey, tokens.refreshToken);
  }

  Future<void> clear() async {
    await _store.delete(_accessKey);
    await _store.delete(_refreshKey);
  }
}

/// Everything removed when a session ends (logout, revoked, replaced or expired):
/// tokens, the protected content cache and any other registered store.
class SessionCleanup {
  SessionCleanup({required TokenStore tokens, List<ProtectedContentCache> caches = const []})
    : _tokens = tokens,
      _caches = caches;

  final TokenStore _tokens;
  final List<ProtectedContentCache> _caches;

  /// Every step runs even if an earlier one fails; the first failure is rethrown.
  Future<void> run() async {
    Object? failure;
    StackTrace? trace;
    Future<void> step(Future<void> Function() action) async {
      try {
        await action();
      } on Object catch (error, stack) {
        failure ??= error;
        trace ??= stack;
      }
    }

    await step(_tokens.clear);
    for (final cache in _caches) {
      await step(cache.purgeAll);
    }
    if (failure != null) Error.throwWithStackTrace(failure!, trace!);
  }
}
