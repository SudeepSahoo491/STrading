import 'package:flutter_test/flutter_test.dart';
import 'package:strading/core/config/app_config.dart';
import 'package:strading/core/format/display_format.dart';
import 'package:strading/core/network/api_failure.dart';
import 'package:strading/core/network/api_paths.dart';
import 'package:strading/core/network/pinning.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/auth/data/auth_models.dart';
import 'package:strading/features/buy/data/buy_models.dart';
import 'package:strading/features/home/data/home_models.dart';
import 'package:strading/features/shared/account_scope.dart';
import 'package:strading/features/shared/status_display.dart';

import '../auth/auth_fakes.dart';
import 'market_fakes.dart';

void main() {
  group('API paths', () {
    test('templated paths are filled only with a public ID', () {
      expect(ApiPaths.listing('LST-ABCDEFGHJKMN'), '/v1/listings/LST-ABCDEFGHJKMN');
      expect(ApiPaths.reviews('PRD-ABCDEFGHJKMN'), '/v1/products/PRD-ABCDEFGHJKMN/reviews');
      expect(ApiPaths.report('PRD-ABCDEFGHJKMN'), '/v1/products/PRD-ABCDEFGHJKMN/report');
      for (final bad in ['../admin', 'LST-ABC', 'LST-ABCDEFGHJKMN/cancel', 'LST-ABCDEFGHJKMN?x=1', '']) {
        expect(() => ApiPaths.listing(bad), throwsArgumentError, reason: bad);
      }
    });
  });

  group('media URLs (signed previews)', () {
    final local = AppConfig.create(environment: 'local', apiBaseUrl: 'http://127.0.0.1:8000');
    final prod = AppConfig.create(
      environment: 'prod',
      apiBaseUrl: 'https://api.example.test',
      pinning: const PinningPolicy(trustedCertificateAssets: ['a.pem', 'b.pem']),
      cloudProjectNumber: '1059947366395',
    );

    test('HTTPS always; cleartext only to a local host in local builds', () {
      expect(local.allowsMediaUri(Uri.parse('http://127.0.0.1:4443/b/p.jpg')), isTrue);
      expect(local.allowsMediaUri(Uri.parse('https://storage.googleapis.com/b/p.jpg')), isTrue);
      expect(local.allowsMediaUri(Uri.parse('http://evil.example/p.jpg')), isFalse);
      expect(prod.allowsMediaUri(Uri.parse('http://127.0.0.1:4443/b/p.jpg')), isFalse);
      expect(prod.allowsMediaUri(Uri.parse('https://storage.googleapis.com/b/p.jpg')), isTrue);
      expect(prod.allowsMediaUri(Uri.parse('https://user:pw@storage.googleapis.com/p.jpg')), isFalse);
      expect(prod.allowsMediaUri(Uri.parse('https://admin.example.test/p.jpg')), isFalse);
      expect(prod.allowsMediaUri(Uri.parse('file:///sdcard/p.jpg')), isFalse);
    });
  });

  group('display formatting (C-14)', () {
    test('dates are shown in IST', () {
      expect(formatDate(DateTime.utc(2026, 10, 4, 19)), '5 Oct 2026');
      expect(formatDateTime(DateTime.utc(2026, 10, 4, 7, 29, 50)), '4 Oct 2026, 12:59 pm');
      expect(formatDateTime(DateTime.utc(2026, 10, 3, 18, 45)), '4 Oct 2026, 12:15 am');
    });

    test('file sizes and types', () {
      expect(formatFileSize(512), '512 B');
      expect(formatFileSize(2516582), '2.4 MB');
      expect(formatFileSize(20 * 1024 * 1024), '20 MB');
      expect(describeContentType('application/pdf'), 'PDF document');
      expect(describeContentType('model/gltf'), 'model/gltf');
    });
  });

  group('response parsing is strict', () {
    test('a discovery card keeps every server value', () {
      final card0 = ListingCard.fromJson(card());
      expect(card0.price.display, '₹2,129');
      expect(card0.purchaseReward.label, '₹136.99 (6.2% + ₹5)');
      expect(card0.licence.indicator, 'Transferable');
      expect(ListingCard.fromJson(card(resale: false)).licence.indicator, 'Personal use');
    });

    test('the detail is public or own as the server answered', () {
      expect(ListingDetail.fromJson(publicListing()), isA<PublicListing>());
      expect(ListingDetail.fromJson(ownListing()), isA<OwnListing>());
      expect(
        () => ListingDetail.fromJson({'listing_id': listingA}),
        throwsA(isA<ApiFailure>().having((f) => f.kind, 'kind', ApiFailureKind.protocol)),
      );
    });

    test('missing or mistyped fields are protocol failures, never defaults', () {
      final noPrice = Map<String, Object?>.of(card())..remove('price');
      expect(() => ListingCard.fromJson(noPrice), throwsA(isA<ApiFailure>()));
      final badReward = Map<String, Object?>.of(card())..['purchase_reward'] = '₹136.99';
      expect(() => ListingCard.fromJson(badReward), throwsA(isA<ApiFailure>()));
      expect(() => Review.fromJson(review(1, rating: 6)), throwsA(isA<ApiFailure>()));
      expect(() => OrderSummary.fromJson({'order_id': 'ORD-1'}), throwsA(isA<ApiFailure>()));
    });

    test('HOME reads only the total Purchase Rewards from the summary', () {
      expect(RewardSummary.fromJson(rewardSummary('₹42.00')).totalPurchaseRewards.display, '₹42.00');
    });

    test('the report categories are exactly the contract codes', () {
      expect(ReportCategory.values.map((c) => c.code), [
        'UNUSUALLY_HIGH_PRICE',
        'MISLEADING_PRODUCT',
        'POOR_QUALITY',
        'STOLEN_CONTENT',
        'COPYRIGHT_INFRINGEMENT',
        'UNAUTHORIZED_RESALE',
        'FAKE_OWNERSHIP',
        'PIRACY',
        'PROHIBITED_CONTENT',
        'ILLEGAL_CONTENT',
        'DUPLICATE_PRODUCT',
        'FRAUD',
        'OTHER',
      ]);
    });
  });

  group('status words', () {
    test('order and listing pills follow the state spec; unknown codes stay neutral', () {
      expect(orderStatusPill('AWAITING_BUYER_EVIDENCE', buyer: true).label, 'Order locked');
      expect(orderStatusPill('REJECTED', buyer: true).family, StatusFamily.error);
      expect(orderStatusPill('FROZEN', buyer: true).label, 'On hold');
      expect(orderStatusPill('SOMETHING_NEW', buyer: true).label, 'Something new');
      expect(orderStatusPill('SOMETHING_NEW', buyer: true).family, StatusFamily.neutral);
      // Owner, D-121: the buyer never sees the seller's evidence.
      expect(orderStatusPill('AWAITING_SELLER_EVIDENCE', buyer: true).label, 'Payment being checked');
      expect(orderStatusPill('AWAITING_SELLER_EVIDENCE', buyer: false).label, 'Add your evidence');
      expect(listingStatusPill('PENDING_CONTROLS').label, 'Awaiting checks');
      expect(listingStatusPill('LOCKED').label, 'Order locked');
    });

    test('failures show safe words only', () {
      expect(FailureText.of(const ApiFailure(kind: ApiFailureKind.network)), FailureText.offline);
      expect(FailureText.of(const ApiFailure(kind: ApiFailureKind.notFound)), FailureText.notAvailable);
      expect(
        FailureText.of(const ApiFailure(kind: ApiFailureKind.server, message: 'SQL error at …')),
        FailureText.generic,
      );
      expect(
        FailureText.of(const ApiFailure(kind: ApiFailureKind.rateLimited, retryAfter: Duration(seconds: 61))),
        'Too many attempts, try again in 2 min',
      );
    });
  });

  group('buying is decided by the server values', () {
    test('restricted, terms required, capability off, allowed', () {
      expect(buyBlockFor(Account.fromJson(user())), BuyBlock.none);
      expect(buyBlockFor(Account.fromJson(user(status: 'FROZEN'))), BuyBlock.restricted);
      expect(
        buyBlockFor(
          Account.fromJson(
            user(
              terms: [
                {'document_type': 'TERMS', 'version': '1'},
              ],
            ),
          ),
        ),
        BuyBlock.termsRequired,
      );
      final off = Map<String, Object?>.of(user())
        ..['capabilities'] = {'can_buy': false, 'can_sell': false, 'can_create': false};
      expect(buyBlockFor(Account.fromJson(off)), BuyBlock.unavailable);
      expect(buyBlockFor(null), BuyBlock.unavailable);
    });
  });
}
