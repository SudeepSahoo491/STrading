import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:strading/core/config/app_config.dart';
import 'package:strading/core/files/document_picker.dart';
import 'package:strading/core/files/file_uploader.dart';
import 'package:strading/core/logging/app_logger.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';

/// SELL response bodies shaped exactly like the consumer contract (backend/openapi/api-v1.json).
const String productS = 'PRD-SSSSSSSSSSSS';
const String listingS = 'LST-SSSSSSSSSSSS';
const String uploadS = 'UPL-SSSSSSSSSSSS';
const String bankId = 'DST-BBBBBBBBBBBB';
const String upiId = 'DST-UUUUUUUUUUUU';
const String signedUrl = 'http://127.0.0.1:4443/strading-local-quarantine/q/abc?X-Goog-Signature=deadbeef';

const String originalText =
    'I confirm that I created this product myself and that I hold all rights needed to sell it on STrading.';
const String licensedText =
    'I confirm that I hold a licence that explicitly allows me to resell, redistribute or transfer this product.';

Map<String, Object?> version({String status = 'PROCESSING', String? reason, int no = 1}) => {
  'version_id': 'VER-SSSSSSSSSSS$no',
  'version_no': no,
  'status': status,
  'rejection_reason': reason,
  'preview_url': null,
  'created_at': '2026-10-11T10:00:00Z',
  'processed_at': status == 'PROCESSING' ? null : '2026-10-11T10:00:05Z',
};

Map<String, Object?> product({
  String status = 'DRAFT',
  String moderation = 'NOT_SUBMITTED',
  Map<String, Object?>? current,
  String type = 'PHOTO',
  String title = 'Backwaters at dawn',
}) => {
  'product_id': productS,
  'product_type': type,
  'category': type,
  'title': title,
  'description': 'Kerala backwaters before sunrise.',
  'tags': ['kerala', 'dawn'],
  'status': status,
  'moderation_status': moderation,
  'current_version': current,
  'versions': [?current],
  'created_at': '2026-10-11T09:59:00Z',
  'updated_at': '2026-10-11T10:00:00Z',
};

Map<String, Object?> productSummary({
  String id = productS,
  String status = 'DRAFT',
  String moderation = 'NOT_SUBMITTED',
  String title = 'Backwaters at dawn',
  bool canDelete = false,
}) => {
  'product_id': id,
  'product_type': 'PHOTO',
  'title': title,
  'status': status,
  'moderation_status': moderation,
  'current_version_status': 'READY',
  'created_at': '2026-10-11T09:59:00Z',
  'can_delete': canDelete,
};

Map<String, Object?> rights({String origin = 'UNKNOWN', List<Map<String, Object?>> evidence = const []}) => {
  'product_id': productS,
  'origin_type': origin,
  'verification_status': 'PENDING',
  'evidence_status': evidence.isEmpty ? 'NONE' : 'SUBMITTED',
  'declaration': origin == 'UNKNOWN'
      ? null
      : {'origin_type': origin, 'policy_version': 1, 'recorded_at': '2026-10-11T10:01:00Z'},
  'claims': <String, Object?>{},
  'accepted': <String, Object?>{},
  'evidence': evidence,
};

Map<String, Object?> evidenceItem({String status = 'PENDING'}) => {
  'evidence_id': 'EVD-SSSSSSSSSSSS',
  'evidence_type': 'LICENCE_DOCUMENT',
  'status': status,
  'review_status': 'PENDING',
  'rejection_reason': null,
  'supersedes_evidence_id': null,
  'version_no': 1,
  'created_at': '2026-10-11T10:02:00Z',
};

Map<String, Object?> policy({int version = 1}) => {
  'version': version,
  'texts': {'ORIGINAL_CREATION': originalText, 'LICENSED_RESALE': licensedText},
};

Map<String, Object?> ticket({String id = uploadS}) => {
  'upload_id': id,
  'method': 'PUT',
  'signed_put_url': signedUrl,
  'required_headers': {'Content-Type': 'image/png', 'x-goog-content-length-range': '0,2048'},
  'expires_at': '2026-10-11T12:30:00Z',
};

Map<String, Object?> limit({int max = 0, String maxDisplay = '₹0', bool? within}) => {
  'max_allowed': money(max, maxDisplay),
  'min_allowed': money(10100, '₹101'),
  'within_limit': within,
  'explanation': 'You can currently list this product up to $maxDisplay.',
};

Map<String, Object?> sellerListing({
  String status = 'DRAFT',
  int price = 150000,
  String display = '₹1,500',
  String? displayTitle,
}) => {
  'listing_id': listingS,
  'listing_type': 'ORIGINAL',
  'status': status,
  'product_id': productS,
  'version_id': 'VER-SSSSSSSSSSS1',
  'source_license_id': null,
  'licence': licence(),
  'title': displayTitle ?? 'Backwaters at dawn',
  'description': 'Kerala backwaters before sunrise.',
  'display_title': displayTitle,
  'display_description': null,
  'price': money(price, display),
  'max_allowed_at_publish': null,
  'controls': <Object?>[],
  'available_to_buyers': status == 'PUBLISHED',
  'created_at': '2026-10-11T10:10:00Z',
  'published_at': status == 'PUBLISHED' ? '2026-10-11T10:20:00Z' : null,
  'sold_at': status == 'SOLD' ? '2026-10-11T11:00:00Z' : null,
  'cancelled_at': status == 'CANCELLED' ? '2026-10-11T11:00:00Z' : null,
};

Map<String, Object?> sellerListingSummary({
  String id = listingS,
  String status = 'DRAFT',
  String title = 'Backwaters',
}) => {
  'listing_id': id,
  'listing_type': 'ORIGINAL',
  'status': status,
  'product_id': productS,
  'title': title,
  'price': money(150000, '₹1,500'),
  'created_at': '2026-10-11T10:10:00Z',
};

Map<String, Object?> bank({String status = 'ACTIVE'}) => {
  'destination_id': bankId,
  'type': 'BANK',
  'status': status,
  'beneficiary_name': 'Asha Nair',
  'account_last4': '4321',
  'ifsc': 'HDFC0001234',
  'upi_vpa_masked': null,
  'qr_status': null,
  'usable': status == 'ACTIVE',
  'created_at': '2026-10-11T09:00:00Z',
};

Map<String, Object?> upi({String status = 'ACTIVE'}) => {
  'destination_id': upiId,
  'type': 'UPI',
  'status': status,
  'beneficiary_name': null,
  'account_last4': null,
  'ifsc': null,
  'upi_vpa_masked': 'as***@okaxis',
  'qr_status': null,
  'usable': status == 'ACTIVE',
  'created_at': '2026-10-11T09:05:00Z',
};

Map<String, Object?> destinations(List<Map<String, Object?>> items, {int max = 5}) => {
  'items': items,
  'max_destinations': max,
};

/// The JSON body of a recorded request.
Map<String, Object?> bodyOf(http.Request request) => jsonDecode(request.body) as Map<String, Object?>;

/// A SELL-ready account on top of HOME and BUY.
void sellMarket(
  FakeBackend backend, {
  Map<String, Object?>? account,
  List<Map<String, Object?>> dests = const [],
  List<Map<String, Object?>> listings = const [],
  List<Map<String, Object?>> products = const [],
}) {
  marketplace(backend, account: account);
  backend.on('/v1/payment-destinations', (_) => ok(destinations(dests)));
  backend.reset('/v1/listings/my', (_) => ok(page(listings)));
  backend.on('/v1/me/products', (_) => ok(page(products)));
  backend.on('/v1/rights-declarations/current', (_) => ok(policy()));
}

/// The system picker, scripted: each call returns the next file (or null to cancel).
class FakeDocumentPicker implements DocumentPicker {
  final List<Object?> results = [];
  final List<PickedFile> discarded = [];
  final List<List<String>> asked = [];

  @override
  Future<PickedFile?> pick({required List<String> mimeTypes, required int maxBytes}) async {
    asked.add(mimeTypes);
    final next = results.isEmpty ? null : results.removeAt(0);
    if (next is DocumentPickFailure) throw next;
    return next as PickedFile?;
  }

  @override
  Future<void> discard(PickedFile file) async => discarded.add(file);
}

const PickedFile photoFile = PickedFile(
  path: '/data/user/0/com.strading.app/cache/picked/x',
  name: 'backwaters.png',
  sizeBytes: 2048,
  contentType: 'image/png',
);

/// Records PUTs instead of reading a real file (widget tests run on a fake clock).
class FakeUploader extends FileUploader {
  FakeUploader()
    : super(
        httpClient: http.Client(),
        config: AppConfig.create(environment: 'local', apiBaseUrl: 'http://10.0.2.2:8000'),
        logger: AppLogger(enabled: false),
      );

  final List<UploadTicket> puts = [];
  final List<UploadFailureKind?> outcomes = [];

  @override
  Future<void> put(
    UploadTicket ticket,
    PickedFile file, {
    void Function(double fraction)? onProgress,
    UploadCancellation? cancellation,
  }) async {
    puts.add(ticket);
    final outcome = outcomes.isEmpty ? null : outcomes.removeAt(0);
    if (outcome != null) throw UploadFailure(outcome);
    onProgress?.call(0.5);
    onProgress?.call(1);
  }
}
