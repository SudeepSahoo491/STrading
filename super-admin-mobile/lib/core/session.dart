/// The Android Super Admin session (owner D-083 item 3, D-105): an access token in memory, a
/// refresh token sealed by the Keystore, and refresh only with the device key.
///
/// The server decides everything: when the session ends, whether a refresh is allowed and which
/// actions need step-up. This class keeps no timer of its own. It never extends a session and an
/// app-lock unlock never reaches it, so unlocking cannot revive an ended session.
library;

import 'dart:convert';
import 'dart:math';

import 'api_client.dart';
import 'platform_security.dart';
import 'proofs.dart';

const String _sealedSession = 'session.current';
const String androidHeader = 'X-Staff-Session';

class SessionTokens {
  const SessionTokens({
    required this.sessionId,
    required this.generation,
    required this.refreshToken,
    required this.deviceId,
    required this.absoluteExpiresAt,
    this.accessToken,
  });

  factory SessionTokens.fromServer(Map<String, dynamic> data) => SessionTokens(
    sessionId: data['session_id'] as String,
    generation: data['generation'] as int,
    refreshToken: data['refresh_token'] as String,
    deviceId: data['device_id'] as String,
    absoluteExpiresAt: DateTime.parse(data['absolute_expires_at'] as String),
    accessToken: data['access_token'] as String?,
  );

  factory SessionTokens.fromSealed(String sealed) {
    final data = jsonDecode(sealed) as Map<String, dynamic>;
    return SessionTokens(
      sessionId: data['s'] as String,
      generation: data['g'] as int,
      refreshToken: data['r'] as String,
      deviceId: data['d'] as String,
      absoluteExpiresAt: DateTime.parse(data['e'] as String),
    );
  }

  final String sessionId;
  final int generation;
  final String refreshToken;
  final String deviceId;
  final DateTime absoluteExpiresAt;
  final String? accessToken;

  /// The access token is never persisted.
  String toSealed() => jsonEncode({
    's': sessionId,
    'g': generation,
    'r': refreshToken,
    'd': deviceId,
    'e': absoluteExpiresAt.toIso8601String(),
  });
}

typedef StepUpHandler = Future<bool> Function();

class SessionEnded implements Exception {
  const SessionEnded();
}

class SessionManager {
  SessionManager(this._transport, this._security, {Random? random})
    : _random = random ?? Random.secure();

  final ApiTransport _transport;
  final PlatformSecurity _security;
  final Random _random;

  SessionTokens? _tokens;
  Future<void>? _refreshing;
  Future<bool>? _verifying;

  /// Called once when the server ended the session; the app shows sign-in.
  void Function()? onEnded;

  /// Asks for password and authenticator code. The server decides when this is needed.
  StepUpHandler? onStepUp;

  bool get signedIn => _tokens != null;
  SessionTokens? get tokens => _tokens;

  Future<void> adopt(SessionTokens tokens) async {
    await _security.put(_sealedSession, tokens.toSealed());
    _tokens = tokens;
  }

  /// A cold start: read the sealed session and ask the server for fresh tokens.
  Future<bool> resume() async {
    final sealed = await _security.get(_sealedSession);
    if (sealed == null) return false;
    try {
      _tokens = SessionTokens.fromSealed(sealed);
      await refresh();
      return _tokens != null;
    } on SessionEnded {
      return false;
    } on FormatException {
      await clear();
      return false;
    }
  }

  String _nonce() {
    final bytes = List<int>.generate(24, (_) => _random.nextInt(256));
    return base64Url.encode(bytes).replaceAll('=', '');
  }

  Future<Map<String, dynamic>> _signedRefresh(SessionTokens current) async {
    final nonce = _nonce();
    final proof = await _security.sign(
      refreshMessage(
        sessionId: current.sessionId,
        generation: current.generation,
        refreshToken: current.refreshToken,
        nonce: nonce,
      ),
    );
    return _transport.send(
      'POST',
      '/v1/admin/auth/android/refresh',
      body: {
        'session_id': current.sessionId,
        'refresh_token': current.refreshToken,
        'nonce': nonce,
        'proof': proof,
      },
    );
  }

  /// Only one refresh at a time: simultaneous callers share it.
  Future<void> refresh() => _refreshing ??= _rotate().whenComplete(() => _refreshing = null);

  Future<void> _rotate() async {
    final current = _tokens;
    if (current == null) throw const SessionEnded();
    Map<String, dynamic> data;
    try {
      data = await _signedRefresh(current);
    } on ApiFailure catch (failure) {
      if (!failure.offline) {
        await _ended();
        throw const SessionEnded();
      }
      // The response may be lost after the server rotated. One new signature is allowed.
      try {
        data = await _signedRefresh(current);
      } on ApiFailure catch (second) {
        if (second.offline) rethrow;
        await _ended();
        throw const SessionEnded();
      }
    }
    await adopt(SessionTokens.fromServer(data));
  }

  Future<void> _ended() async {
    await clear();
    onEnded?.call();
  }

  /// Local cleanup only. The device key stays: the next sign-in proves it again.
  Future<void> clear() async {
    _tokens = null;
    await _security.delete(_sealedSession);
  }

  /// Revokes on the server first; local state goes even when the server cannot be reached.
  Future<void> logout() async {
    try {
      await call('POST', '/v1/admin/auth/logout', body: const <String, dynamic>{});
    } on ApiFailure {
      // Offline: the server session ends at its 12-hour limit or from the admin web.
    } on SessionEnded {
      // Already ended on the server.
    } finally {
      await clear();
    }
  }

  /// An authorized request. An expired access token is refreshed once; a write that needs step-up
  /// asks once and retries with the same headers, so an idempotency key is reused.
  Future<Map<String, dynamic>> call(
    String method,
    String path, {
    Object? body,
    Map<String, String> headers = const {},
  }) async {
    Future<Map<String, dynamic>> attempt() {
      final access = _tokens?.accessToken;
      if (access == null) throw const SessionEnded();
      return _transport.send(
        method,
        path,
        body: body,
        headers: {...headers, androidHeader: access},
      );
    }

    if (_tokens != null && _tokens?.accessToken == null) await refresh();
    try {
      try {
        return await attempt();
      } on ApiFailure catch (failure) {
        if (failure.code == 'UNAUTHENTICATED') {
          await refresh();
          return await attempt();
        }
        rethrow;
      }
    } on ApiFailure catch (failure) {
      if (failure.code == 'SESSION_REVOKED') {
        await _ended();
        throw const SessionEnded();
      }
      if (failure.code == 'STAFF_STEP_UP_REQUIRED' && method != 'GET') {
        if (await verify()) return attempt();
      }
      rethrow;
    }
  }

  /// Fresh password and authenticator code. A read never asks by itself: its page explains why
  /// and offers a Verify button. Simultaneous callers share one dialog.
  Future<bool> verify() {
    final stepUp = onStepUp;
    if (stepUp == null) return Future.value(false);
    return _verifying ??= stepUp().whenComplete(() => _verifying = null);
  }
}
