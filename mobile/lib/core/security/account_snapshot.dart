/// The last account the backend confirmed for this device's session (owner decision D-099,
/// persistent sign-in): kept in the Keystore-backed store so that, when the server cannot be
/// reached at start, the app can open the restricted offline library for that account only. It
/// grants nothing by itself: every server feature still waits for the server to confirm the
/// session, and it is removed with the tokens when the session ends.
library;

import 'secure_store.dart';

class AccountSnapshot implements ProtectedContentCache {
  AccountSnapshot(this._store);

  static const String _key = 'session.account';

  final SecureKeyValueStore _store;

  /// The server's account JSON from the last confirmed session.
  Future<String?> load() => _store.read(_key);

  Future<void> save(String accountJson) => _store.write(_key, accountJson);

  @override
  Future<void> purgeAll() => _store.delete(_key);
}
