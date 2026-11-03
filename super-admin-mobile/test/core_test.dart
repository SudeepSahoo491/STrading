import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:strading_super_admin/core/api_client.dart';
import 'package:strading_super_admin/core/config.dart';
import 'package:strading_super_admin/core/proofs.dart';

import 'support/fakes.dart';

void main() {
  group('transport', () {
    test('refuses anything outside the admin API', () async {
      final transport = transportWith((_) async => fail('no request expected'));
      for (final path in ['/v1/auth/refresh', '/v1/orders', '/v1/admin/../orders']) {
        await expectLater(transport.send('GET', path), throwsA(isA<ApiFailure>()));
      }
    });

    test('refuses a method the app never uses', () async {
      final transport = transportWith((_) async => fail('no request expected'));
      await expectLater(transport.send('DELETE', '/v1/admin/users'), throwsA(isA<ApiFailure>()));
    });

    test('shows only the server\'s safe message and reference', () async {
      final transport = transportWith((_) async => failure('FORBIDDEN', 403));
      await expectLater(
        transport.send('GET', '/v1/admin/users'),
        throwsA(
          isA<ApiFailure>()
              .having((f) => f.code, 'code', 'FORBIDDEN')
              .having((f) => f.requestId, 'request', 'REQ-2'),
        ),
      );
    });

    test('a network failure is offline, not an error page', () async {
      final transport = transportWith((_) async => throw Exception('socket'));
      await expectLater(
        transport.send('GET', '/v1/admin/users'),
        throwsA(isA<ApiFailure>().having((f) => f.offline, 'offline', isTrue)),
      );
    });
  });

  group('configuration', () {
    (AppConfig?, String?) parse(
      String env,
      String url, {
      String emulator = '',
      bool release = false,
    }) => AppConfig.parse(
      environment: env,
      apiBaseUrl: url,
      emulator: emulator,
      releaseBuild: release,
    );

    test('a local debug build may use the local stack', () {
      final (config, _) = parse('local', 'http://127.0.0.1:8001', emulator: '127.0.0.1:9099');
      expect(config?.emulator?.port, 9099);
    });

    test('non-local environments need HTTPS', () {
      expect(parse('prod', 'http://admin.example.com').$1, isNull);
      expect(parse('prod', 'https://admin.example.com').$1, isNotNull);
    });

    test('the emulator is refused outside local and test', () {
      expect(parse('staging', 'https://a.example.com', emulator: '10.0.0.1:9099').$1, isNull);
    });

    test('a release build can never use a local environment', () {
      expect(parse('local', 'http://127.0.0.1:8001', release: true).$1, isNull);
    });

    test('an unknown environment or a credentialed URL is refused', () {
      expect(parse('', 'https://a.example.com').$1, isNull);
      expect(parse('prod', 'https://user:pw@a.example.com').$1, isNull);
    });
  });

  group('device proofs match the server byte for byte', () {
    // Computed by strading.staff.android (see backend test_android_proof_vectors).
    test('refresh statement', () {
      final message = refreshMessage(
        sessionId: 'ASN-AAAAAAAAAAAA',
        generation: 7,
        refreshToken: 'refresh-token-value',
        nonce: 'nonce-value-0000',
      );
      expect(
        utf8.decode(message),
        'strading-admin-refresh-v1\nASN-AAAAAAAAAAAA\n7\n'
        'e65009f6e0ae9fc204adcb73a208f63c582b7839bde7fe836da36a3df6ae7a85\nnonce-value-0000',
      );
    });

    test('registration statement', () {
      final message = registrationMessage('flow-token-value', utf8.encode('public-key-bytes'));
      expect(
        utf8.decode(message),
        'strading-admin-device-register-v1\n315fee845a4c25c6e61537b31d61d12d5adabe2e2d14c7898ce7e21d127d6d28\nad745f4e0af66a2c7ba9e95cf8ea65addb47d86ed989854c6f84f62fc177bd83',
      );
    });
  });
}
