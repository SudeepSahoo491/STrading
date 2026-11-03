/// Wiring for the authentication feature (Riverpod, D-090). The phone verifier is
/// overridden at bootstrap (the Firebase Auth emulator in local/test/dev, D-092;
/// unavailable in staging/production until P12).
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../app/app_info.dart';
import '../../../core/providers.dart';
import '../data/auth_repository.dart';
import '../data/phone_verifier.dart';
import '../data/session_manager.dart';

final phoneVerifierProvider = Provider<PhoneVerifier>((ref) => const UnavailablePhoneVerifier());

final authRepositoryProvider = Provider<AuthRepository>((ref) => AuthRepository(ref.watch(apiClientProvider)));

final installationIdProvider = Provider<InstallationId>((ref) => InstallationId(ref.watch(secureStoreProvider)));

final sessionManagerProvider = Provider<SessionManager>((ref) {
  final manager = SessionManager(
    tokens: ref.watch(tokenStoreProvider),
    cleanup: ref.watch(sessionCleanupProvider),
    repository: () => ref.read(authRepositoryProvider),
    logger: ref.watch(loggerProvider),
  );
  ref.onDispose(manager.dispose);
  return manager;
});

/// `client` for verify and register.
final clientInfoProvider = FutureProvider<ClientInfo>(
  (ref) async => ClientInfo(installationId: await ref.watch(installationIdProvider).read(), appVersion: kAppVersion),
);

/// The clock, overridable in tests.
final clockProvider = Provider<DateTime Function()>((ref) => DateTime.now);
