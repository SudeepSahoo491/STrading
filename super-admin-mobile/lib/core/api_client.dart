/// The app's only way to reach admin-api. It never sends `Authorization` (the server refuses it)
/// and carries the access token in `X-Staff-Session`. Paths outside `/v1/admin/` are refused, so
/// no consumer route can ever be called from here. Nothing about a request is logged.
library;

import 'dart:convert';

import 'package:http/http.dart' as http;

import 'iap.dart';

class ApiFailure implements Exception {
  const ApiFailure(this.status, this.code, this.message, {this.requestId});

  final int status;
  final String code;
  final String message;
  final String? requestId;

  bool get offline => status == 0;

  @override
  String toString() => 'ApiFailure($status, $code)';
}

class ApiTransport {
  ApiTransport(this.baseUrl, {http.Client? client, Duration? timeout, this.iap})
    : _client = client ?? http.Client(),
      _timeout = timeout ?? const Duration(seconds: 30);

  final Uri baseUrl;
  final http.Client _client;
  final Duration _timeout;

  /// Cloud builds: the Google ID token for IAP, sent in `Proxy-Authorization` (D-127 item 4).
  final IapTokens? iap;

  static const Set<String> _methods = {'GET', 'POST', 'PATCH'};
  static const String adminPrefix = '/v1/admin/';

  Future<Map<String, dynamic>> send(
    String method,
    String path, {
    Object? body,
    Map<String, String> headers = const {},
  }) async {
    if (!path.startsWith(adminPrefix) || path.contains('..')) {
      throw const ApiFailure(0, 'CLIENT_ERROR', 'Only the admin API can be called.');
    }
    if (!_methods.contains(method)) {
      throw const ApiFailure(0, 'CLIENT_ERROR', 'This request is not allowed.');
    }
    var (response, envelope) = await _exchange(method, path, body, headers, renew: false);
    if (iap != null && envelope == null && _iapRefused(response.statusCode)) {
      // IAP itself refused (not our API): renew the Google token once and retry.
      (response, envelope) = await _exchange(method, path, body, headers, renew: true);
      if (envelope == null && _iapRefused(response.statusCode)) {
        iap!.forget();
        throw const ApiFailure(
          401,
          'IAP_REQUIRED',
          'Choose your authorised Google account again to reach the admin service.',
        );
      }
    }
    final ok = response.statusCode >= 200 && response.statusCode < 300;
    if (ok && envelope?['success'] == true) {
      final data = envelope?['data'];
      return data is Map<String, dynamic> ? data : <String, dynamic>{'value': data};
    }
    final error = envelope?['error'];
    final map = error is Map<String, dynamic> ? error : const <String, dynamic>{};
    throw ApiFailure(
      response.statusCode,
      map['code'] as String? ?? 'UNEXPECTED',
      map['message'] as String? ?? 'The request failed. Please try again.',
      requestId: envelope?['request_id'] as String?,
    );
  }

  static bool _iapRefused(int status) => status == 401 || status == 403 || status == 302;

  Future<(http.Response, Map<String, dynamic>?)> _exchange(
    String method,
    String path,
    Object? body,
    Map<String, String> headers, {
    required bool renew,
  }) async {
    final request = http.Request(method, baseUrl.resolve(path))
      ..followRedirects = false
      ..headers['Accept'] = 'application/json'
      ..headers.addAll(headers);
    if (body != null) {
      request.headers['Content-Type'] = 'application/json';
      request.body = jsonEncode(body);
    }
    final tokens = iap;
    if (tokens != null) {
      try {
        final token = renew ? await tokens.refresh() : await tokens.current();
        request.headers['Proxy-Authorization'] = 'Bearer $token';
      } on IapSignInRequired {
        throw const ApiFailure(
          401,
          'IAP_REQUIRED',
          'Choose your authorised Google account to reach the admin service.',
        );
      }
    }
    final http.Response response;
    try {
      response = await http.Response.fromStream(await _client.send(request).timeout(_timeout));
    } on ApiFailure {
      rethrow;
    } on Object {
      throw const ApiFailure(0, 'OFFLINE', 'You are offline or the server cannot be reached.');
    }
    Map<String, dynamic>? envelope;
    try {
      final decoded = jsonDecode(utf8.decode(response.bodyBytes));
      if (decoded is Map<String, dynamic>) envelope = decoded;
    } on Object {
      envelope = null;
    }
    return (response, envelope);
  }
}
