/// Secure storage (SECURITY_MODEL §5, §9; D-019, D-090).
///
/// Session tokens are kept only in [KeystoreSecureStore], which encrypts every value
/// with AES-GCM under a key held in the Android Keystore (flutter_secure_storage's
/// default ciphers). Nothing sensitive goes to plain preferences or files, and app
/// data is excluded from backups (AndroidManifest).
library;

import 'package:flutter_secure_storage/flutter_secure_storage.dart';

abstract interface class SecureKeyValueStore {
  Future<String?> read(String key);

  Future<void> write(String key, String value);

  Future<void> delete(String key);

  Future<void> deleteAll();
}

class KeystoreSecureStore implements SecureKeyValueStore {
  KeystoreSecureStore({FlutterSecureStorage? storage})
    : _storage =
          storage ??
          const FlutterSecureStorage(
            aOptions: AndroidOptions(
              // A Keystore key that cannot be used any more (for example after a
              // device restore) wipes the values instead of failing: the user signs
              // in again.
              resetOnError: true,
              storageNamespace: 'strading_session',
            ),
          );

  final FlutterSecureStorage _storage;

  @override
  Future<String?> read(String key) => _storage.read(key: key);

  @override
  Future<void> write(String key, String value) => _storage.write(key: key, value: value);

  @override
  Future<void> delete(String key) => _storage.delete(key: key);

  @override
  Future<void> deleteAll() => _storage.deleteAll();
}

/// A protected cache for Owned Things content (D-019, D-071): AES-GCM encrypted,
/// keys wrapped by the Android Keystore, app-private, purged on revocation and
/// logout. The implementation arrives with the Owned Things phase; the contract is
/// fixed here so session cleanup already covers it.
abstract interface class ProtectedContentCache {
  /// Removes every cached item (logout, session revoked, licence revoked).
  Future<void> purgeAll();
}
