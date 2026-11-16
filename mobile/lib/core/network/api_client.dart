/// The consumer API client (API_CONTRACT §1; D-090).
///
/// * Every response is the envelope `{success, data|error, request_id}`; failures
///   become typed [ApiFailure]s and the server's safe message is kept.
/// * `Authorization: Bearer` comes from the token store; `X-Integrity-Token` from the
///   integrity provider when an endpoint needs it (bound to the request hash, D-139).
/// * Every authenticated or integrity-gated request also carries the device key's proof
///   of possession (`X-Device-Key`, `X-Device-Proof`; D-139). When the server answers
///   `INTEGRITY_CHECK_FAILED` with `reason: DEVICE_KEY_REQUIRED`, the key is enrolled
///   (or re-enrolled) once and the request is sent again.
/// * Mutations that move money, entitlements or evidence carry an
///   [IdempotentAction]; its key is re-sent on every retry of that action.
/// * Only reads are retried automatically (network failure or timeout); a mutation is
///   retried only when the user retries it, with the same key.
/// * The client never logs headers or bodies, and refuses admin paths.
/// * An authenticated request answered `401 UNAUTHENTICATED` (an expired access token)
///   asks the [SessionGuard] for a new token once and is sent again; if the refresh
///   fails, its failure is returned instead. `SESSION_REVOKED` tells the guard that
///   the session has ended.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io' show SocketException;
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;

import '../config/app_config.dart';
import '../logging/app_logger.dart';
import '../security/device_key.dart';
import '../security/integrity.dart';
import '../security/token_store.dart';
import 'api_failure.dart';
import 'api_paths.dart';
import 'connectivity.dart';
import 'idempotency.dart';

/// A successful envelope.
class ApiResponse {
  const ApiResponse({required this.data, required this.statusCode, this.requestId, this.replayed = false});

  /// The envelope's `data`: a JSON object, list or null.
  final Object? data;
  final int statusCode;
  final String? requestId;

  /// `Idempotent-Replayed: true`: the server returned the stored response.
  final bool replayed;

  Map<String, Object?> get object {
    final value = data;
    if (value is Map<String, Object?>) return value;
    throw const ApiFailure(kind: ApiFailureKind.protocol, message: 'Expected an object.');
  }
}

/// Delays between automatic retries of a read.
class RetryPolicy {
  const RetryPolicy({this.delays = const [Duration(milliseconds: 400), Duration(milliseconds: 1200)]});

  static const RetryPolicy none = RetryPolicy(delays: []);

  final List<Duration> delays;
}

typedef Sleep = Future<void> Function(Duration duration);

/// The session side of authenticated requests, implemented by the session manager.
abstract interface class SessionGuard {
  /// Renews the access token after the server answered `401 UNAUTHENTICATED` to a
  /// request sent with [rejectedAccessToken]. Completes when a newer token is stored
  /// (at once if another caller already replaced it); otherwise throws the refresh's
  /// [ApiFailure] (a session that ended is cleaned up first). One refresh is shared
  /// between concurrent callers.
  Future<void> refreshAfterUnauthenticated({String? rejectedAccessToken});

  /// The server answered `SESSION_REVOKED`: local session state is cleared.
  Future<void> sessionRevoked();
}

class ApiClient {
  ApiClient({
    required http.Client httpClient,
    required AppConfig config,
    required AccessTokenSource tokens,
    required IntegrityProvider integrity,
    required ReachabilityReporter reachability,
    required AppLogger logger,
    this.timeout = const Duration(seconds: 20),
    this.readRetry = const RetryPolicy(),
    Sleep? sleep,
    SessionGuard? Function()? sessionGuard,
    DeviceProof? deviceProof,
    Future<void> Function()? enrol,
  }) : _http = httpClient,
       _config = config,
       _tokens = tokens,
       _integrity = integrity,
       _reachability = reachability,
       _logger = logger,
       _sleep = sleep ?? Future<void>.delayed,
       _sessionGuard = sessionGuard,
       _deviceProof = deviceProof,
       _enrol = enrol;

  final http.Client _http;
  final AppConfig _config;
  final AccessTokenSource _tokens;
  final IntegrityProvider _integrity;
  final ReachabilityReporter _reachability;
  final AppLogger _logger;
  final Duration timeout;
  final RetryPolicy readRetry;
  final Sleep _sleep;
  final SessionGuard? Function()? _sessionGuard;
  final DeviceProof? _deviceProof;
  final Future<void> Function()? _enrol;
  bool _enrolling = false;

  /// The request hash a Play Integrity token is bound to (D-139): base64url, no padding, of
  /// SHA-256 over `"METHOD\npath\nsha256hex(body)"`, exactly as the backend recomputes it.
  static String requestHash(String method, String path, List<int> body) {
    final bodyDigest = sha256.convert(body).toString();
    final digest = sha256.convert(utf8.encode('${method.toUpperCase()}\n$path\n$bodyDigest'));
    return base64Url.encode(digest.bytes).replaceAll('=', '');
  }

  /// A read. Retried automatically on network failure or timeout.
  Future<ApiResponse> get(
    String path, {
    Map<String, String>? query,
    bool authenticated = true,
    bool integrity = false,
  }) async {
    var attempt = 0;
    while (true) {
      try {
        return await _withRefresh(
          authenticated,
          () => _send('GET', path, query: query, authenticated: authenticated, integrity: integrity),
        );
      } on ApiFailure catch (failure) {
        final canRetry =
            (failure.kind == ApiFailureKind.network || failure.kind == ApiFailureKind.timeout) &&
            attempt < readRetry.delays.length;
        if (!canRetry) rethrow;
        await _sleep(readRetry.delays[attempt]);
        attempt++;
      }
    }
  }

  /// Raw bytes from an authenticated consumer path: part of a delivered product file (D-099) or
  /// a licence certificate. The same token, refresh, timeout, offline detection and redacted
  /// logging as [get]; failures arrive as envelopes. [range] asks for `bytes=start-end`
  /// (inclusive). The bytes are never logged or cached here.
  Future<Uint8List> getBytes(String path, {(int, int)? range}) async {
    var attempt = 0;
    while (true) {
      try {
        final response = await _withRefresh(
          true,
          () => _send('GET', path, authenticated: true, integrity: false, bytesRange: range, rawBytes: true),
        );
        return response.data! as Uint8List;
      } on ApiFailure catch (failure) {
        final canRetry =
            (failure.kind == ApiFailureKind.network || failure.kind == ApiFailureKind.timeout) &&
            attempt < readRetry.delays.length;
        if (!canRetry) rethrow;
        await _sleep(readRetry.delays[attempt]);
        attempt++;
      }
    }
  }

  /// A mutation. Money, entitlement and evidence mutations must pass [action]; the
  /// same action (and key) is passed again when the user retries.
  Future<ApiResponse> send(
    String method,
    String path, {
    Object? body,
    bool authenticated = true,
    bool integrity = false,
    IdempotentAction? action,
  }) async {
    final verb = method.toUpperCase();
    if (verb == 'GET') {
      throw ArgumentError.value(method, 'method', 'use get() for reads');
    }
    action?.markAttempt();
    try {
      final response = await _withRefresh(
        authenticated,
        () => _send(
          verb,
          path,
          body: body,
          authenticated: authenticated,
          integrity: integrity,
          idempotencyKey: action?.key,
        ),
      );
      action?.finish();
      return response;
    } on ApiFailure catch (failure) {
      // A retryable failure keeps the action open so a retry reuses the same key.
      if (!failure.retryable) action?.finish();
      rethrow;
    }
  }

  /// Sends once more after a refresh when the server rejected an expired access token.
  /// A request that was never sent (no stored token) is not refreshed.
  Future<ApiResponse> _withRefresh(bool authenticated, Future<ApiResponse> Function() attempt) async {
    final sentWith = authenticated ? await _tokens.accessToken() : null;
    try {
      return await attempt();
    } on ApiFailure catch (failure) {
      if (_needsEnrolment(failure)) {
        // D-139: no usable device key (first start, expired, revoked): enrol once, resend once.
        _enrolling = true;
        try {
          await _enrol!();
        } finally {
          _enrolling = false;
        }
        return attempt();
      }
      final guard = _sessionGuard?.call();
      if (!authenticated || guard == null || failure.statusCode != 401) rethrow;
      if (failure.kind == ApiFailureKind.sessionRevoked) {
        await guard.sessionRevoked();
        rethrow;
      }
      if (failure.kind != ApiFailureKind.unauthenticated) rethrow;
      await guard.refreshAfterUnauthenticated(rejectedAccessToken: sentWith);
      try {
        return await attempt();
      } on ApiFailure catch (again) {
        if (again.statusCode == 401) await guard.sessionRevoked();
        rethrow;
      }
    }
  }

  bool _needsEnrolment(ApiFailure failure) =>
      _enrol != null &&
      !_enrolling &&
      failure.kind == ApiFailureKind.integrityFailed &&
      failure.extra['reason'] == 'DEVICE_KEY_REQUIRED';

  Future<ApiResponse> _send(
    String method,
    String path, {
    Map<String, String>? query,
    Object? body,
    required bool authenticated,
    required bool integrity,
    String? idempotencyKey,
    (int, int)? bytesRange,
    bool rawBytes = false,
  }) async {
    if (!ApiPaths.isConsumerPath(path)) {
      throw ArgumentError.value(path, 'path', 'is not a consumer API path');
    }
    final uri = _config.apiBaseUri.replace(
      path: '${_config.apiBaseUri.path.replaceAll(RegExp(r'/+$'), '')}$path',
      queryParameters: (query == null || query.isEmpty) ? null : query,
    );
    final headers = <String, String>{'Accept': rawBytes ? '*/*' : 'application/json'};
    if (bytesRange != null) headers['Range'] = 'bytes=${bytesRange.$1}-${bytesRange.$2}';
    if (body != null) headers['Content-Type'] = 'application/json';
    if (authenticated) {
      final token = await _tokens.accessToken();
      if (token == null || token.isEmpty) {
        throw const ApiFailure(kind: ApiFailureKind.unauthenticated);
      }
      headers['Authorization'] = 'Bearer $token';
    }
    final encodedBody = body == null ? '' : jsonEncode(body);
    final bodyBytes = utf8.encode(encodedBody);
    if (integrity) {
      final token = await _integrity.tokenFor(requestBinding: requestHash(method, path, bodyBytes));
      if (token != null) headers['X-Integrity-Token'] = token;
    }
    final proof = _deviceProof;
    if (proof != null && (authenticated || integrity)) {
      headers.addAll(await proof.headers(method: method, path: path, body: bodyBytes));
    }
    if (idempotencyKey != null) headers['Idempotency-Key'] = idempotencyKey;

    final request = http.Request(method, uri)..headers.addAll(headers);
    if (body != null) request.bodyBytes = bodyBytes;

    final http.Response response;
    try {
      final streamed = await _http.send(request).timeout(timeout);
      response = await http.Response.fromStream(streamed).timeout(timeout);
    } on TimeoutException {
      _reachability.reportUnreachable();
      _logger.warning('$method $path timed out');
      throw const ApiFailure(kind: ApiFailureKind.timeout);
    } on SocketException {
      _reachability.reportUnreachable();
      _logger.warning('$method $path network failure');
      throw const ApiFailure(kind: ApiFailureKind.network);
    } on http.ClientException {
      _reachability.reportUnreachable();
      _logger.warning('$method $path network failure');
      throw const ApiFailure(kind: ApiFailureKind.network);
    }

    _reachability.reportReachable();
    final requestId = response.headers['x-request-id'];
    _logger.debug('$method $path -> ${response.statusCode} ${requestId ?? ''}');
    if (rawBytes && (response.statusCode == 200 || response.statusCode == 206)) {
      return ApiResponse(data: response.bodyBytes, statusCode: response.statusCode, requestId: requestId);
    }
    return parseEnvelope(response, requestId: requestId);
  }

  /// Parses one HTTP response into an [ApiResponse] or throws an [ApiFailure].
  static ApiResponse parseEnvelope(http.Response response, {String? requestId}) {
    final status = response.statusCode;
    Object? decoded;
    try {
      decoded = response.body.isEmpty ? null : jsonDecode(response.body);
    } on FormatException {
      decoded = null;
    }
    if (decoded is! Map<String, Object?> || decoded['success'] is! bool) {
      throw ApiFailure(
        kind: status == 503 ? ApiFailureKind.serviceUnavailable : ApiFailureKind.protocol,
        statusCode: status,
        requestId: requestId,
      );
    }
    final envelopeId = decoded['request_id'] is String ? decoded['request_id'] as String : requestId;
    if (decoded['success'] == true && status < 400) {
      return ApiResponse(
        data: decoded['data'],
        statusCode: status,
        requestId: envelopeId,
        replayed: response.headers['idempotent-replayed'] == 'true',
      );
    }
    final error = decoded['error'];
    final errorMap = error is Map<String, Object?> ? error : const <String, Object?>{};
    final code = errorMap['code'] is String ? errorMap['code'] as String : null;
    final message = errorMap['message'] is String ? errorMap['message'] as String : null;
    Duration? retryAfter;
    final retrySeconds = errorMap['retry_after_seconds'];
    if (retrySeconds is int) {
      retryAfter = Duration(seconds: retrySeconds);
    } else {
      final header = int.tryParse(response.headers['retry-after'] ?? '');
      if (header != null) retryAfter = Duration(seconds: header);
    }
    final details = <ValidationDetail>[];
    final rawDetails = errorMap['details'];
    if (rawDetails is List<Object?>) {
      for (final item in rawDetails) {
        if (item is Map<String, Object?> && item['loc'] is String && item['type'] is String) {
          details.add(ValidationDetail(loc: item['loc'] as String, type: item['type'] as String));
        }
      }
    }
    final extra = Map<String, Object?>.of(errorMap)
      ..remove('code')
      ..remove('message')
      ..remove('details')
      ..remove('retry_after_seconds');
    final kind =
        kErrorCodeKinds[code] ??
        (status == 429
            ? ApiFailureKind.rateLimited
            : status >= 500
            ? ApiFailureKind.server
            : (code == null ? ApiFailureKind.server : ApiFailureKind.business));
    throw ApiFailure(
      kind: kind,
      code: code,
      message: message,
      statusCode: status,
      requestId: envelopeId,
      retryAfter: retryAfter,
      details: details,
      extra: extra,
    );
  }
}
