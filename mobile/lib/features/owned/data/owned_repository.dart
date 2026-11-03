/// Owned Things calls (D-071 as amended by D-099). Reads, the one-time delivery session, the
/// delivered bytes (ranged reads through the app's own API client, so the token, refresh,
/// timeouts, offline detection and pinning all apply), the delivery receipt, the access sync,
/// the licence and the online-only certificate. Nothing here writes a file: bytes go straight
/// into the protected store (`owned_delivery.dart`).
library;

import 'dart:typed_data';

import '../../../core/network/api_client.dart';
import '../../../core/network/api_paths.dart';
import '../../../core/network/json_fields.dart';
import '../../shared/loading.dart';
import 'owned_models.dart';

class OwnedRepository {
  OwnedRepository(this._api);

  final ApiClient _api;

  static const int pageSize = 20;

  Future<PageOf<OwnedItem, OwnedPageMeta>> items(String? cursor) async {
    final json = (await _api.get(ApiPaths.ownedItems, query: {'limit': '$pageSize', 'cursor': ?cursor})).object;
    return PageOf(
      items: [for (final item in json.list('items')) OwnedItem.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
      meta: OwnedPageMeta(policy: ViewerPolicy.fromJson(json['viewer'])),
    );
  }

  Future<OwnedItem> item(String licenceId) async =>
      OwnedItem.fromJson((await _api.get(ApiPaths.owned(licenceId))).data);

  /// The one-time delivery session; the server re-checks licence, account and product.
  Future<ContentSession> openSession(String licenceId) async =>
      ContentSession.fromJson((await _api.send('POST', ApiPaths.openSession(licenceId))).data);

  /// Bytes `start..end` (inclusive) of one delivered file.
  Future<Uint8List> fileRange(ContentFile file, int start, int end) =>
      _api.getBytes(ApiPaths.contentFileUrl(file.url), range: (start, end));

  /// Confirms the delivery after every file was verified and committed; repeating it changes
  /// nothing on the server.
  Future<OwnedItem> confirmDelivery(String licenceId, String sessionId, List<ContentFile> files) async {
    final response = await _api.send(
      'POST',
      ApiPaths.deliveryReceipt(licenceId),
      body: {
        'session_id': sessionId,
        'files': [
          for (final f in files) {'index': f.index, 'sha256': f.sha256},
        ],
      },
    );
    return OwnedItem.fromJson(response.data);
  }

  Future<SyncAccess> sync(String licenceId) async =>
      SyncAccess.fromJson((await _api.send('POST', ApiPaths.syncAccess(licenceId))).data);

  Future<LicenceDetail> licence(String licenceId) async =>
      LicenceDetail.fromJson((await _api.get(ApiPaths.licence(licenceId))).data);

  /// The certificate PDF, rendered by the server on request: a short-lived grant, then the
  /// document. Online only; never stored.
  Future<Uint8List> certificate(String licenceId) async {
    final grant = (await _api.get(ApiPaths.certificate(licenceId))).object;
    return _api.getBytes(ApiPaths.certificateDocumentUrl(grant.str('certificate_url')));
  }
}
