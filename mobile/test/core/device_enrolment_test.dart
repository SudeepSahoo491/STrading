import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:strading/core/config/app_config.dart';
import 'package:strading/core/logging/app_logger.dart';
import 'package:strading/core/network/api_client.dart';
import 'package:strading/core/network/connectivity.dart';
import 'package:strading/core/security/device_enrolment.dart';
import 'package:strading/core/security/device_key.dart';
import 'package:strading/core/security/integrity.dart';
import 'package:strading/core/security/token_store.dart';

import 'device_key_test.dart' show FakeSigner;

class _NoTokens implements AccessTokenSource {
  @override
  Future<String?> accessToken() async => null;
}

class _Reachability implements ReachabilityReporter {
  @override
  void reportReachable() {}

  @override
  void reportUnreachable() {}
}

void main() {
  final challenge = Uint8List.fromList(List<int>.generate(32, (i) => i));
  late List<http.Request> requests;

  DeviceEnrolment enrolment(FakeSigner signer, http.Response Function(http.Request) handler) {
    requests = [];
    final api = ApiClient(
      httpClient: MockClient((request) async {
        requests.add(request);
        return handler(request);
      }),
      config: AppConfig.create(environment: 'local', apiBaseUrl: 'http://10.0.2.2:8000'),
      tokens: _NoTokens(),
      integrity: StubIntegrityProvider(AppEnvironment.local),
      reachability: _Reachability(),
      logger: AppLogger(),
      sleep: (_) async {},
    );
    return DeviceEnrolment(
      api: api,
      signer: signer,
      installationId: () async => '0b4e8c1e-2f8e-4c1b-9b2f-0d3f5a6b7c8d',
      logger: AppLogger(),
    );
  }

  http.Response ok(Object data, [int status = 200]) => http.Response(
    jsonEncode({'success': true, 'data': data, 'request_id': 'R'}),
    status,
    headers: {'content-type': 'application/json'},
  );

  http.Response err(int status, String code, [String? reason]) => http.Response(
    jsonEncode({
      'success': false,
      'error': {'code': code, 'message': 'm', 'reason': ?reason},
      'request_id': 'R',
    }),
    status,
    headers: {'content-type': 'application/json'},
  );

  test('challenge, hardware key with that challenge, then the chain is registered', () async {
    final signer = FakeSigner();
    final e = enrolment(signer, (request) {
      if (request.url.path == '/v1/device/challenge') return ok({'challenge': base64.encode(challenge)});
      return ok({'key_id': 'k', 'expires_at': '2026-12-16T00:00:00Z', 'security_level': 1}, 201);
    });
    expect(await e.enrol(), EnrolmentOutcome.enrolled);
    expect(signer.lastChallenge, challenge);
    final register = jsonDecode(requests.last.body) as Map<String, Object?>;
    expect(register['installation_id'], '0b4e8c1e-2f8e-4c1b-9b2f-0d3f5a6b7c8d');
    expect(register['challenge'], base64.encode(challenge));
    expect(register['chain'], [for (final der in signer.chain) base64.encode(der)]);
    expect(requests.every((r) => !r.headers.containsKey('X-Integrity-Token')), isTrue);
  });

  test('an attestation the server refuses is final: no software fallback, no retry', () async {
    final e = enrolment(FakeSigner(), (request) {
      if (request.url.path == '/v1/device/challenge') return ok({'challenge': base64.encode(challenge)});
      return err(403, 'INTEGRITY_CHECK_FAILED', 'ATTESTATION_REJECTED');
    });
    expect(await e.enrol(), EnrolmentOutcome.refused);
    expect(requests, hasLength(2));
  });

  test('a device whose Keystore cannot create the key is refused locally', () async {
    final signer = FakeSigner()..generateError = const DeviceKeyUnavailable('KEYSTORE');
    final e = enrolment(signer, (_) => ok({'challenge': base64.encode(challenge)}));
    expect(await e.enrol(), EnrolmentOutcome.refused);
    expect(requests, hasLength(1));
  });

  test('a server or network outage is "unavailable", never "refused"', () async {
    final e = enrolment(FakeSigner(), (_) => err(503, 'SERVICE_UNAVAILABLE'));
    expect(await e.enrol(), EnrolmentOutcome.unavailable);
  });

  test('concurrent callers share one enrolment', () async {
    final e = enrolment(FakeSigner(), (request) {
      if (request.url.path == '/v1/device/challenge') return ok({'challenge': base64.encode(challenge)});
      return ok({'key_id': 'k', 'expires_at': '2026-12-16T00:00:00Z', 'security_level': 1}, 201);
    });
    final results = await Future.wait([e.enrol(), e.enrol(), e.enrol()]);
    expect(results, everyElement(EnrolmentOutcome.enrolled));
    expect(requests, hasLength(2));
  });
}
