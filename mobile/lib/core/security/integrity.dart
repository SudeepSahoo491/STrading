/// Integrity tokens for `X-Integrity-Token` (SECURITY_MODEL §3.1; D-045).
///
/// Local, test and dev builds use the backend's existing development stub (the
/// fixed token `stub-pass`), which the backend itself refuses outside those
/// environments. Staging and production have no provider: how integrity is attested
/// for an APK installed outside Google Play is the open decision Q-064, and which
/// endpoints need a verdict is Q-066. Until they are decided, a staging/production
/// build sends no token and the backend fails closed. Nothing here relaxes that.
library;

import '../config/app_config.dart';

abstract interface class IntegrityProvider {
  /// A token for one request, bound to [requestBinding] (method + path) where the
  /// attestation supports binding. Null means no attestation is available.
  Future<String?> tokenFor({required String requestBinding});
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

/// Staging and production until Q-064 is decided: no token, so the backend refuses.
class UnavailableIntegrityProvider implements IntegrityProvider {
  const UnavailableIntegrityProvider();

  @override
  Future<String?> tokenFor({required String requestBinding}) async => null;
}

IntegrityProvider integrityProviderFor(AppEnvironment environment) =>
    environment.allowsIntegrityStub ? StubIntegrityProvider(environment) : const UnavailableIntegrityProvider();
