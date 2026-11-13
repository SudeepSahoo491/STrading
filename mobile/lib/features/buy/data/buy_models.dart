/// Response shapes for BUY (`/v1/listings`, `/v1/listings/{id}`,
/// `/v1/products/{id}/reviews`, `/v1/products/{id}/report`). The app displays these
/// values only: prices, rewards, licence rights and availability are the server's.
/// No seller identity exists in any of them (§42).
library;

import 'package:flutter/widgets.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../core/network/json_fields.dart';
import '../../shared/value_models.dart';

/// The listing's platform licence (`LicenceOut`): the licence type's own rights, not
/// whether a particular owned item may be resold now (that is D-4's
/// `resale_eligible`).
class Licence {
  const Licence({required this.code, required this.name, required this.resaleAllowed, required this.transferable});

  factory Licence.fromJson(Object? value) {
    final json = asJsonObject(value);
    return Licence(
      code: json.str('code'),
      name: json.optStr('name'),
      resaleAllowed: json.flag('resale_allowed'),
      transferable: json.flag('transferable'),
    );
  }

  final String code;

  /// The policy's display name ("Personal use, resellable"), or null when the policy
  /// cannot resolve the code.
  final String? name;
  final bool resaleAllowed;
  final bool transferable;

  String get typeName => name ?? code;

  /// The card's licence indicator (UI_SPEC §5: "Transferable").
  String get indicator => transferable ? 'Transferable' : typeName;

  IconData get indicatorIcon => transferable ? Symbols.swap_horiz_rounded : Symbols.article_rounded;
}

/// One discovery price band (`PriceBandOut`); its bounds are server display strings.
class PriceBand {
  const PriceBand({required this.bandId, required this.min, required this.max});

  factory PriceBand.fromJson(Object? value) {
    final json = asJsonObject(value);
    return PriceBand(bandId: json.str('band_id'), min: Money.fromJson(json['min']), max: Money.fromJson(json['max']));
  }

  final String bandId;
  final Money min;
  final Money max;

  String get label => '${min.display}–${max.display}';
}

/// The discovery sort orders the server supports (D-049 item 3, D-052).
enum DiscoverySort {
  newest('newest', 'Newest'),
  priceAsc('price_asc', 'Price low to high'),
  priceDesc('price_desc', 'Price high to low');

  const DiscoverySort(this.query, this.label);

  final String query;
  final String label;
}

/// A discovery card (`ListingCardOut`).
class ListingCard {
  const ListingCard({
    required this.listingId,
    required this.productId,
    required this.productType,
    required this.title,
    required this.price,
    required this.purchaseReward,
    required this.licence,
    required this.previewUrl,
  });

  factory ListingCard.fromJson(Object? value) {
    final json = asJsonObject(value);
    return ListingCard(
      listingId: json.str('listing_id'),
      productId: json.str('product_id'),
      productType: json.str('product_type'),
      title: json.str('title'),
      price: Money.fromJson(json['price']),
      purchaseReward: Reward.fromJson(json['purchase_reward']),
      licence: Licence.fromJson(json['licence']),
      previewUrl: json.optStr('preview_url'),
    );
  }

  final String listingId;
  final String productId;
  final String productType;
  final String title;
  final Money price;
  final Reward purchaseReward;
  final Licence licence;

  /// A short-lived signed URL of the preview, or null.
  final String? previewUrl;
}

/// The discovery page's metadata: the bands the server serves.
class DiscoveryMeta {
  const DiscoveryMeta({required this.bands});

  final List<PriceBand> bands;
}

/// `GET /v1/listings/{id}`: the public detail, or the owner's view of their own
/// listing (the server decides which).
sealed class ListingDetail {
  const ListingDetail();

  factory ListingDetail.fromJson(Object? value) {
    final json = asJsonObject(value);
    if (json.containsKey('purchase_reward')) return PublicListing.fromJson(json);
    if (json.containsKey('status')) return OwnListing.fromJson(json);
    return malformedResponse();
  }

  String get listingId;
  String get productId;
  String get title;
  String get description;
  Money get price;
  Licence get licence;
}

/// The public detail (`PublicListingOut`, §26).
class PublicListing extends ListingDetail {
  const PublicListing({
    required this.listingId,
    required this.productId,
    required this.productType,
    required this.title,
    required this.description,
    required this.price,
    required this.purchaseReward,
    required this.rewardDisclaimer,
    this.paymentRoutes = const [],
    required this.licence,
    required this.previewUrl,
    required this.contentType,
    required this.sizeBytes,
    required this.versionNo,
  });

  factory PublicListing.fromJson(Map<String, Object?> json) {
    final file = json.obj('file_info');
    return PublicListing(
      listingId: json.str('listing_id'),
      productId: json.str('product_id'),
      productType: json.str('product_type'),
      title: json.str('title'),
      description: json.optStr('description') ?? '',
      price: Money.fromJson(json['price']),
      purchaseReward: Reward.fromJson(json['purchase_reward']),
      rewardDisclaimer: json.str('reward_disclaimer'),
      paymentRoutes: [for (final route in json.list('payment_routes')) route as String],
      licence: Licence.fromJson(json['licence']),
      previewUrl: json.optStr('preview_url'),
      contentType: file.optStr('content_type'),
      sizeBytes: file.optInt('size_bytes'),
      versionNo: json.integer('version_no'),
    );
  }

  @override
  final String listingId;
  @override
  final String productId;
  final String productType;
  @override
  final String title;
  @override
  final String description;
  @override
  final Money price;
  final Reward purchaseReward;

  /// The mandatory text, verbatim from the server (UI_SPEC §1).
  final String rewardDisclaimer;

  /// The routes a buyer can choose (`BANK`, `UPI`, `QR`); never the destination details.
  final List<String> paymentRoutes;
  @override
  final Licence licence;
  final String? previewUrl;
  final String? contentType;
  final int? sizeBytes;
  final int versionNo;
}

/// The seller's own listing (`ListingOut`): it cannot be bought by its seller.
class OwnListing extends ListingDetail {
  const OwnListing({
    required this.listingId,
    required this.productId,
    required this.title,
    required this.description,
    required this.price,
    required this.licence,
    required this.status,
  });

  factory OwnListing.fromJson(Map<String, Object?> json) => OwnListing(
    listingId: json.str('listing_id'),
    productId: json.str('product_id'),
    title: json.str('title'),
    description: json.optStr('description') ?? '',
    price: Money.fromJson(json['price']),
    licence: Licence.fromJson(json['licence']),
    status: json.str('status'),
  );

  @override
  final String listingId;
  @override
  final String productId;
  @override
  final String title;
  @override
  final String description;
  @override
  final Money price;
  @override
  final Licence licence;
  final String status;
}

/// One review (`ReviewOut`); the reviewer name is masked by the server.
class Review {
  const Review({
    required this.reviewId,
    required this.rating,
    required this.reviewer,
    required this.text,
    required this.createdAt,
  });

  factory Review.fromJson(Object? value) {
    final json = asJsonObject(value);
    final rating = json.integer('rating');
    if (rating < 1 || rating > 5) malformedResponse();
    return Review(
      reviewId: json.str('review_id'),
      rating: rating,
      reviewer: json.str('reviewer'),
      text: json.optStr('text'),
      createdAt: json.time('created_at'),
    );
  }

  final String reviewId;
  final int rating;
  final String reviewer;
  final String? text;
  final DateTime createdAt;
}

/// `ReviewSummaryOut`: the server's average (one decimal, rounded down) and count.
class ReviewSummary {
  const ReviewSummary({required this.averageRating, required this.count});

  factory ReviewSummary.fromJson(Object? value) {
    final json = asJsonObject(value);
    return ReviewSummary(averageRating: json.optStr('average_rating'), count: json.integer('count'));
  }

  final String? averageRating;
  final int count;

  String get countLabel => count == 1 ? '1 review' : '$count reviews';
}

/// The report categories (UI_SPEC §5; `ReportIn.category`).
enum ReportCategory {
  unusuallyHighPrice('UNUSUALLY_HIGH_PRICE', 'Unusually high price'),
  misleading('MISLEADING_PRODUCT', 'Misleading product'),
  poorQuality('POOR_QUALITY', 'Poor quality'),
  stolen('STOLEN_CONTENT', 'Stolen content'),
  copyright('COPYRIGHT_INFRINGEMENT', 'Copyright infringement'),
  unauthorizedResale('UNAUTHORIZED_RESALE', 'Unauthorized resale'),
  fakeOwnership('FAKE_OWNERSHIP', 'Fake ownership'),
  piracy('PIRACY', 'Piracy'),
  prohibited('PROHIBITED_CONTENT', 'Prohibited content'),
  illegal('ILLEGAL_CONTENT', 'Illegal content'),
  duplicate('DUPLICATE_PRODUCT', 'Duplicate product'),
  fraud('FRAUD', 'Fraud'),
  other('OTHER', 'Other');

  const ReportCategory(this.code, this.label);

  final String code;
  final String label;
}

/// `ReportOut`.
class ReportReceipt {
  const ReportReceipt({required this.reportId, required this.message});

  factory ReportReceipt.fromJson(Object? value) {
    final json = asJsonObject(value);
    return ReportReceipt(reportId: json.str('report_id'), message: json.str('message'));
  }

  final String reportId;

  /// The server's note. The app does not show it after a report (owner, D-095).
  final String message;
}
