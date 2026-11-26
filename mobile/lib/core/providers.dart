/// Dependency wiring (Riverpod, D-090). Bootstrap overrides [appConfigProvider] and
/// [httpClientProvider]; tests override whatever they need.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:http/http.dart' as http;

import 'config/app_config.dart';
import 'files/document_picker.dart';
import 'files/file_uploader.dart';
import 'logging/app_logger.dart';
import 'media/protected_player.dart';
import 'media/protected_store.dart';
import 'network/api_client.dart';
import 'network/connectivity.dart';
import 'security/account_snapshot.dart';
import 'security/device_enrolment.dart';
import 'security/device_key.dart';
import 'security/integrity.dart';
import 'security/platform_security.dart';
import 'security/secure_store.dart';
import 'security/token_store.dart';

final appConfigProvider = Provider<AppConfig>(
  (ref) => throw StateError('appConfigProvider must be overridden at bootstrap.'),
);

final httpClientProvider = Provider<http.Client>(
  (ref) => throw StateError('httpClientProvider must be overridden at bootstrap.'),
);

final loggerProvider = Provider<AppLogger>((ref) => AppLogger());

final secureStoreProvider = Provider<SecureKeyValueStore>((ref) => KeystoreSecureStore());

final tokenStoreProvider = Provider<TokenStore>((ref) => TokenStore(ref.watch(secureStoreProvider)));

/// The protected store of delivered purchases (D-099).
final protectedMediaStoreProvider = Provider<ProtectedMediaStore>((ref) => ProtectedMediaStore());

final protectedPlayerFactoryProvider = Provider<ProtectedPlayerFactory>((ref) => const NativeProtectedPlayerFactory());

/// D-155: the Customer Care tutorial videos, streamed from their short-lived links.
final streamPlayerFactoryProvider = Provider<StreamPlayerFactory>((ref) => const NativeStreamPlayerFactory());

/// The last confirmed account, for the offline library at start (D-099).
final accountSnapshotProvider = Provider<AccountSnapshot>((ref) => AccountSnapshot(ref.watch(secureStoreProvider)));

/// A session end (logout, revoked, ended) removes the tokens, the last account, every
/// delivered item and the store's Keystore key (D-099).
final sessionCleanupProvider = Provider<SessionCleanup>(
  (ref) => SessionCleanup(
    tokens: ref.watch(tokenStoreProvider),
    caches: [ref.watch(accountSnapshotProvider), ref.watch(protectedMediaStoreProvider)],
  ),
);

final integrityProvider = Provider<IntegrityProvider>(
  (ref) => integrityProviderFor(ref.watch(appConfigProvider), logger: ref.watch(loggerProvider)),
);

/// The hardware-backed device key and its proof of possession (D-139).
final deviceKeySignerProvider = Provider<DeviceKeySigner>((ref) => const PlatformDeviceKey());

final deviceProofProvider = Provider<DeviceProof>((ref) => DeviceProof(ref.watch(deviceKeySignerProvider)));

/// The installation ID (owned by the auth feature); bootstrap points it at the real store.
final installationIdReaderProvider = Provider<Future<String> Function()>(
  (ref) => throw StateError('installationIdReaderProvider must be overridden at bootstrap.'),
);

/// Enrolment runs on demand: the API client calls it when the server asks for a device key.
final Provider<DeviceEnrolment> deviceEnrolmentProvider = Provider<DeviceEnrolment>(
  (ref) => DeviceEnrolment(
    api: ref.watch(apiClientProvider),
    signer: ref.watch(deviceKeySignerProvider),
    installationId: ref.watch(installationIdReaderProvider),
    logger: ref.watch(loggerProvider),
  ),
);

/// The session side of the API client (refresh after an expired access token, end of
/// session). Bootstrap points it at the auth feature's session manager.
final sessionGuardProvider = Provider<SessionGuard?>((ref) => null);

final platformSecurityProvider = Provider<PlatformSecurity>((ref) => PlatformSecurity());

final Provider<ApiClient> apiClientProvider = Provider<ApiClient>(
  (ref) => ApiClient(
    httpClient: ref.watch(httpClientProvider),
    config: ref.watch(appConfigProvider),
    tokens: ref.watch(tokenStoreProvider),
    integrity: ref.watch(integrityProvider),
    reachability: ref.watch(connectivityProvider.notifier),
    logger: ref.watch(loggerProvider),
    sessionGuard: () => ref.read(sessionGuardProvider),
    deviceProof: ref.watch(deviceProofProvider),
    enrol: () async {
      await ref.read(deviceEnrolmentProvider).enrol();
    },
  ),
);

/// The system document picker for uploads (SELL); tests override it.
final documentPickerProvider = Provider<DocumentPicker>((ref) => PlatformDocumentPicker());

/// Signed-URL uploads through the app's own HTTP client.
final fileUploaderProvider = Provider<FileUploader>(
  (ref) => FileUploader(
    httpClient: ref.watch(httpClientProvider),
    config: ref.watch(appConfigProvider),
    logger: ref.watch(loggerProvider),
  ),
);
