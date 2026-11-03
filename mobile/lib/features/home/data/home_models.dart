/// Response shapes for HOME (`/v1/rewards/summary`, `/v1/orders`, `/v1/listings/my`).
/// No capacity value exists here: HOME never shows the resale-listing capacity (D-065).
library;

import '../../../core/network/json_fields.dart';
import '../../shared/value_models.dart';

/// `GET /v1/rewards/summary`. HOME shows the total Purchase Rewards only (UI_SPEC §4).
class RewardSummary {
  const RewardSummary({required this.totalPurchaseRewards});

  factory RewardSummary.fromJson(Object? value) {
    final json = asJsonObject(value);
    return RewardSummary(totalPurchaseRewards: Money.fromJson(json.obj('total').obj('purchase_rewards')));
  }

  final Money totalPurchaseRewards;
}

enum OrderRole { buyer, seller }

extension OrderRoleQuery on OrderRole {
  String get query => this == OrderRole.buyer ? 'BUYER' : 'SELLER';
}

/// One row of `GET /v1/orders` (`OrderSummaryOut`).
class OrderSummary {
  const OrderSummary({
    required this.orderId,
    required this.title,
    required this.amount,
    required this.createdAt,
    required this.status,
    this.settlementStatus,
    this.licenceTypeCode,
    this.resaleEligible,
  });

  factory OrderSummary.fromJson(Object? value) {
    final json = asJsonObject(value);
    return OrderSummary(
      orderId: json.str('order_id'),
      title: json.str('title'),
      amount: Money.fromJson(json['amount']),
      createdAt: json.time('created_at'),
      status: json.str('status'),
      settlementStatus: json.optStr('settlement_status'),
      licenceTypeCode: json.optStr('licence_type_code'),
      resaleEligible: json['resale_eligible'] as bool?,
    );
  }

  final String orderId;
  final String title;
  final Money amount;
  final DateTime createdAt;
  final String status;

  /// Sold rows: the seller's settlement state.
  final String? settlementStatus;

  /// Bought rows: the licence a completed order gave, and the server's resale answer.
  final String? licenceTypeCode;
  final bool? resaleEligible;
}

/// One row of `GET /v1/listings/my` (`ListingSummaryOut`).
class ListingSummary {
  const ListingSummary({
    required this.listingId,
    required this.title,
    required this.price,
    required this.createdAt,
    required this.status,
  });

  factory ListingSummary.fromJson(Object? value) {
    final json = asJsonObject(value);
    return ListingSummary(
      listingId: json.str('listing_id'),
      title: json.str('title'),
      price: Money.fromJson(json['price']),
      createdAt: json.time('created_at'),
      status: json.str('status'),
    );
  }

  final String listingId;
  final String title;
  final Money price;
  final DateTime createdAt;
  final String status;
}
