/// The one-time delivery of a purchased item into the protected store (owner decision D-099).
///
/// 1. The server opens a delivery session only for an owned, active item it has not yet
///    delivered (it re-checks licence, account and product).
/// 2. Each file arrives in ranged reads through the app's API client and goes straight into the
///    native store, which encrypts it chunk by chunk; nothing is written in plaintext.
/// 3. The store checks every file's length and SHA-256 against the server's record; any
///    mismatch, interruption or crash discards the partial copy and nothing is committed.
/// 4. Only a complete, verified, committed item is confirmed to the server, which then records
///    the delivery. If the confirmation cannot be sent (offline), the local copy stays and the
///    confirmation is sent again the next time the item is seen online.
library;

import 'dart:convert';
import 'dart:typed_data';

import '../../../core/media/protected_store.dart';
import '../../../core/network/api_failure.dart';
import '../data/owned_models.dart';
import '../data/owned_repository.dart';

typedef DeliveryProgress = void Function(int received, int total);

enum DeliveryFailureKind { notAvailable, alreadyDelivered, mismatch, noSpace, network, server }

class DeliveryFailure implements Exception {
  const DeliveryFailure(this.kind, [this.failure]);

  final DeliveryFailureKind kind;
  final ApiFailure? failure;

  @override
  String toString() => 'DeliveryFailure(${kind.name})';
}

class OwnedDelivery {
  OwnedDelivery({
    required OwnedRepository repository,
    required ProtectedMediaStore store,
    this.chunkBytes = 1024 * 1024,
  }) : _repo = repository,
       _store = store;

  final OwnedRepository _repo;
  final ProtectedMediaStore _store;
  final int chunkBytes;

  /// Delivers [item] for [account]; returns the server's item after the confirmation.
  Future<OwnedItem> deliver(String account, OwnedItem item, {DeliveryProgress? onProgress}) async {
    var session = await _open(item.licenceId);
    final total = session.totalBytes;
    final String writer;
    try {
      writer = await _store.begin(account: account, licence: item.licenceId, totalBytes: total);
    } on ProtectedStoreFailure catch (error) {
      throw DeliveryFailure(
        error.kind == ProtectedStoreFailureKind.noSpace ? DeliveryFailureKind.noSpace : DeliveryFailureKind.server,
      );
    }
    var received = 0;
    try {
      for (final first in session.files) {
        await _store.beginFile(
          writer,
          index: first.index,
          mimeType: first.mimeType,
          size: first.size,
          sha256: first.sha256,
        );
        var offset = 0;
        while (offset < first.size) {
          final end = (offset + chunkBytes > first.size ? first.size : offset + chunkBytes) - 1;
          final file = session.files.firstWhere((f) => f.index == first.index);
          final List<int> bytes;
          try {
            bytes = await _repo.fileRange(file, offset, end);
          } on ApiFailure catch (failure) {
            // A delivery session lives minutes: a long download continues on a fresh one.
            if (failure.code != 'ACCESS_GRANT_EXPIRED') rethrow;
            session = await _open(item.licenceId);
            continue;
          }
          if (bytes.length != end - offset + 1) throw const DeliveryFailure(DeliveryFailureKind.server);
          await _store.append(writer, bytes is Uint8List ? bytes : Uint8List.fromList(bytes));
          offset += bytes.length;
          received += bytes.length;
          onProgress?.call(received, total);
        }
        await _store.finishFile(writer);
      }
      await _store.commit(writer, {
        'title': item.title,
        'product_type': item.productType,
        'product_id': item.productId,
        'session_id': session.sessionId,
        'files': [
          for (final f in session.files) {'index': f.index, 'sha256': f.sha256},
        ],
      });
    } on ProtectedStoreFailure catch (error) {
      await _abort(writer);
      throw DeliveryFailure(switch (error.kind) {
        ProtectedStoreFailureKind.noSpace => DeliveryFailureKind.noSpace,
        ProtectedStoreFailureKind.mismatch => DeliveryFailureKind.mismatch,
        _ => DeliveryFailureKind.server,
      });
    } on ApiFailure catch (failure) {
      await _abort(writer);
      throw _classify(failure);
    } catch (_) {
      await _abort(writer);
      rethrow;
    }
    return confirm(account, item.licenceId, session.sessionId, session.files);
  }

  /// Sends (or re-sends) the confirmation of a committed local copy.
  Future<OwnedItem> confirm(String account, String licenceId, String sessionId, List<ContentFile> files) async {
    try {
      return await _repo.confirmDelivery(licenceId, sessionId, files);
    } on ApiFailure catch (failure) {
      throw _classify(failure);
    }
  }

  /// Re-sends the confirmation of a stored copy whose delivery the server has not recorded yet
  /// (the answer was lost). Uses the session and hashes recorded with the copy.
  Future<OwnedItem?> confirmStored(String account, OwnedItem item) async {
    final stored = await _store.info(account, item.licenceId);
    if (stored == null) return null;
    final meta = jsonDecode(stored.meta);
    if (meta is! Map<String, Object?> || meta['session_id'] is! String || meta['files'] is! List<Object?>) return null;
    final files = [
      for (final f in (meta['files']! as List<Object?>).whereType<Map<String, Object?>>())
        ContentFile(index: f['index']! as int, mimeType: '', size: 0, sha256: f['sha256']! as String, url: ''),
    ];
    return confirm(account, item.licenceId, meta['session_id']! as String, files);
  }

  Future<ContentSession> _open(String licenceId) async {
    try {
      return await _repo.openSession(licenceId);
    } on ApiFailure catch (failure) {
      throw _classify(failure);
    }
  }

  Future<void> _abort(String writer) async {
    try {
      await _store.abort(writer);
    } on ProtectedStoreFailure {
      // The temporary folder is removed at the next start anyway.
    }
  }

  DeliveryFailure _classify(ApiFailure failure) => DeliveryFailure(switch (failure.kind) {
    ApiFailureKind.network || ApiFailureKind.timeout => DeliveryFailureKind.network,
    ApiFailureKind.conflict when failure.message == 'This item is already on your device.' =>
      DeliveryFailureKind.alreadyDelivered,
    ApiFailureKind.conflict => DeliveryFailureKind.mismatch,
    ApiFailureKind.notFound ||
    ApiFailureKind.forbidden ||
    ApiFailureKind.accountRestricted => DeliveryFailureKind.notAvailable,
    ApiFailureKind.business when failure.code == 'LICENSE_INACTIVE' || failure.code == 'CONTENT_ACCESS_DENIED' =>
      DeliveryFailureKind.notAvailable,
    _ => DeliveryFailureKind.server,
  }, failure);
}
