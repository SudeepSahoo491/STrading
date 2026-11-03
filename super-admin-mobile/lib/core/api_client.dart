/// The app's only way to reach admin-api. It never sends `Authorization` (the server refuses it)
/// and carries the access token in `X-Staff-Session`. Paths outside `/v1/admin/` are refused, so
/// no consumer route can ever be called from here. Nothing about a request is logged.
library;

import 'dart:convert';

import 'package:http/http.dart' as http;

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
  ApiTransport(this.baseUrl, {http.Client? client, Duration? timeout})
    : _client = client ?? http.Client(),
      _timeout = timeout ?? const Duration(seconds: 30);

  final Uri baseUrl;
  final http.Client _client;
  final Duration _timeout;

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
    final request = http.Request(method, baseUrl.resolve(path))
      ..followRedirects = false
      ..headers['Accept'] = 'application/json'
      ..headers.addAll(headers);
    if (body != null) {
      request.headers['Content-Type'] = 'application/json';
      request.body = jsonEncode(body);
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
}
