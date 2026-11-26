/// SELL requests (UI_SPEC §7; screen spec §6). Every product, listing and destination
/// mutation carries an `Idempotency-Key` (the backend requires one; D-041): the caller
/// passes one [IdempotentAction] per user action and the same key again when the user
/// retries it. Destination changes and QR uploads also carry the integrity token and
/// may answer `STEP_UP_REQUIRED` (§48). Nothing here computes a price limit, a status
/// or an eligibility: the server answers and the app shows the answer.
library;

import '../../../core/files/file_uploader.dart';
import '../../../core/network/api_client.dart';
import '../../../core/network/api_paths.dart';
import '../../../core/network/idempotency.dart';
import '../../../core/network/json_fields.dart';
import '../../shared/loading.dart';
import 'sell_models.dart';

/// Upload purposes of `UploadIn.purpose`.
enum UploadPurpose {
  productFile('PRODUCT_FILE'),
  rightsEvidence('RIGHTS_EVIDENCE');

  const UploadPurpose(this.code);

  final String code;
}

class SellRepository {
  SellRepository(this._api);

  final ApiClient _api;

  static const int pageSize = 20;

  // ---- products -------------------------------------------------------------------
  Future<SellerProduct> createProduct({
    required String productType,
    required String title,
    required String description,
    required List<String> tags,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.products,
      body: {'product_type': productType, 'title': title, 'description': description, 'tags': tags},
      action: action,
    );
    return SellerProduct.fromJson(response.data);
  }

  Future<SellerProduct> product(String productId) async =>
      SellerProduct.fromJson((await _api.get(ApiPaths.product(productId))).data);

  Future<PageOf<ProductSummary, Null>> myProducts(String? cursor) async {
    final response = await _api.get(
      ApiPaths.myProducts,
      query: {'limit': '$pageSize', if (cursor != null) 'cursor': cursor},
    );
    final json = response.object;
    return PageOf(
      items: [for (final item in json.list('items')) ProductSummary.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
    );
  }

  /// A signed PUT for a product file or rights evidence (`POST /v1/uploads`).
  Future<UploadTicket> uploadTicket({
    required String productId,
    required UploadPurpose purpose,
    required String fileName,
    required String contentType,
    required int sizeBytes,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.uploads,
      body: {
        'purpose': purpose.code,
        'product_id': productId,
        'file_name': fileName,
        'content_type': contentType,
        'size_bytes': sizeBytes,
      },
      action: action,
    );
    return UploadTicket.fromJson(response.data);
  }

  /// Claims an uploaded file as the product's new version; processing starts.
  Future<ProductVersion> addVersion({
    required String productId,
    required String uploadId,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.versions(productId),
      body: {'upload_id': uploadId},
      action: action,
    );
    return ProductVersion.fromJson(response.data);
  }

  Future<DeclarationPolicy> declarationPolicy() async =>
      DeclarationPolicy.fromJson((await _api.get(ApiPaths.declarationPolicy)).data);

  Future<ProductRights> rights(String productId) async =>
      ProductRights.fromJson((await _api.get(ApiPaths.rights(productId))).data);

  Future<ProductRights> declare({
    required String productId,
    required RightsOrigin origin,
    required int declarationVersion,
    LicensedResaleClaims? claims,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.declaration(productId),
      body: {
        'origin_type': origin.code,
        'declaration_version': declarationVersion,
        if (claims != null) 'licensed_resale': claims.toJson(),
      },
      action: action,
    );
    return ProductRights.fromJson(response.data);
  }

  Future<RightsEvidence> addEvidence({
    required String productId,
    required String uploadId,
    required EvidenceType type,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.evidence(productId),
      body: {'upload_id': uploadId, 'evidence_type': type.code},
      action: action,
    );
    return RightsEvidence.fromJson(response.data);
  }

  Future<SellerProduct> submit(String productId, {required IdempotentAction action}) async =>
      SellerProduct.fromJson((await _api.send('POST', ApiPaths.submit(productId), action: action)).data);

  /// Deletes a product with no open listing (D-156): it leaves My products and its file
  /// leaves STrading once nothing needs it; buyers keep what they bought.
  Future<void> deleteProduct(String productId, {required IdempotentAction action}) async {
    await _api.send('POST', ApiPaths.deleteProduct(productId), action: action);
  }

  // ---- listings -------------------------------------------------------------------
  /// The server's limit for a listing, with [pricePaise] when the seller has typed one
  /// (`POST /v1/listings/resale-preview`; it changes nothing, so no idempotency key).
  /// An ORIGINAL listing names its product, a RESALE listing its source licence.
  Future<ListingLimit> listingLimit(ListingSubject subject, {int? pricePaise}) async {
    final response = await _api.send(
      'POST',
      ApiPaths.listingLimit,
      body: {...subject.toJson(), 'price_paise': ?pricePaise},
    );
    return ListingLimit.fromJson(response.data);
  }

  /// A resale carries no licence type: the buyer receives the type of the seller's licence.
  Future<SellerListing> createListing({
    required ListingSubject subject,
    required OfferedLicence? licence,
    required int pricePaise,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.listings,
      body: {...subject.toJson(), 'licence_type_code': ?licence?.code, 'price_paise': pricePaise},
      action: action,
    );
    return SellerListing.fromJson(response.data);
  }

  Future<SellerListing> listing(String listingId) async =>
      SellerListing.fromJson((await _api.get(ApiPaths.listing(listingId))).data);

  Future<PageOf<SellerListingSummary, Null>> myListings(String? cursor) async {
    final response = await _api.get(
      ApiPaths.myListings,
      query: {'limit': '$pageSize', if (cursor != null) 'cursor': cursor},
    );
    final json = response.object;
    return PageOf(
      items: [for (final item in json.list('items')) SellerListingSummary.fromJson(item)],
      nextCursor: json.optStr('next_cursor'),
    );
  }

  /// `PATCH /v1/listings/{id}`: the display title and description (any editable state)
  /// and the price (drafts only). Only the fields passed are sent.
  Future<SellerListing> updateListing(
    String listingId, {
    String? displayTitle,
    String? displayDescription,
    int? pricePaise,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'PATCH',
      ApiPaths.listing(listingId),
      body: {'display_title': ?displayTitle, 'display_description': ?displayDescription, 'price_paise': ?pricePaise},
      action: action,
    );
    return SellerListing.fromJson(response.data);
  }

  Future<SellerListing> publish(String listingId, {required IdempotentAction action}) async =>
      SellerListing.fromJson((await _api.send('POST', ApiPaths.publish(listingId), action: action)).data);

  Future<SellerListing> cancel(String listingId, {required IdempotentAction action}) async =>
      SellerListing.fromJson((await _api.send('POST', ApiPaths.cancel(listingId), action: action)).data);

  /// The saved destinations this listing offers, in order of preference. Returns the
  /// destination IDs the server recorded.
  Future<List<String>> setListingDestinations(
    String listingId,
    List<String> destinationIds, {
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'PUT',
      ApiPaths.destinationsOf(listingId),
      body: {'destination_ids': destinationIds},
      action: action,
    );
    return [for (final id in response.object.list('destination_ids')) id is String ? id : malformedResponse()];
  }

  // ---- payment destinations -------------------------------------------------------
  Future<DestinationList> destinations() async =>
      DestinationList.fromJson((await _api.get(ApiPaths.paymentDestinations)).data);

  /// A signed PUT for a UPI QR image (scanned before the destination can be used).
  Future<UploadTicket> qrUploadTicket({
    required String fileName,
    required String contentType,
    required int sizeBytes,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.destinationQrUploads,
      body: {'file_name': fileName, 'content_type': contentType, 'size_bytes': sizeBytes},
      integrity: true,
      action: action,
    );
    return UploadTicket.fromJson(response.data);
  }

  /// Saves a destination (step-up required, §48). The body carries exactly the fields
  /// of its type; the server validates and masks them.
  Future<PaymentDestination> createDestination(DestinationDraft draft, {required IdempotentAction action}) async {
    final response = await _api.send(
      'POST',
      ApiPaths.paymentDestinations,
      body: draft.toJson(),
      integrity: true,
      action: action,
    );
    return PaymentDestination.fromJson(response.data);
  }

  Future<PaymentDestination> removeDestination(String destinationId, {required IdempotentAction action}) async =>
      PaymentDestination.fromJson(
        (await _api.send('DELETE', ApiPaths.destination(destinationId), integrity: true, action: action)).data,
      );

  /// Sets or removes the seller's own name for a destination (D-155); nothing else changes.
  Future<PaymentDestination> renameDestination(
    String destinationId,
    String? label, {
    required IdempotentAction action,
  }) async => PaymentDestination.fromJson(
    (await _api.send(
      'PATCH',
      ApiPaths.destination(destinationId),
      body: {'label': label},
      integrity: true,
      action: action,
    )).data,
  );

  Future<PaymentDestination> reactivateDestination(String destinationId, {required IdempotentAction action}) async =>
      PaymentDestination.fromJson(
        (await _api.send('POST', ApiPaths.reactivate(destinationId), integrity: true, action: action)).data,
      );
}

/// What a listing limit is asked for.
class ListingSubject {
  const ListingSubject.original(String this.productId) : listingType = 'ORIGINAL', sourceLicenseId = null;

  const ListingSubject.resale(String this.sourceLicenseId) : listingType = 'RESALE', productId = null;

  /// The subject of an existing listing.
  factory ListingSubject.of(SellerListing listing) {
    final licence = listing.sourceLicenseId;
    return listing.listingType == 'RESALE' && licence != null
        ? ListingSubject.resale(licence)
        : ListingSubject.original(listing.productId);
  }

  final String listingType;
  final String? productId;
  final String? sourceLicenseId;

  Map<String, Object?> toJson() => {
    'listing_type': listingType,
    'product_id': ?productId,
    'source_license_id': ?sourceLicenseId,
  };
}

/// What the seller typed for a new destination. Held in memory only while the form is
/// open; never stored, logged or printed.
sealed class DestinationDraft {
  const DestinationDraft({this.label});

  /// The seller's own name for the destination ("PhonePe QR"), D-155; optional.
  final String? label;

  Map<String, Object?> toJson();

  @override
  String toString() => 'DestinationDraft([redacted])';
}

class BankDestinationDraft extends DestinationDraft {
  const BankDestinationDraft({
    required this.beneficiaryName,
    required this.accountNumber,
    required this.ifsc,
    super.label,
  });

  final String beneficiaryName;
  final String accountNumber;
  final String ifsc;

  @override
  Map<String, Object?> toJson() => {
    'type': 'BANK',
    'beneficiary_name': beneficiaryName,
    'account_number': accountNumber,
    'ifsc': ifsc,
    'label': ?label,
  };
}

class UpiDestinationDraft extends DestinationDraft {
  const UpiDestinationDraft({required this.upiId, super.label});

  final String upiId;

  @override
  Map<String, Object?> toJson() => {'type': 'UPI', 'upi_vpa': upiId, 'label': ?label};
}

class QrDestinationDraft extends DestinationDraft {
  const QrDestinationDraft({required this.qrUploadId, this.upiId, super.label});

  final String qrUploadId;
  final String? upiId;

  @override
  Map<String, Object?> toJson() => {'type': 'QR', 'qr_upload_id': qrUploadId, 'upi_vpa': ?upiId, 'label': ?label};
}
