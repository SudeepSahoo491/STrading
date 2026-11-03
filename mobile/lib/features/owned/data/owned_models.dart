/// Response shapes for Owned Things (`/v1/owned-items*`, `/v1/licenses*`; D-071 as amended by
/// D-099). Every value is the server's: ownership, licence and access status, delivery status,
/// the files and their recorded SHA-256, and the licence's resale permission. A local copy
/// never makes an item owned; the list comes from the server, or offline from the sealed record
/// of the last list the server returned.
library;

import 'dart:convert';

import '../../../core/network/json_fields.dart';

T _enum<T>(List<T> values, String Function(T) code, String value) =>
    values.firstWhere((v) => code(v) == value, orElse: malformedResponse);

enum AccessStatus {
  active('ACTIVE'),
  revoked('REVOKED'),
  suspended('SUSPENDED'),
  transferred('TRANSFERRED');

  const AccessStatus(this.code);

  final String code;

  static AccessStatus of(String value) => _enum(values, (s) => s.code, value);
}

enum LicenceStatus {
  active('ACTIVE'),
  transferred('TRANSFERRED'),
  revoked('REVOKED'),
  suspended('SUSPENDED'),
  expired('EXPIRED');

  const LicenceStatus(this.code);

  final String code;

  static LicenceStatus of(String value) => _enum(values, (s) => s.code, value);
}

enum DeliveryStatus {
  pending('PENDING'),
  delivered('DELIVERED');

  const DeliveryStatus(this.code);

  final String code;

  static DeliveryStatus of(String value) => _enum(values, (s) => s.code, value);
}

/// `OwnedItemOut`.
class OwnedItem {
  const OwnedItem({
    required this.licenceId,
    required this.productId,
    required this.title,
    required this.productType,
    required this.accessStatus,
    required this.licenceStatus,
    required this.acquiredAt,
    required this.canOpen,
    required this.deliveryStatus,
  });

  factory OwnedItem.fromJson(Object? value) {
    final json = asJsonObject(value);
    return OwnedItem(
      licenceId: json.str('license_id'),
      productId: json.str('product_id'),
      title: json.str('title'),
      productType: json.str('product_type'),
      accessStatus: AccessStatus.of(json.str('access_status')),
      licenceStatus: LicenceStatus.of(json.str('licence_status')),
      acquiredAt: json.time('acquired_at'),
      canOpen: json.flag('can_open'),
      deliveryStatus: DeliveryStatus.of(json.str('delivery_status')),
    );
  }

  /// From the sealed offline record (written by [toCache] from a server answer).
  factory OwnedItem.fromCache(Map<String, Object?> json) => OwnedItem(
    licenceId: json.str('license_id'),
    productId: json.str('product_id'),
    title: json.str('title'),
    productType: json.str('product_type'),
    accessStatus: AccessStatus.of(json.str('access_status')),
    licenceStatus: LicenceStatus.of(json.str('licence_status')),
    acquiredAt: json.time('acquired_at'),
    canOpen: json.flag('can_open'),
    deliveryStatus: DeliveryStatus.of(json.str('delivery_status')),
  );

  final String licenceId;
  final String productId;
  final String title;
  final String productType;
  final AccessStatus accessStatus;
  final LicenceStatus licenceStatus;
  final DateTime acquiredAt;

  /// The server's verdict that the item may be delivered and opened now.
  final bool canOpen;
  final DeliveryStatus deliveryStatus;

  bool get active => accessStatus == AccessStatus.active && licenceStatus == LicenceStatus.active;

  Map<String, Object?> toCache() => {
    'license_id': licenceId,
    'product_id': productId,
    'title': title,
    'product_type': productType,
    'access_status': accessStatus.code,
    'licence_status': licenceStatus.code,
    'acquired_at': acquiredAt.toUtc().toIso8601String(),
    'can_open': canOpen,
    'delivery_status': deliveryStatus.code,
  };
}

/// `ViewerPolicyOut`: the server's fixed rules for the app (D-099).
class ViewerPolicy {
  const ViewerPolicy({required this.offlineViewingAllowed});

  factory ViewerPolicy.fromJson(Object? value) {
    final json = asJsonObject(value);
    // Everything that would open a route out of the app must stay off.
    for (final key in const [
      'screenshots_allowed',
      'screen_recording_allowed',
      'download_allowed',
      'share_allowed',
      'export_allowed',
      'open_with_allowed',
    ]) {
      if (json[key] != false) malformedResponse();
    }
    return ViewerPolicy(offlineViewingAllowed: json.flag('offline_viewing_allowed'));
  }

  /// The server allows a delivered copy to open from the app's store without a server call.
  final bool offlineViewingAllowed;
}

class OwnedPageMeta {
  const OwnedPageMeta({required this.policy});

  final ViewerPolicy policy;
}

/// One file of a delivery session (`ContentFileOut`).
class ContentFile {
  const ContentFile({
    required this.index,
    required this.mimeType,
    required this.size,
    required this.sha256,
    required this.url,
  });

  factory ContentFile.fromJson(Object? value) {
    final json = asJsonObject(value);
    final sha256 = json.str('sha256');
    if (!RegExp(r'^[0-9a-f]{64}$').hasMatch(sha256)) malformedResponse();
    final size = json.optInt('size_bytes');
    if (size == null || size < 0) malformedResponse(); // a delivery needs the exact length
    return ContentFile(
      index: json.integer('index'),
      mimeType: json.str('mime_type'),
      size: size,
      sha256: sha256,
      url: json.str('content_url'),
    );
  }

  final int index;
  final String mimeType;
  final int size;
  final String sha256;

  /// The server's `/v1/content-sessions/{id}/files/{index}` path (validated before use).
  final String url;
}

/// `ContentSessionOut`: one short-lived delivery session.
class ContentSession {
  const ContentSession({
    required this.sessionId,
    required this.licenceId,
    required this.expiresAt,
    required this.files,
  });

  factory ContentSession.fromJson(Object? value) {
    final json = asJsonObject(value);
    final files = [for (final f in json.list('files')) ContentFile.fromJson(f)];
    if (files.isEmpty) malformedResponse();
    return ContentSession(
      sessionId: json.str('session_id'),
      licenceId: json.str('license_id'),
      expiresAt: json.time('expires_at'),
      files: files,
    );
  }

  final String sessionId;
  final String licenceId;
  final DateTime expiresAt;
  final List<ContentFile> files;

  int get totalBytes => files.fold(0, (sum, f) => sum + f.size);
}

/// `SyncAccessOut`.
class SyncAccess {
  const SyncAccess({required this.accessStatus, required this.licenceStatus, required this.purgeRequired});

  factory SyncAccess.fromJson(Object? value) {
    final json = asJsonObject(value);
    return SyncAccess(
      accessStatus: AccessStatus.of(json.str('access_status')),
      licenceStatus: LicenceStatus.of(json.str('licence_status')),
      purgeRequired: json.flag('purge_required'),
    );
  }

  final AccessStatus accessStatus;
  final LicenceStatus licenceStatus;

  /// The server says the local copy must go (revoked, suspended or transferred).
  final bool purgeRequired;
}

/// `LicenceOut`: the licence record; resale is the server's permission, never assumed.
class LicenceDetail {
  const LicenceDetail({
    required this.licenceId,
    required this.licenceTypeCode,
    required this.status,
    required this.issuedAt,
    required this.resaleAllowed,
    required this.transferAllowed,
    required this.resaleEligible,
    required this.activeListingId,
    required this.productVersionNo,
  });

  factory LicenceDetail.fromJson(Object? value) {
    final json = asJsonObject(value);
    return LicenceDetail(
      licenceId: json.str('license_id'),
      licenceTypeCode: json.str('licence_type_code'),
      status: LicenceStatus.of(json.str('status')),
      issuedAt: json.time('issued_at'),
      resaleAllowed: json.flag('resale_allowed'),
      transferAllowed: json.flag('transfer_allowed'),
      resaleEligible: json.flag('resale_eligible'),
      activeListingId: json.optStr('active_listing_id'),
      productVersionNo: json.integer('product_version_no'),
    );
  }

  final String licenceId;
  final String licenceTypeCode;
  final LicenceStatus status;
  final DateTime issuedAt;
  final bool resaleAllowed;
  final bool transferAllowed;

  /// The server's answer for "Sell this item" now (UI_SPEC §7).
  final bool resaleEligible;

  /// The listing already open on this licence.
  final String? activeListingId;
  final int productVersionNo;
}

/// The sealed offline library record: the items of the last server list.
String encodeLibrary(List<OwnedItem> items) => jsonEncode([for (final i in items) i.toCache()]);

List<OwnedItem> decodeLibrary(String json) {
  final decoded = jsonDecode(json);
  if (decoded is! List<Object?>) malformedResponse();
  return [for (final item in decoded) OwnedItem.fromCache(asJsonObject(item))];
}
