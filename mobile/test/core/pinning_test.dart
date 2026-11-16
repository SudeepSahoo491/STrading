import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/core/config/app_config.dart';
import 'package:strading/core/network/pinning.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('staging and production pin the two Google Trust Services roots (D-140)', () async {
    const policy = PinningPolicy.googleTrustServices;
    expect(policy.trustedCertificateAssets, hasLength(PinningPolicy.minimumPins));
    for (final asset in policy.trustedCertificateAssets) {
      final pem = await rootBundle.loadString(asset);
      expect(pem, startsWith('-----BEGIN CERTIFICATE-----'));
      expect(pem, isNot(contains('PRIVATE KEY')));
    }
    // The bundled anchors load into a trust-only context (no system roots).
    final context = SecurityContext(withTrustedRoots: false);
    for (final asset in policy.trustedCertificateAssets) {
      final bytes = await rootBundle.load(asset);
      context.setTrustedCertificatesBytes(bytes.buffer.asUint8List());
    }
  });

  test('a pinned staging configuration is accepted; an unpinned one is refused', () {
    expect(
      () => AppConfig.create(environment: 'staging', apiBaseUrl: 'https://api.example.in', cloudProjectNumber: '1'),
      throwsA(isA<ConfigurationError>()),
    );
    final config = AppConfig.create(
      environment: 'staging',
      apiBaseUrl: 'https://api.example.in',
      pinning: PinningPolicy.googleTrustServices,
      cloudProjectNumber: '1059947366395',
    );
    expect(config.pinning.enabled, isTrue);
  });
}
