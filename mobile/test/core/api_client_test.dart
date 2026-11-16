import 'dart:async';
import 'dart:convert';
import 'dart:io' show SocketException;
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:strading/core/config/app_config.dart';
import 'package:strading/core/logging/app_logger.dart';
import 'package:strading/core/network/api_client.dart';
import 'package:strading/core/network/api_failure.dart';
import 'package:strading/core/network/connectivity.dart';
import 'package:strading/core/network/idempotency.dart';
import 'package:strading/core/security/device_key.dart';
import 'package:strading/core/security/integrity.dart';
import 'package:strading/core/security/token_store.dart';

import 'device_key_test.dart' show FakeSigner;

class _Tokens implements AccessTokenSource {
  _Tokens(this.token);

  final String? token;

  @override
  Future<String?> accessToken() async => token;
}

class _RecordingIntegrity implements IntegrityProvider {
  final List<String> bindings = [];

  @override
  Future<String?> tokenFor({required String requestBinding}) async {
    bindings.add(requestBinding);
    return 'tok';
  }
}

class _Reachability implements ReachabilityReporter {
  final List<String> events = [];

  @override
  void reportReachable() => events.add('online');

  @override
  void reportUnreachable() => events.add('offline');
}

http.Response _json(int status, Map<String, Object?> body, {Map<String, String> headers = const {}}) =>
    http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json', ...headers});

Map<String, Object?> _ok(Object? data) => {'success': true, 'data': data, 'request_id': 'REQ-1'};

Map<String, Object?> _err(String code, {String message = 'Safe message.', Map<String, Object?> extra = const {}}) => {
  'success': false,
  'error': {'code': code, 'message': message, ...extra},
  'request_id': 'REQ-2',
};

void main() {
  final config = AppConfig.create(environment: 'local', apiBaseUrl: 'http://10.0.2.2:8000');
  late List<http.Request> requests;
  late _Reachability reachability;
  late List<String> logLines;

  ApiClient client(
    http.Client inner, {
    String? token = 'access-token-value',
    IntegrityProvider? integrity,
    RetryPolicy retry = const RetryPolicy(delays: [Duration.zero, Duration.zero]),
    Duration timeout = const Duration(seconds: 5),
    DeviceProof? deviceProof,
    Future<void> Function()? enrol,
  }) {
    return ApiClient(
      httpClient: inner,
      config: config,
      tokens: _Tokens(token),
      integrity: integrity ?? StubIntegrityProvider(AppEnvironment.local),
      reachability: reachability,
      logger: AppLogger(sink: logLines.add, enabled: true),
      readRetry: retry,
      timeout: timeout,
      sleep: (_) async {},
      deviceProof: deviceProof,
      enrol: enrol,
    );
  }

  setUp(() {
    requests = [];
    reachability = _Reachability();
    logLines = [];
  });

  MockClient respond(http.Response Function(http.Request) handler) => MockClient((request) async {
    requests.add(request);
    return handler(request);
  });

  group('envelope and errors', () {
    test('a success envelope returns data and the request id', () async {
      final api = client(respond((_) => _json(200, _ok({'username': 'sudeep_s'}))));
      final response = await api.get('/v1/me');
      expect(response.object['username'], 'sudeep_s');
      expect(response.requestId, 'REQ-1');
      expect(requests.single.url.toString(), 'http://10.0.2.2:8000/v1/me');
    });

    test('known codes map to typed kinds', () async {
      final cases = <String, (int, ApiFailureKind)>{
        'UNAUTHENTICATED': (401, ApiFailureKind.unauthenticated),
        'SESSION_REVOKED': (401, ApiFailureKind.sessionRevoked),
        'STEP_UP_REQUIRED': (403, ApiFailureKind.stepUpRequired),
        'INTEGRITY_CHECK_FAILED': (403, ApiFailureKind.integrityFailed),
        'TERMS_NOT_ACCEPTED': (403, ApiFailureKind.termsNotAccepted),
        'ACCOUNT_RESTRICTED': (403, ApiFailureKind.accountRestricted),
        'NOT_FOUND': (404, ApiFailureKind.notFound),
        'IDEMPOTENCY_KEY_REUSED': (422, ApiFailureKind.idempotencyKeyReused),
        'CONFLICT_STATE': (409, ApiFailureKind.conflict),
        'MAINTENANCE_MODE': (503, ApiFailureKind.maintenance),
      };
      for (final entry in cases.entries) {
        final api = client(respond((_) => _json(entry.value.$1, _err(entry.key))));
        await expectLater(
          api.get('/v1/me'),
          throwsA(
            isA<ApiFailure>().having((f) => f.kind, 'kind', entry.value.$2).having((f) => f.code, 'code', entry.key),
          ),
        );
      }
    });

    test('a rate limit carries retry_after_seconds', () async {
      final api = client(respond((_) => _json(429, _err('RATE_LIMITED', extra: {'retry_after_seconds': 120}))));
      await expectLater(
        api.get('/v1/me'),
        throwsA(isA<ApiFailure>().having((f) => f.retryAfter, 'retryAfter', const Duration(seconds: 120))),
      );
    });

    test('a rate limit falls back to the Retry-After header', () async {
      final api = client(respond((_) => _json(429, _err('RATE_LIMITED'), headers: {'retry-after': '30'})));
      await expectLater(
        api.get('/v1/me'),
        throwsA(isA<ApiFailure>().having((f) => f.retryAfter, 'retryAfter', const Duration(seconds: 30))),
      );
    });

    test('validation details and business extras are kept; the message is the safe server text', () async {
      final api = client(
        respond(
          (_) => _json(422, {
            'success': false,
            'error': {
              'code': 'PRICE_LIMIT_EXCEEDED',
              'message': 'Price exceeds your maximum of ₹2,154',
              'max_allowed': {'amount_paise': 215400, 'display': '₹2,154'},
              'details': [
                {'loc': 'body.price', 'type': 'too_high'},
              ],
            },
            'request_id': 'REQ-3',
          }),
        ),
      );
      try {
        await api.send('POST', '/v1/listings', body: {'price': 1});
        fail('expected a failure');
      } on ApiFailure catch (failure) {
        expect(failure.kind, ApiFailureKind.business);
        expect(failure.code, 'PRICE_LIMIT_EXCEEDED');
        expect(failure.message, 'Price exceeds your maximum of ₹2,154');
        expect(failure.extra['max_allowed'], isA<Map<String, Object?>>());
        expect(failure.details.single.loc, 'body.price');
        expect(failure.requestId, 'REQ-3');
      }
    });

    test('a non-envelope body is a protocol failure; a bare 503 is service unavailable', () async {
      await expectLater(
        client(respond((_) => http.Response('<html>', 502))).get('/v1/me'),
        throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.protocol)),
      );
      await expectLater(
        client(respond((_) => http.Response('', 503))).get('/v1/me'),
        throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.serviceUnavailable)),
      );
    });
  });

  group('headers', () {
    test('the bearer token is sent; without a token no request is made', () async {
      await client(respond((_) => _json(200, _ok(null)))).get('/v1/me');
      expect(requests.single.headers['Authorization'], 'Bearer access-token-value');

      requests.clear();
      await expectLater(
        client(respond((_) => _json(200, _ok(null))), token: null).get('/v1/me'),
        throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.unauthenticated)),
      );
      expect(requests, isEmpty);
    });

    test('the integrity header is the dev stub only where requested', () async {
      final api = client(respond((_) => _json(200, _ok(null))));
      await api.send('POST', '/v1/auth/refresh', body: {'refresh_token': 'x'}, authenticated: false, integrity: true);
      expect(requests.last.headers['X-Integrity-Token'], 'stub-pass');
      await api.get('/v1/me');
      expect(requests.last.headers.containsKey('X-Integrity-Token'), isFalse);
    });

    test('the integrity token is bound to the request hash of method, path and body (D-139)', () async {
      final integrity = _RecordingIntegrity();
      final api = client(respond((_) => _json(200, _ok(null))), integrity: integrity);
      await api.send('POST', '/v1/auth/refresh', body: {'refresh_token': 'x'}, authenticated: false, integrity: true);
      expect(integrity.bindings.single, ApiClient.requestHash('POST', '/v1/auth/refresh', requests.last.bodyBytes));
      expect(requests.last.headers['X-Integrity-Token'], 'tok');
    });

    test('authenticated and integrity requests carry the device proof; device enrolment does not', () async {
      final signer = FakeSigner(spki: Uint8List.fromList(List<int>.filled(91, 7)));
      final api = client(respond((_) => _json(200, _ok({'challenge': 'x'}))), deviceProof: DeviceProof(signer));
      await api.get('/v1/me');
      expect(requests.last.headers['X-Device-Key'], DeviceProof.keyIdOf(signer.spki!));
      expect(requests.last.headers['X-Device-Proof']!.split('.'), hasLength(3));
      await api.send('POST', '/v1/auth/start', body: {'phone': '+91'}, authenticated: false, integrity: true);
      expect(requests.last.headers.containsKey('X-Device-Proof'), isTrue);
      await api.send('POST', '/v1/device/challenge', body: {'installation_id': 'i'}, authenticated: false);
      expect(requests.last.headers.containsKey('X-Device-Key'), isFalse);
      expect(requests.last.headers.containsKey('X-Integrity-Token'), isFalse);
      // The signed body is exactly the body sent.
      expect(signer.signed, hasLength(2));
    });

    test('DEVICE_KEY_REQUIRED enrols once and resends once; other refusals do not', () async {
      var enrolments = 0;
      var calls = 0;
      final api = client(
        respond((_) {
          calls++;
          return calls == 1
              ? _json(403, _err('INTEGRITY_CHECK_FAILED', extra: {'reason': 'DEVICE_KEY_REQUIRED'}))
              : _json(200, _ok({'ok': true}));
        }),
        enrol: () async => enrolments++,
      );
      expect((await api.get('/v1/me')).object['ok'], isTrue);
      expect(enrolments, 1);

      calls = 0;
      final refused = client(
        respond((_) => _json(403, _err('INTEGRITY_CHECK_FAILED', extra: {'reason': 'DEVICE_KEY_REQUIRED'}))),
        enrol: () async => enrolments++,
      );
      await expectLater(refused.get('/v1/me'), throwsA(isA<ApiFailure>()));
      expect(enrolments, 2, reason: 'one enrolment, then the failure is returned (no loop)');

      final invalid = client(
        respond((_) => _json(403, _err('INTEGRITY_CHECK_FAILED', extra: {'reason': 'DEVICE_PROOF_INVALID'}))),
        enrol: () async => enrolments++,
      );
      await expectLater(invalid.get('/v1/me'), throwsA(isA<ApiFailure>()));
      expect(enrolments, 2, reason: 'an invalid proof is never answered by re-enrolling');
    });

    test('a build without a Play Integrity provider sends no integrity token (backend fails closed)', () async {
      final api = client(respond((_) => _json(200, _ok(null))), integrity: const UnavailableIntegrityProvider());
      await api.send('POST', '/v1/auth/refresh', body: {}, authenticated: false, integrity: true);
      expect(requests.last.headers.containsKey('X-Integrity-Token'), isFalse);
    });

    test('admin and non-consumer paths are refused before any request', () async {
      final api = client(respond((_) => _json(200, _ok(null))));
      expect(() => api.get('/v1/admin/users'), throwsArgumentError);
      expect(() => api.get('/health/ready'), throwsArgumentError);
      expect(() => api.get('/v1/../v1/admin'), throwsArgumentError);
      expect(requests, isEmpty);
    });
  });

  group('idempotency', () {
    test('a retried action re-sends the same Idempotency-Key', () async {
      var calls = 0;
      final api = client(
        MockClient((request) async {
          requests.add(request);
          calls++;
          if (calls == 1) throw const SocketException('down');
          return _json(201, _ok({'order_id': 'ORD-1'}));
        }),
      );
      final action = IdempotentAction();
      await expectLater(
        api.send('POST', '/v1/orders', body: {'listing_id': 'LST-1'}, action: action),
        throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.network)),
      );
      expect(action.finished, isFalse);
      final response = await api.send('POST', '/v1/orders', body: {'listing_id': 'LST-1'}, action: action);
      expect(response.statusCode, 201);
      expect(requests.map((r) => r.headers['Idempotency-Key']).toSet(), {action.key});
      expect(action.attempts, 2);
      expect(action.finished, isTrue);
      expect(() => api.send('POST', '/v1/orders', action: action), throwsStateError);
    });

    test('a final failure closes the action; a new action gets a new key', () async {
      final api = client(respond((_) => _json(409, _err('CONFLICT_STATE'))));
      final first = IdempotentAction();
      await expectLater(api.send('POST', '/v1/orders', action: first), throwsA(isA<ApiFailure>()));
      expect(first.finished, isTrue);
      expect(IdempotentAction().key, isNot(first.key));
    });

    test('a replayed response is flagged', () async {
      final api = client(respond((_) => _json(201, _ok(null), headers: {'idempotent-replayed': 'true'})));
      final response = await api.send('POST', '/v1/orders', action: IdempotentAction());
      expect(response.replayed, isTrue);
    });

    test('keys are lower-case UUID v4', () {
      final key = newIdempotencyKey();
      expect(isValidIdempotencyKey(key), isTrue);
      expect(key[14], '4');
      expect(() => IdempotentAction(key: 'not-a-uuid'), throwsArgumentError);
    });
  });

  group('retries, timeouts and connectivity', () {
    test('reads retry on network failure, then succeed', () async {
      var calls = 0;
      final api = client(
        MockClient((request) async {
          calls++;
          if (calls < 3) throw http.ClientException('reset');
          return _json(200, _ok(null));
        }),
      );
      await api.get('/v1/me');
      expect(calls, 3);
      expect(reachability.events.last, 'online');
    });

    test('mutations are never retried automatically', () async {
      var calls = 0;
      final api = client(
        MockClient((request) async {
          calls++;
          throw const SocketException('down');
        }),
      );
      await expectLater(api.send('POST', '/v1/orders', action: IdempotentAction()), throwsA(isA<ApiFailure>()));
      expect(calls, 1);
      expect(reachability.events.last, 'offline');
    });

    test('a request that does not finish in time is a timeout', () async {
      final never = Completer<http.StreamedResponse>();
      final api = client(
        MockClient.streaming((request, body) => never.future),
        retry: RetryPolicy.none,
        timeout: const Duration(milliseconds: 20),
      );
      await expectLater(
        api.get('/v1/me'),
        throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.timeout)),
      );
      expect(reachability.events, ['offline']);
    });
  });

  group('raw bytes (Owned Things delivery, D-099)', () {
    test('a ranged read sends the Range header and returns the bytes unchanged', () async {
      final api = client(
        respond((_) => http.Response.bytes([1, 2, 3], 206, headers: {'content-type': 'application/octet-stream'})),
      );
      final bytes = await api.getBytes('/v1/content-sessions/CSN-AAAAAAAAAAAA/files/1', range: (0, 2));
      expect(bytes, [1, 2, 3]);
      expect(requests.single.headers['Range'], 'bytes=0-2');
      expect(requests.single.headers['Authorization'], 'Bearer access-token-value');
    });

    test('an error is parsed from the envelope, never returned as bytes', () async {
      final api = client(respond((_) => _json(409, _err('CONFLICT_STATE'))));
      await expectLater(
        api.getBytes('/v1/content-sessions/CSN-AAAAAAAAAAAA/files/1', range: (0, 2)),
        throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.conflict)),
      );
    });

    test('byte reads retry on network failure', () async {
      var calls = 0;
      final api = client(
        MockClient((request) async {
          calls++;
          if (calls < 2) throw http.ClientException('reset');
          return http.Response.bytes([9], 200);
        }),
      );
      expect(await api.getBytes('/v1/certificate-grants/CRT-AAAAAAAAAAAA/document'), [9]);
      expect(calls, 2);
    });
  });

  test('logs never contain tokens, keys or bodies', () async {
    final api = client(respond((_) => _json(200, _ok({'secret': 'body-value'}))));
    final action = IdempotentAction();
    await api.send('POST', '/v1/orders', body: {'utr': '412345678901'}, integrity: true, action: action);
    final all = logLines.join('\n');
    expect(all, contains('POST /v1/orders -> 200'));
    expect(all, isNot(contains('access-token-value')));
    expect(all, isNot(contains('stub-pass')));
    expect(all, isNot(contains(action.key)));
    expect(all, isNot(contains('412345678901')));
    expect(all, isNot(contains('body-value')));
  });
}
