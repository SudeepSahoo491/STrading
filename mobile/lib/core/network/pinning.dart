/// Certificate pinning policy (SECURITY_MODEL §9; D-090).
///
/// Dart's HTTP stack (dart:io) does not read Android's network security config
/// pin-set, so pinning is enforced here: a pinned client trusts only the bundled
/// certificates (a primary and a backup), never the system store. Production pins do
/// not exist yet (the domain arrives in P12, signing and distribution are Q-064), so
/// no placeholder pins are shipped and staging/production configurations without
/// pins are refused by [AppConfig].
library;

import 'dart:io';

import 'package:flutter/services.dart' show AssetBundle;
import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';

class PinningPolicy {
  const PinningPolicy({required this.trustedCertificateAssets});

  /// Local development and tests: system trust, no pins.
  static const PinningPolicy none = PinningPolicy(trustedCertificateAssets: []);

  /// A primary and a backup are required before pinning is accepted.
  static const int minimumPins = 2;

  /// Asset paths of PEM certificates (trust anchors) the client may trust.
  final List<String> trustedCertificateAssets;

  bool get enabled => trustedCertificateAssets.isNotEmpty;
}

/// Builds the HTTP client for a policy. Without pins it uses the platform trust
/// store; with pins it trusts only the pinned certificates.
Future<http.Client> createHttpClient(PinningPolicy policy, AssetBundle assets) async {
  if (!policy.enabled) {
    return IOClient(HttpClient()..connectionTimeout = const Duration(seconds: 15));
  }
  final context = SecurityContext(withTrustedRoots: false);
  for (final asset in policy.trustedCertificateAssets) {
    final data = await assets.load(asset);
    context.setTrustedCertificatesBytes(data.buffer.asUint8List());
  }
  final client = HttpClient(context: context)
    ..connectionTimeout = const Duration(seconds: 15)
    // Never accept a certificate outside the pinned set.
    ..badCertificateCallback = (_, _, _) => false;
  return IOClient(client);
}
