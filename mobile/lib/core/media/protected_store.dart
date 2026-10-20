/// The protected media store (owner decision D-099), over the narrow native channel
/// `com.strading.app/media_store`.
///
/// Delivered purchases live only as authenticated AES-256-GCM chunks in app-private, no-backup
/// storage; the per-item data key is sealed by a non-exportable Android Keystore key and bound
/// to the account and licence. This class never sees a file path, a key or a URI: it streams
/// verified bytes in, reads a whole file back for the in-app viewers, keeps the sealed offline
/// library record, and purges everything (items, library and the key itself) when the session
/// ends. A wrong account, an altered file, a missing key or an incomplete delivery fail closed.
library;

import 'package:flutter/services.dart';

import '../security/secure_store.dart';

enum ProtectedStoreFailureKind {
  /// Not enough free storage for the delivery.
  noSpace,

  /// The received bytes do not match the server's length or SHA-256.
  mismatch,

  /// The stored item is missing, altered, belongs to another account or its key is gone.
  tampered,
  invalid,
  io,
}

class ProtectedStoreFailure implements Exception {
  const ProtectedStoreFailure(this.kind);

  final ProtectedStoreFailureKind kind;

  @override
  String toString() => 'ProtectedStoreFailure(${kind.name})';
}

/// One file of a stored item (no path, no key).
class StoredFile {
  const StoredFile({required this.index, required this.mimeType, required this.size});

  final int index;
  final String mimeType;
  final int size;
}

class StoredItem {
  const StoredItem({required this.files, required this.meta});

  final List<StoredFile> files;

  /// The JSON the delivery recorded (title, type, licence, delivery session).
  final String meta;
}

class ProtectedMediaStore implements ProtectedContentCache {
  ProtectedMediaStore({MethodChannel? channel}) : _channel = channel ?? const MethodChannel(channelName);

  static const String channelName = 'com.strading.app/media_store';

  final MethodChannel _channel;

  Future<T?> _call<T>(String method, [Map<String, Object?> arguments = const {}]) async {
    try {
      return await _channel.invokeMethod<T>(method, arguments);
    } on PlatformException catch (error) {
      throw ProtectedStoreFailure(switch (error.code) {
        'NO_SPACE' => ProtectedStoreFailureKind.noSpace,
        'MISMATCH' => ProtectedStoreFailureKind.mismatch,
        'TAMPERED' => ProtectedStoreFailureKind.tampered,
        'INVALID' => ProtectedStoreFailureKind.invalid,
        _ => ProtectedStoreFailureKind.io,
      });
    } on MissingPluginException {
      throw const ProtectedStoreFailure(ProtectedStoreFailureKind.io);
    }
  }

  // ---- delivery ---------------------------------------------------------------------

  Future<String> begin({required String account, required String licence, required int totalBytes}) async =>
      (await _call<String>('begin', {'account': account, 'licence': licence, 'totalBytes': totalBytes}))!;

  Future<void> beginFile(
    String writer, {
    required int index,
    required String mimeType,
    required int size,
    required String sha256,
  }) => _call<void>('beginFile', {'writer': writer, 'index': index, 'mime': mimeType, 'size': size, 'sha256': sha256});

  Future<void> append(String writer, Uint8List bytes) => _call<void>('append', {'writer': writer, 'bytes': bytes});

  /// Verifies the length and SHA-256 of the file just written ([ProtectedStoreFailureKind.mismatch]).
  Future<void> finishFile(String writer) => _call<void>('finishFile', {'writer': writer});

  /// Seals the manifest and makes the item available (only after every file passed).
  Future<void> commit(String writer, Map<String, Object?> meta) =>
      _call<void>('commit', {'writer': writer, 'meta': meta});

  Future<void> abort(String writer) => _call<void>('abort', {'writer': writer});

  // ---- reading ----------------------------------------------------------------------

  /// The licences, among [licences], with a complete and verified item for [account].
  Future<Set<String>> available(String account, List<String> licences) async =>
      ((await _call<List<Object?>>('available', {'account': account, 'licences': licences})) ?? const [])
          .whereType<String>()
          .toSet();

  Future<StoredItem?> info(String account, String licence) async {
    final map = await _call<Map<Object?, Object?>>('info', {'account': account, 'licence': licence});
    if (map == null) return null;
    final files = [
      for (final f in (map['files'] as List<Object?>? ?? const []).whereType<Map<Object?, Object?>>())
        StoredFile(index: f['index']! as int, mimeType: f['mime']! as String, size: (f['size']! as num).toInt()),
    ];
    return StoredItem(files: files, meta: map['meta'] as String? ?? '{}');
  }

  /// A whole file in memory for the photo, PDF and SVG viewers, authenticated chunk by chunk.
  Future<Uint8List> readAll(String account, String licence, int index) async =>
      (await _call<Uint8List>('readAll', {'account': account, 'licence': licence, 'index': index}))!;

  Future<void> delete(String account, String licence) =>
      _call<void>('delete', {'account': account, 'licence': licence});

  // ---- offline library --------------------------------------------------------------

  Future<void> saveLibrary(String account, String json) =>
      _call<void>('saveLibrary', {'account': account, 'json': json});

  Future<String?> loadLibrary(String account) => _call<String>('loadLibrary', {'account': account});

  /// Sign-out or an ended session: every item, the library and the Keystore key.
  @override
  Future<void> purgeAll() => _call<void>('purgeAll');
}
