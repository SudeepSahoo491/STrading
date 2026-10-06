/// Build-time configuration (D-090). Values come from `--dart-define` /
/// `--dart-define-from-file` (for example `config/local.json`); nothing secret is
/// ever placed here, because the APK will be inspected (PDF §46).
///
/// The configuration fails closed: an unknown environment, a non-HTTPS API outside
/// local development, or a staging/production build without certificate pins is
/// refused, and the app then shows a configuration error and makes no request.
library;

import '../network/pinning.dart';

/// Mirrors the backend's environments. The integrity stub is accepted only in
/// local, test and dev, exactly as the backend allows it.
enum AppEnvironment {
  local,
  test,
  dev,
  staging,
  prod;

  bool get allowsIntegrityStub => this == local || this == test || this == dev;

  bool get allowsLocalCleartext => this == local || this == test;

  bool get requiresPinning => this == staging || this == prod;

  static AppEnvironment? parse(String value) {
    for (final env in values) {
      if (env.name == value) return env;
    }
    return null;
  }
}

class ConfigurationError implements Exception {
  const ConfigurationError(this.message);

  final String message;

  @override
  String toString() => 'ConfigurationError: $message';
}

class AppConfig {
  AppConfig._({required this.environment, required this.apiBaseUri, required this.pinning});

  /// Validates and builds a configuration. Throws [ConfigurationError] instead of
  /// returning anything unsafe.
  factory AppConfig.create({
    required String environment,
    required String apiBaseUrl,
    PinningPolicy pinning = PinningPolicy.none,
  }) {
    final env = AppEnvironment.parse(environment.trim());
    if (env == null) {
      throw ConfigurationError('Unknown environment "$environment".');
    }
    final uri = Uri.tryParse(apiBaseUrl.trim());
    if (uri == null || !uri.hasScheme || uri.host.isEmpty) {
      throw const ConfigurationError('The API base URL is missing or invalid.');
    }
    if (uri.hasQuery || uri.hasFragment || uri.userInfo.isNotEmpty) {
      throw const ConfigurationError('The API base URL must not carry a query, fragment or credentials.');
    }
    if (uri.scheme != 'https') {
      final localHost = _localHosts.contains(uri.host);
      if (!(uri.scheme == 'http' && env.allowsLocalCleartext && localHost)) {
        throw const ConfigurationError(
          'The API must use HTTPS (cleartext is allowed only to a local host in local/test).',
        );
      }
    }
    if (_adminHost(uri.host)) {
      throw const ConfigurationError('The consumer app must never talk to the admin API.');
    }
    if (env.requiresPinning && pinning.trustedCertificateAssets.length < PinningPolicy.minimumPins) {
      throw const ConfigurationError(
        'Staging and production builds need certificate pins (a primary and a backup); none are configured.',
      );
    }
    return AppConfig._(environment: env, apiBaseUri: uri, pinning: pinning);
  }

  /// Reads `STRADING_ENV` and `STRADING_API_BASE_URL` from the build.
  factory AppConfig.fromBuild() => AppConfig.create(
    environment: const String.fromEnvironment('STRADING_ENV'),
    apiBaseUrl: const String.fromEnvironment('STRADING_API_BASE_URL'),
  );

  static const Set<String> _localHosts = {'10.0.2.2', '127.0.0.1', 'localhost'};

  static bool _adminHost(String host) => host.startsWith('admin-api.') || host.startsWith('admin.');

  final AppEnvironment environment;
  final Uri apiBaseUri;
  final PinningPolicy pinning;
}
