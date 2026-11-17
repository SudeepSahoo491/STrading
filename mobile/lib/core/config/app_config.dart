/// Build-time configuration (D-090). Values come from `--dart-define` /
/// `--dart-define-from-file` (for example `config/local.json`); nothing secret is
/// ever placed here, because the APK will be inspected (PDF §46).
///
/// The configuration fails closed: an unknown environment, a non-HTTPS API outside
/// local development, a staging/production build without certificate pins, or a
/// Firebase Auth emulator address outside local/test/dev is refused, and the app then
/// shows a configuration error and makes no request.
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

  /// The local Firebase Auth emulator is a development tool only (owner, D-092).
  bool get allowsFirebaseAuthEmulator => this == local || this == test || this == dev;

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

/// The address of the local Firebase Auth emulator (`host:port`).
class FirebaseEmulatorAddress {
  const FirebaseEmulatorAddress({required this.host, required this.port});

  final String host;
  final int port;

  @override
  String toString() => '$host:$port';
}

/// The public settings of the registered Firebase Android app (D-127): inside every APK by
/// design, never a secret.
class FirebaseProject {
  const FirebaseProject({required this.apiKey, required this.appId, required this.projectId, required this.senderId});

  final String apiKey;
  final String appId;
  final String projectId;
  final String senderId;
}

class AppConfig {
  AppConfig._({
    required this.environment,
    required this.apiBaseUri,
    required this.pinning,
    required this.firebaseAuthEmulator,
    this.firebaseProject,
    this.cloudProjectNumber,
  });

  /// Validates and builds a configuration. Throws [ConfigurationError] instead of
  /// returning anything unsafe.
  factory AppConfig.create({
    required String environment,
    required String apiBaseUrl,
    PinningPolicy pinning = PinningPolicy.none,
    String firebaseAuthEmulator = '',
    Map<String, String> firebaseProject = const {},
    String cloudProjectNumber = '',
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
    final projectNumber = _cloudProjectNumber(cloudProjectNumber.trim(), env);
    final emulator = _emulator(firebaseAuthEmulator.trim(), env);
    final project = _project(firebaseProject);
    if (emulator != null && project != null) {
      throw const ConfigurationError('Use either the Firebase Auth emulator or a real Firebase project.');
    }
    return AppConfig._(
      environment: env,
      apiBaseUri: uri,
      pinning: pinning,
      firebaseAuthEmulator: emulator,
      firebaseProject: project,
      cloudProjectNumber: projectNumber,
    );
  }

  /// The Google Cloud project number for Play Integrity (D-139): required in staging and
  /// production (otherwise the build cannot attest and fails closed), optional elsewhere.
  static int? _cloudProjectNumber(String value, AppEnvironment env) {
    if (value.isEmpty) {
      if (!env.allowsIntegrityStub) {
        throw const ConfigurationError('Staging and production builds need the Cloud project number.');
      }
      return null;
    }
    final number = int.tryParse(value);
    if (number == null || number <= 0) {
      throw const ConfigurationError('The Cloud project number must be a positive integer.');
    }
    return number;
  }

  /// All four public Firebase values, or none. Anything partial or malformed is refused.
  static FirebaseProject? _project(Map<String, String> values) {
    final present = values.values.where((v) => v.trim().isNotEmpty).length;
    if (present == 0) return null;
    final appId = values['appId']?.trim() ?? '';
    final projectId = values['projectId']?.trim() ?? '';
    if (present != 4 ||
        !RegExp(r'^1:[0-9]+:android:[0-9a-f]+$').hasMatch(appId) ||
        !RegExp(r'^[a-z][a-z0-9-]{4,28}[a-z0-9]$').hasMatch(projectId)) {
      throw const ConfigurationError('The Firebase project settings are incomplete or invalid.');
    }
    return FirebaseProject(
      apiKey: values['apiKey']!.trim(),
      appId: appId,
      projectId: projectId,
      senderId: values['senderId']!.trim(),
    );
  }

  /// Reads `STRADING_ENV`, `STRADING_API_BASE_URL` and the optional
  /// `STRADING_FIREBASE_AUTH_EMULATOR` from the build.
  factory AppConfig.fromBuild() => AppConfig.create(
    environment: const String.fromEnvironment('STRADING_ENV'),
    apiBaseUrl: const String.fromEnvironment('STRADING_API_BASE_URL'),
    // Staging and production always pin (D-140); local, test and dev use the system store.
    pinning: (AppEnvironment.parse(const String.fromEnvironment('STRADING_ENV'))?.requiresPinning ?? false)
        ? PinningPolicy.googleTrustServices
        : PinningPolicy.none,
    firebaseAuthEmulator: const String.fromEnvironment('STRADING_FIREBASE_AUTH_EMULATOR'),
    cloudProjectNumber: const String.fromEnvironment('STRADING_CLOUD_PROJECT_NUMBER'),
    firebaseProject: const {
      'apiKey': String.fromEnvironment('STRADING_FIREBASE_API_KEY'),
      'appId': String.fromEnvironment('STRADING_FIREBASE_APP_ID'),
      'projectId': String.fromEnvironment('STRADING_FIREBASE_PROJECT_ID'),
      'senderId': String.fromEnvironment('STRADING_FIREBASE_SENDER_ID'),
    },
  );

  /// Parses `host:port`. Only local/test/dev may name an emulator, and only on a local
  /// host; staging and production can never point at it.
  static FirebaseEmulatorAddress? _emulator(String value, AppEnvironment env) {
    if (value.isEmpty) return null;
    if (!env.allowsFirebaseAuthEmulator) {
      throw const ConfigurationError('The Firebase Auth emulator is allowed only in local, test and dev builds.');
    }
    final separator = value.lastIndexOf(':');
    final host = separator > 0 ? value.substring(0, separator) : '';
    final port = separator > 0 ? int.tryParse(value.substring(separator + 1)) : null;
    if (!_localHosts.contains(host) || port == null || port < 1 || port > 65535) {
      throw const ConfigurationError('The Firebase Auth emulator must be a local host and port.');
    }
    return FirebaseEmulatorAddress(host: host, port: port);
  }

  static const Set<String> _localHosts = {'10.0.2.2', '127.0.0.1', 'localhost'};

  static bool _adminHost(String host) => host.startsWith('admin-api.') || host.startsWith('admin.');

  final AppEnvironment environment;
  final Uri apiBaseUri;
  final PinningPolicy pinning;

  /// The local Firebase Auth emulator, or null.
  final FirebaseEmulatorAddress? firebaseAuthEmulator;

  /// The real Firebase project (cloud builds, D-127), or null.
  final FirebaseProject? firebaseProject;

  /// The Google Cloud project number for Play Integrity (D-139), or null in local/test/dev.
  final int? cloudProjectNumber;

  /// Whether the app may fetch a server-issued media URL (a short-lived signed preview
  /// URL): HTTPS always; cleartext only to a local host in local/test, exactly like
  /// the API. Anything else is refused and the product-type tile is shown instead.
  bool allowsMediaUri(Uri uri) {
    if (uri.host.isEmpty || uri.userInfo.isNotEmpty || _adminHost(uri.host)) return false;
    if (uri.scheme == 'https') return true;
    return uri.scheme == 'http' && environment.allowsLocalCleartext && _localHosts.contains(uri.host);
  }
}
