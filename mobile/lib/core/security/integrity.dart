/// Integrity tokens for `X-Integrity-Token` (SECURITY_MODEL §3.1; D-045, D-139).
///
/// Local, test and dev builds use the backend's existing development stub (the
/// fixed token `stub-pass`), which the backend itself refuses outside those
/// environments. Staging and production use the Play Integrity API through the
/// Google Cloud project (no Play Console, default verdicts; owner decision D-139,
/// Q-064 option C): a standard request bound to the request hash the backend
/// recomputes. The hardware device key (`device_key.dart`) is the second, independent
/// proof on every request. Nothing here relaxes the backend's fail-closed checks.
library;

import 'package:flutter/services.dart';

import '../config/app_config.dart';
import '../logging/app_logger.dart';

abstract interface class IntegrityProvider {
  /// A token for one request, bound to [requestBinding]: the request hash
  /// (`ApiClient.requestHash`) that the backend recomputes from the request it receives.
  /// Null means no attestation is available.
  Future<String?> tokenFor({required String requestBinding});
}

/// Play Integrity standard requests (D-139) through the platform channel.
class PlayIntegrityProvider implements IntegrityProvider {
  PlayIntegrityProvider({
    required int cloudProjectNumber,
    required AppLogger logger,
    MethodChannel channel = const MethodChannel('com.strading.app/play_integrity'),
  }) : _cloudProjectNumber = cloudProjectNumber,
       _logger = logger,
       _channel = channel;

  final int _cloudProjectNumber;
  final AppLogger _logger;
  final MethodChannel _channel;
  Future<bool>? _preparing;
  bool _prepared = false;

  /// Warms the token provider (idempotent; shared by concurrent callers).
  Future<bool> prepare() {
    if (_prepared) return Future.value(true);
    return _preparing ??= _prepare().whenComplete(() => _preparing = null);
  }

  Future<bool> _prepare() async {
    try {
      await _channel.invokeMethod<bool>('prepare', {'cloudProjectNumber': _cloudProjectNumber});
      _prepared = true;
      return true;
    } on PlatformException catch (error) {
      _logger.warning('Play Integrity provider unavailable (${error.code})');
      return false;
    } on MissingPluginException {
      return false;
    }
  }

  @override
  Future<String?> tokenFor({required String requestBinding}) async {
    for (var attempt = 0; attempt < 2; attempt++) {
      if (!await prepare()) return null;
      try {
        return await _channel.invokeMethod<String>('token', {'requestHash': requestBinding});
      } on PlatformException catch (error) {
        _logger.warning('Play Integrity token unavailable (${error.code})');
        if (error.code == 'PROVIDER_INVALID' || error.code == 'NOT_PREPARED') {
          _prepared = false; // the provider expired: prepare again, once
          continue;
        }
        return null;
      } on MissingPluginException {
        return null;
      }
    }
    return null;
  }
}

/// The approved development stub. Construction outside local/test/dev throws.
class StubIntegrityProvider implements IntegrityProvider {
  StubIntegrityProvider(AppEnvironment environment) {
    if (!environment.allowsIntegrityStub) {
      throw StateError('The integrity stub is only allowed in local, test and dev (D-045).');
    }
  }

  /// The backend's public development marker (not a secret).
  static const String stubToken = 'stub-pass';

  @override
  Future<String?> tokenFor({required String requestBinding}) async => stubToken;
}

/// A build without a cloud project number: no token, so the backend refuses (fail closed).
class UnavailableIntegrityProvider implements IntegrityProvider {
  const UnavailableIntegrityProvider();

  @override
  Future<String?> tokenFor({required String requestBinding}) async => null;
}

IntegrityProvider integrityProviderFor(AppConfig config, {required AppLogger logger}) {
  final environment = config.environment;
  if (environment.allowsIntegrityStub) return StubIntegrityProvider(environment);
  final project = config.cloudProjectNumber;
  if (project == null) return const UnavailableIntegrityProvider();
  return PlayIntegrityProvider(cloudProjectNumber: project, logger: logger);
}
