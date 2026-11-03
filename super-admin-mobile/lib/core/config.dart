/// Build configuration of the Super Admin app (D-105, D-106). No secret lives here: only the
/// environment, the admin API's address and, for local builds, the Firebase Auth emulator.
library;

import 'package:flutter/foundation.dart';

class EmulatorAddress {
  const EmulatorAddress(this.host, this.port);

  final String host;
  final int port;
}

class AppConfig {
  const AppConfig({required this.environment, required this.apiBaseUrl, this.emulator});

  final String environment;
  final Uri apiBaseUrl;
  final EmulatorAddress? emulator;

  /// The local Firebase Auth emulator path exists only in debug builds of a local environment.
  bool get usesLocalIdentity => kDebugMode && environment == 'local' && emulator != null;

  static const Set<String> _known = {'local', 'test', 'dev', 'staging', 'prod'};
  static const Set<String> _insecureAllowed = {'local', 'test'};

  /// Validates raw values. A bad configuration returns a reason and the app opens nothing.
  static (AppConfig?, String?) parse({
    required String environment,
    required String apiBaseUrl,
    required String emulator,
    bool releaseBuild = kReleaseMode,
  }) {
    if (!_known.contains(environment)) return (null, 'Unknown environment.');
    final uri = Uri.tryParse(apiBaseUrl);
    if (uri == null || !uri.hasScheme || uri.host.isEmpty) return (null, 'No admin API address.');
    if (uri.hasQuery || uri.hasFragment || uri.userInfo.isNotEmpty) {
      return (null, 'The admin API address has extra parts.');
    }
    final local = _insecureAllowed.contains(environment);
    if (uri.scheme != 'https' && !(uri.scheme == 'http' && local)) {
      return (null, 'The admin API must use HTTPS.');
    }
    if (releaseBuild && local) return (null, 'A release build cannot use a local environment.');
    EmulatorAddress? address;
    if (emulator.isNotEmpty) {
      if (!local) return (null, 'The Firebase Auth emulator is only for local builds.');
      final parts = emulator.split(':');
      final port = parts.length == 2 ? int.tryParse(parts[1]) : null;
      if (port == null) return (null, 'The Firebase Auth emulator address is not valid.');
      address = EmulatorAddress(parts[0], port);
    }
    return (AppConfig(environment: environment, apiBaseUrl: uri, emulator: address), null);
  }

  static (AppConfig?, String?) fromEnvironment() => parse(
    environment: const String.fromEnvironment('STRADING_ENV'),
    apiBaseUrl: const String.fromEnvironment('STRADING_ADMIN_API_BASE_URL'),
    emulator: const String.fromEnvironment('STRADING_FIREBASE_AUTH_EMULATOR'),
  );
}
