/// Build configuration of the Super Admin app (D-105, D-106, D-127). No secret lives here: only the
/// environment, the admin API's address, the public Firebase app settings and the IAP audience
/// (the web OAuth client ID, public), or, for local builds, the Firebase Auth emulator.
library;

import 'package:flutter/foundation.dart';

class EmulatorAddress {
  const EmulatorAddress(this.host, this.port);

  final String host;
  final int port;
}

/// The public settings of the registered Firebase Android app (they are inside every APK).
class FirebaseSettings {
  const FirebaseSettings({
    required this.apiKey,
    required this.appId,
    required this.projectId,
    required this.senderId,
  });

  final String apiKey;
  final String appId;
  final String projectId;
  final String senderId;
}

class AppConfig {
  const AppConfig({
    required this.environment,
    required this.apiBaseUrl,
    this.emulator,
    this.firebase,
    this.iapClientId,
  });

  final String environment;
  final Uri apiBaseUrl;
  final EmulatorAddress? emulator;

  /// The real Firebase project (cloud builds). Exactly one of [firebase] and [emulator] is set.
  final FirebaseSettings? firebase;

  /// The web OAuth client that IAP uses: the audience of the Google ID token sent in
  /// `Proxy-Authorization` (D-127 item 4). Required whenever a real Firebase project is used.
  final String? iapClientId;

  /// The local Firebase Auth emulator path exists only in debug builds of a local environment.
  bool get usesLocalIdentity => kDebugMode && environment == 'local' && emulator != null;

  static const Set<String> _known = {'local', 'test', 'dev', 'staging', 'prod'};
  static const Set<String> _insecureAllowed = {'local', 'test'};

  /// Validates raw values. A bad configuration returns a reason and the app opens nothing.
  static (AppConfig?, String?) parse({
    required String environment,
    required String apiBaseUrl,
    required String emulator,
    Map<String, String> firebase = const {},
    String iapClientId = '',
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
    final values = firebase.values.where((v) => v.trim().isNotEmpty).length;
    FirebaseSettings? settings;
    if (values > 0) {
      if (values != 4) return (null, 'The Firebase settings are incomplete.');
      if (address != null) return (null, 'Use either the emulator or a real Firebase project.');
      final appId = firebase['appId']!.trim();
      final projectId = firebase['projectId']!.trim();
      if (!RegExp(r'^1:[0-9]+:android:[0-9a-f]+$').hasMatch(appId) ||
          !RegExp(r'^[a-z][a-z0-9-]{4,28}[a-z0-9]$').hasMatch(projectId)) {
        return (null, 'The Firebase settings are not valid.');
      }
      if (!RegExp(r'^[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com$').hasMatch(iapClientId)) {
        return (null, 'The IAP client ID is missing or not valid.');
      }
      settings = FirebaseSettings(
        apiKey: firebase['apiKey']!.trim(),
        appId: appId,
        projectId: projectId,
        senderId: firebase['senderId']!.trim(),
      );
    } else if (!local) {
      return (null, 'A cloud build needs the Firebase settings and the IAP client ID.');
    }
    return (
      AppConfig(
        environment: environment,
        apiBaseUrl: uri,
        emulator: address,
        firebase: settings,
        iapClientId: settings == null ? null : iapClientId,
      ),
      null,
    );
  }

  static (AppConfig?, String?) fromEnvironment() => parse(
    environment: const String.fromEnvironment('STRADING_ENV'),
    apiBaseUrl: const String.fromEnvironment('STRADING_ADMIN_API_BASE_URL'),
    emulator: const String.fromEnvironment('STRADING_FIREBASE_AUTH_EMULATOR'),
    firebase: const {
      'apiKey': String.fromEnvironment('STRADING_FIREBASE_API_KEY'),
      'appId': String.fromEnvironment('STRADING_FIREBASE_APP_ID'),
      'projectId': String.fromEnvironment('STRADING_FIREBASE_PROJECT_ID'),
      'senderId': String.fromEnvironment('STRADING_FIREBASE_SENDER_ID'),
    },
    iapClientId: const String.fromEnvironment('STRADING_IAP_CLIENT_ID'),
  );
}
