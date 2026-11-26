/// Response shapes for SELL (`/v1/products*`, `/v1/me/products`, `/v1/uploads`,
/// `/v1/rights-declarations/current`, `/v1/listings*`, `/v1/payment-destinations*`).
/// Every value is the server's: statuses, moderation, rights verification, limits,
/// prices and destination details are displayed, never decided, by the app. A missing
/// or mistyped required field is a protocol failure.
library;

import '../../../core/network/json_fields.dart';
import '../../buy/data/buy_models.dart';
import '../../shared/value_models.dart';

/// The product types of the contract (`ProductCreateIn.product_type`). Which of them may
/// upload files is the server's upload policy (D-067); the app shows all of them until
/// the contract reports the allowed ones (D-4).
const List<String> kProductTypes = [
  'PHOTO',
  'VIDEO',
  'COURSE',
  'EBOOK',
  'PDF',
  'TEMPLATE',
  'GRAPHIC',
  'AUDIO',
  'MUSIC',
  '3D_ASSET',
  'SOFTWARE',
  'OTHER',
];

/// Limits of `ProductCreateIn` (server-checked; the app only keeps input in range).
abstract final class ProductLimits {
  static const int title = 120;
  static const int description = 5000;
  static const int tags = 10;
  static const int tag = 30;
  static const int externalText = 200;
}

/// A product file version (`VersionOut`).
class ProductVersion {
  const ProductVersion({
    required this.versionId,
    required this.versionNo,
    required this.status,
    required this.rejectionReason,
    required this.previewUrl,
  });

  factory ProductVersion.fromJson(Object? value) {
    final json = asJsonObject(value);
    return ProductVersion(
      versionId: json.str('version_id'),
      versionNo: json.integer('version_no'),
      status: json.str('status'),
      rejectionReason: json.optStr('rejection_reason'),
      previewUrl: json.optStr('preview_url'),
    );
  }

  final String versionId;
  final int versionNo;

  /// PROCESSING, READY, REJECTED or FAILED.
  final String status;
  final String? rejectionReason;

  /// A short-lived signed URL of the preview (owner's view), or null.
  final String? previewUrl;

  bool get isProcessing => status == 'PROCESSING';

  bool get isReady => status == 'READY';
}

/// The owner's product (`ProductOut`).
class SellerProduct {
  const SellerProduct({
    required this.productId,
    required this.productType,
    required this.title,
    required this.description,
    required this.tags,
    required this.status,
    required this.moderationStatus,
    required this.currentVersion,
  });

  factory SellerProduct.fromJson(Object? value) {
    final json = asJsonObject(value);
    final version = json['current_version'];
    return SellerProduct(
      productId: json.str('product_id'),
      productType: json.str('product_type'),
      title: json.str('title'),
      description: json.optStr('description') ?? '',
      tags: [for (final tag in json.list('tags')) tag is String ? tag : malformedResponse()],
      status: json.str('status'),
      moderationStatus: json.str('moderation_status'),
      currentVersion: version == null ? null : ProductVersion.fromJson(version),
    );
  }

  final String productId;
  final String productType;
  final String title;
  final String description;
  final List<String> tags;

  /// DRAFT, PENDING_MODERATION, APPROVED, REJECTED, SUSPENDED, FROZEN or REMOVED.
  final String status;

  /// NOT_SUBMITTED, PENDING, APPROVED or REJECTED.
  final String moderationStatus;
  final ProductVersion? currentVersion;

  bool get isDraft => status == 'DRAFT';

  bool get isApproved => status == 'APPROVED';
}

/// One row of `GET /v1/me/products` (`ProductSummaryOut`).
class ProductSummary {
  const ProductSummary({
    required this.productId,
    required this.productType,
    required this.title,
    required this.status,
    required this.moderationStatus,
    required this.currentVersionStatus,
    required this.createdAt,
    this.canDelete = false,
  });

  factory ProductSummary.fromJson(Object? value) {
    final json = asJsonObject(value);
    return ProductSummary(
      productId: json.str('product_id'),
      productType: json.str('product_type'),
      title: json.str('title'),
      status: json.str('status'),
      moderationStatus: json.str('moderation_status'),
      currentVersionStatus: json.optStr('current_version_status'),
      createdAt: json.time('created_at'),
      canDelete: json['can_delete'] == true,
    );
  }

  final String productId;
  final String productType;
  final String title;
  final String status;
  final String moderationStatus;
  final String? currentVersionStatus;
  final DateTime createdAt;

  /// The server's word that the seller may delete it now (no open listing; D-156).
  final bool canDelete;
}

/// The declaration texts the app must show verbatim (`DeclarationPolicyOut`, §6).
class DeclarationPolicy {
  const DeclarationPolicy({required this.version, required this.originalText, required this.licensedResaleText});

  factory DeclarationPolicy.fromJson(Object? value) {
    final json = asJsonObject(value);
    final texts = json.obj('texts');
    return DeclarationPolicy(
      version: json.integer('version'),
      originalText: texts.str('ORIGINAL_CREATION'),
      licensedResaleText: texts.str('LICENSED_RESALE'),
    );
  }

  final int version;
  final String originalText;
  final String licensedResaleText;
}

/// The two origins a seller can declare (`DeclarationIn.origin_type`).
enum RightsOrigin {
  original('ORIGINAL_CREATION', 'I created this product and control the necessary rights.'),
  licensedResale('LICENSED_RESALE', 'I acquired a licence that explicitly permits resale/redistribution/transfer.');

  const RightsOrigin(this.code, this.choice);

  final String code;

  /// The radio choice wording (UI_SPEC §7 step 5).
  final String choice;

  static RightsOrigin? of(String code) => switch (code) {
    'ORIGINAL_CREATION' => RightsOrigin.original,
    'LICENSED_RESALE' => RightsOrigin.licensedResale,
    _ => null,
  };
}

/// The seller's claims about an external licence (`LicensedResaleIn`): evidence
/// metadata only, never a platform licence (D-048 item 4).
class LicensedResaleClaims {
  const LicensedResaleClaims({
    this.rightsHolder,
    this.licenceId,
    this.licenceName,
    this.resaleAllowed,
    this.transferAllowed,
    this.expiresOn,
  });

  final String? rightsHolder;
  final String? licenceId;
  final String? licenceName;
  final bool? resaleAllowed;
  final bool? transferAllowed;

  /// `YYYY-MM-DD`, or null.
  final String? expiresOn;

  Map<String, Object?> toJson() => {
    if (rightsHolder != null) 'external_rights_holder': rightsHolder,
    if (licenceId != null) 'external_licence_id': licenceId,
    if (licenceName != null) 'external_licence_name': licenceName,
    if (resaleAllowed != null) 'claimed_resale_allowed': resaleAllowed,
    if (transferAllowed != null) 'claimed_transfer_allowed': transferAllowed,
    if (expiresOn != null) 'external_licence_expires_at': expiresOn,
  };
}

/// One piece of rights evidence (`EvidenceOut`).
class RightsEvidence {
  const RightsEvidence({
    required this.evidenceId,
    required this.evidenceType,
    required this.status,
    required this.reviewStatus,
    required this.rejectionReason,
  });

  factory RightsEvidence.fromJson(Object? value) {
    final json = asJsonObject(value);
    return RightsEvidence(
      evidenceId: json.str('evidence_id'),
      evidenceType: json.str('evidence_type'),
      status: json.str('status'),
      reviewStatus: json.str('review_status'),
      rejectionReason: json.optStr('rejection_reason'),
    );
  }

  final String evidenceId;
  final String evidenceType;

  /// The file check: PENDING, CLEAN, REJECTED or FAILED.
  final String status;

  /// Staff review: PENDING, ACCEPTED or REJECTED.
  final String reviewStatus;
  final String? rejectionReason;
}

/// The product's rights record (`RightsOut`).
class ProductRights {
  const ProductRights({
    required this.originType,
    required this.verificationStatus,
    required this.evidenceStatus,
    required this.evidence,
  });

  factory ProductRights.fromJson(Object? value) {
    final json = asJsonObject(value);
    return ProductRights(
      originType: json.str('origin_type'),
      verificationStatus: json.str('verification_status'),
      evidenceStatus: json.str('evidence_status'),
      evidence: [for (final item in json.list('evidence')) RightsEvidence.fromJson(item)],
    );
  }

  /// UNKNOWN until declared, then ORIGINAL_CREATION or LICENSED_RESALE.
  final String originType;
  final String verificationStatus;
  final String evidenceStatus;
  final List<RightsEvidence> evidence;

  RightsOrigin? get origin => RightsOrigin.of(originType);
}

/// The evidence types of the contract (`EvidenceIn.evidence_type`).
enum EvidenceType {
  licenceDocument('LICENCE_DOCUMENT', 'Licence document'),
  purchaseReceipt('PURCHASE_RECEIPT', 'Purchase receipt'),
  sourceFile('SOURCE_FILE', 'Source file'),
  projectFile('PROJECT_FILE', 'Project file'),
  creationMetadata('CREATION_METADATA', 'Creation metadata'),
  earlierVersion('EARLIER_VERSION', 'Earlier version'),
  other('OTHER', 'Other');

  const EvidenceType(this.code, this.label);

  final String code;
  final String label;

  static String labelOf(String code) =>
      EvidenceType.values.where((t) => t.code == code).map((t) => t.label).firstOrNull ?? code;
}

/// The platform licence types a seller may offer on an ORIGINAL listing: the two V1
/// codes of the consumer contract (API_CONTRACT `POST /v1/listings`, D-051). The server
/// checks that a code is offered; there is no catalogue endpoint yet, so the names here
/// are the policy's display names and the listing returns the server's own.
enum OfferedLicence {
  personal('PERSONAL_NO_RESALE', 'Personal use', 'Viewing and personal use in the app. Resale not allowed.'),
  personalResellable(
    'PERSONAL_RESALE',
    'Personal use, resellable',
    'Viewing and personal use in the app. Resale allowed.',
  );

  const OfferedLicence(this.code, this.label, this.summary);

  final String code;
  final String label;
  final String summary;

  static OfferedLicence? of(String code) {
    for (final licence in values) {
      if (licence.code == code) return licence;
    }
    return null;
  }
}

/// `ListingLimitOut`: the server's limit for one listing (D-049 items 1 and 12). The
/// maximum is the lower of the price rule and the available listing limit; the app
/// never computes it.
class ListingLimit {
  const ListingLimit({
    required this.maxAllowed,
    required this.minAllowed,
    required this.withinLimit,
    required this.explanation,
  });

  factory ListingLimit.fromJson(Object? value) {
    final json = asJsonObject(value);
    final within = json['within_limit'];
    if (within != null && within is! bool) malformedResponse();
    return ListingLimit(
      maxAllowed: Money.fromJson(json['max_allowed']),
      minAllowed: Money.fromJson(json['min_allowed']),
      withinLimit: within as bool?,
      explanation: json.str('explanation'),
    );
  }

  final Money maxAllowed;
  final Money minAllowed;

  /// Null when no price was sent.
  final bool? withinLimit;

  /// The rule in the server's words ("Explain the rule").
  final String explanation;
}

/// The seller's own listing (`ListingOut`).
class SellerListing {
  const SellerListing({
    required this.listingId,
    required this.productId,
    required this.listingType,
    required this.sourceLicenseId,
    required this.title,
    required this.description,
    required this.displayTitle,
    required this.displayDescription,
    required this.price,
    required this.licence,
    required this.status,
    required this.availableToBuyers,
    required this.createdAt,
    required this.publishedAt,
    required this.soldAt,
    required this.cancelledAt,
  });

  factory SellerListing.fromJson(Object? value) {
    final json = asJsonObject(value);
    return SellerListing(
      listingId: json.str('listing_id'),
      productId: json.str('product_id'),
      listingType: json.str('listing_type'),
      sourceLicenseId: json.optStr('source_license_id'),
      title: json.str('title'),
      description: json.optStr('description') ?? '',
      displayTitle: json.optStr('display_title'),
      displayDescription: json.optStr('display_description'),
      price: Money.fromJson(json['price']),
      licence: Licence.fromJson(json['licence']),
      status: json.str('status'),
      availableToBuyers: json.flag('available_to_buyers'),
      createdAt: json.time('created_at'),
      publishedAt: json.optTime('published_at'),
      soldAt: json.optTime('sold_at'),
      cancelledAt: json.optTime('cancelled_at'),
    );
  }

  final String listingId;
  final String productId;

  /// ORIGINAL or RESALE.
  final String listingType;

  /// The seller's licence a RESALE listing sells (null for ORIGINAL).
  final String? sourceLicenseId;

  /// What buyers see (the display title when set, otherwise the product's).
  final String title;
  final String description;
  final String? displayTitle;
  final String? displayDescription;
  final Money price;
  final Licence licence;

  /// DRAFT, PENDING_CONTROLS, PUBLISHED, LOCKED, SOLD, CANCELLED, FROZEN or REMOVED.
  final String status;
  final bool availableToBuyers;
  final DateTime createdAt;
  final DateTime? publishedAt;
  final DateTime? soldAt;
  final DateTime? cancelledAt;

  bool get isDraft => status == 'DRAFT';

  /// The states in which the server accepts a title or description edit.
  bool get canEdit => status == 'DRAFT' || status == 'PENDING_CONTROLS' || status == 'PUBLISHED';

  /// The states in which the seller may cancel. Owner D-155 (change request #28): never while
  /// a buyer has it locked and is paying; once an unpaid lock runs out the server returns the
  /// listing to sale and it can be cancelled again.
  bool get canCancel => canEdit;

  /// A buyer has locked the listing and is paying for it.
  bool get isLockedForBuyer => status == 'LOCKED';

  /// The states in which the server accepts new payment destinations.
  bool get canSetDestinations => canEdit || status == 'LOCKED';
}

/// One row of `GET /v1/listings/my` (`ListingSummaryOut`).
class SellerListingSummary {
  const SellerListingSummary({
    required this.listingId,
    required this.listingType,
    required this.title,
    required this.price,
    required this.status,
    required this.createdAt,
  });

  factory SellerListingSummary.fromJson(Object? value) {
    final json = asJsonObject(value);
    return SellerListingSummary(
      listingId: json.str('listing_id'),
      listingType: json.str('listing_type'),
      title: json.str('title'),
      price: Money.fromJson(json['price']),
      status: json.str('status'),
      createdAt: json.time('created_at'),
    );
  }

  final String listingId;
  final String listingType;
  final String title;
  final Money price;
  final String status;
  final DateTime createdAt;
}

String listingTypeLabel(String code) => switch (code) {
  'ORIGINAL' => 'Original',
  'RESALE' => 'Resale',
  _ => code,
};

/// A saved payment destination (`DestinationOut`), masked by the server: the full
/// account number or UPI ID is never returned.
class PaymentDestination {
  const PaymentDestination({
    required this.destinationId,
    required this.type,
    required this.status,
    required this.beneficiaryName,
    required this.accountLast4,
    required this.ifsc,
    required this.upiMasked,
    required this.qrStatus,
    required this.usable,
    this.label,
    this.accountNumber,
    this.upiVpa,
  });

  factory PaymentDestination.fromJson(Object? value) {
    final json = asJsonObject(value);
    return PaymentDestination(
      destinationId: json.str('destination_id'),
      type: json.str('type'),
      status: json.str('status'),
      beneficiaryName: json.optStr('beneficiary_name'),
      accountLast4: json.optStr('account_last4'),
      ifsc: json.optStr('ifsc'),
      upiMasked: json.optStr('upi_vpa_masked'),
      qrStatus: json.optStr('qr_status'),
      usable: json.flag('usable'),
      label: json.optStr('label'),
      accountNumber: json.optStr('account_number'),
      upiVpa: json.optStr('upi_vpa'),
    );
  }

  final String destinationId;

  /// The seller's own name for it ("PhonePe QR"), D-155.
  final String? label;

  /// The full account number and UPI ID, returned to the destination's own seller only (D-155).
  final String? accountNumber;
  final String? upiVpa;

  /// BANK, UPI or QR.
  final String type;

  /// ACTIVE, UNAVAILABLE or REMOVED.
  final String status;
  final String? beneficiaryName;
  final String? accountLast4;
  final String? ifsc;
  final String? upiMasked;

  /// PROCESSING, READY or REJECTED for a QR image.
  final String? qrStatus;

  /// The server's answer to "can a new order use it".
  final bool usable;

  bool get isUnavailable => status == 'UNAVAILABLE';

  /// What kind of destination it is.
  String get kindLabel => switch (type) {
    'BANK' => 'Bank account',
    'UPI' => 'UPI ID',
    'QR' => 'UPI QR code',
    _ => type,
  };

  /// The row title: the seller's own name when they gave one (D-155), otherwise the kind.
  String get title {
    final own = label?.trim();
    if (own != null && own.isNotEmpty) return own;
    return switch (type) {
      'BANK' => beneficiaryName ?? 'Bank account',
      'UPI' => 'UPI',
      'QR' => 'UPI QR code',
      _ => type,
    };
  }

  /// The seller's own details in full (D-155); the masked form only from an older server.
  String get identifier => switch (type) {
    'BANK' => [
      if (label != null && beneficiaryName != null) beneficiaryName!,
      if (accountNumber != null) 'A/c $accountNumber' else if (accountLast4 != null) 'Account •••• $accountLast4',
      if (ifsc != null) ifsc!,
    ].join(' · '),
    _ => upiVpa ?? upiMasked ?? '',
  };

  /// Kept for callers that show the short form.
  String get maskedIdentifier => identifier;
}

/// `DestinationListOut`.
class DestinationList {
  const DestinationList({required this.items, required this.maxDestinations});

  factory DestinationList.fromJson(Object? value) {
    final json = asJsonObject(value);
    return DestinationList(
      items: [for (final item in json.list('items')) PaymentDestination.fromJson(item)],
      maxDestinations: json.optInt('max_destinations') ?? malformedResponse(),
    );
  }

  final List<PaymentDestination> items;
  final int maxDestinations;

  bool get atLimit => items.length >= maxDestinations;
}
