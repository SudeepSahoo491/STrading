import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:http/http.dart' as http;
import 'package:strading/app/app.dart';
import 'package:strading/design/design.dart';

import '../auth/auth_fakes.dart';

/// Response bodies shaped exactly like the consumer contract (backend/openapi/api-v1.json).
Map<String, Object?> money(int paise, String display) => {'amount_paise': paise, 'display': display};

Map<String, Object?> licence({bool resale = true}) => {
  'code': resale ? 'PERSONAL_RESALE' : 'PERSONAL_NO_RESALE',
  'name': resale ? 'Personal use, resellable' : 'Personal use',
  'resale_allowed': resale,
  'transferable': resale,
};

Map<String, Object?> reward([String display = '₹136.99']) => {
  'amount_paise': 13699,
  'display': display,
  'label': '$display (6.2% + ₹5)',
};

const String listingA = 'LST-AAAAAAAAAAAA';
const String productA = 'PRD-AAAAAAAAAAAA';
const String orderA = 'ORD-AAAAAAAAAAAA';

/// `OrderOut` for a buyer who has just locked the order.
Map<String, Object?> orderJson({
  String status = 'AWAITING_BUYER_EVIDENCE',
  String nextAction = 'PAY_AND_SUBMIT_EVIDENCE',
  String role = 'BUYER',
  String message = 'Pay the seller, then submit your evidence.',
  Map<String, Object?>? instruction = const {
    'route': 'UPI',
    'amount': {'amount_paise': 212900, 'display': '₹2,129'},
    'order_id': 'ORD-AAAAAAAAAAAA',
    'beneficiary_name': 'Asha',
    'account_number': null,
    'account_last4': null,
    'ifsc': null,
    'upi_vpa': 'seller@upi',
    'upi_vpa_masked': 'se***@upi',
    'qr_url': null,
    'expires_at': '2099-01-01T00:29:00Z',
    'note': 'Pay exactly this amount.',
  },
  String? reviewCaseId,
  String? deadline,
  Map<String, Object?>? shortfall,
  String sellerEvidence = 'NONE',
  String buyerEvidence = 'NONE',
  Map<String, Object?>? lateWindow,
}) => {
  'order_id': orderA,
  'role': role,
  'status': status,
  'message': message,
  'next_action': nextAction,
  'listing_id': listingA,
  'product_id': productA,
  'title': 'Sunset over the ghats',
  'amount': money(212900, '₹2,129'),
  'payment_route': 'UPI',
  'purchase_reward': role == 'BUYER' ? money(13699, '₹136.99') : null,
  'seller_bonus': role == 'SELLER' ? money(500, '₹5') : null,
  'outstanding_penalty': null,
  'payment_shortfall': shortfall,
  'pending': const {'product_access': true, 'licence': true, 'reward': true, 'resale_capacity': true},
  'buyer_evidence_status': buyerEvidence,
  'seller_evidence_status': sellerEvidence,
  'lock_expires_at': '2099-01-01T00:29:00Z',
  'instruction': instruction,
  'review_request': reviewCaseId == null ? null : 'Please send the additional evidence requested for this order.',
  'review_case_id': reviewCaseId,
  'seller_evidence_deadline': deadline,
  'seller_late_window': lateWindow,
  'settlement_status': role == 'SELLER' ? 'PENDING_SELLER_EVIDENCE' : null,
  'created_at': '2099-01-01T00:00:00Z',
  'completed_at': null,
  'cancelled_at': null,
  'expired_at': null,
  'rejected_at': null,
};

Map<String, Object?> card({
  String id = listingA,
  String product = productA,
  String type = 'PHOTO',
  String title = 'Sunset over the ghats',
  String? preview,
  bool resale = true,
}) => {
  'listing_id': id,
  'product_id': product,
  'product_type': type,
  'title': title,
  'price': money(212900, '₹2,129'),
  'purchase_reward': reward(),
  'licence': licence(resale: resale),
  'preview_url': preview,
};

const List<Map<String, Object?>> bands = [
  {
    'band_id': '10000_50000',
    'min': {'amount_paise': 10000, 'display': '₹100'},
    'max': {'amount_paise': 50000, 'display': '₹500'},
  },
  {
    'band_id': '50000_199900',
    'min': {'amount_paise': 50000, 'display': '₹500'},
    'max': {'amount_paise': 199900, 'display': '₹1,999'},
  },
  {
    'band_id': '200000_1000000',
    'min': {'amount_paise': 200000, 'display': '₹2,000'},
    'max': {'amount_paise': 1000000, 'display': '₹10,000'},
  },
];

Map<String, Object?> discovery(
  List<Map<String, Object?>> items, {
  String? next,
  String? band,
  String sort = 'newest',
}) => {'items': items, 'next_cursor': next, 'price_bands': bands, 'price_band': band, 'sort': sort};

Map<String, Object?> publicListing({
  String id = listingA,
  String type = 'PHOTO',
  String? preview,
  bool resale = true,
}) => {
  'listing_id': id,
  'listing_type': 'ORIGINAL',
  'product_id': productA,
  'product_type': type,
  'title': 'Sunset over the ghats',
  'description': 'Golden hour over the Western Ghats.',
  'price': money(212900, '₹2,129'),
  'purchase_reward': reward(),
  'reward_disclaimer':
      'Purchase reward is a promotional platform credit. It is not an investment and does not guarantee financial return.',
  'licence': licence(resale: resale),
  'preview_url': preview,
  'file_info': {'content_type': 'image/png', 'size_bytes': 2516582},
  'version_no': 1,
  'published_at': '2026-10-04T07:29:50Z',
  'payment_routes': ['UPI'],
};

Map<String, Object?> ownListing() => {
  'listing_id': listingA,
  'listing_type': 'ORIGINAL',
  'status': 'PUBLISHED',
  'product_id': productA,
  'version_id': 'VER-AAAAAAAAAAAA',
  'source_license_id': null,
  'licence': licence(),
  'title': 'Sunset over the ghats',
  'description': 'Golden hour over the Western Ghats.',
  'display_title': null,
  'display_description': null,
  'price': money(212900, '₹2,129'),
  'max_allowed_at_publish': null,
  'controls': <Object?>[],
  'available_to_buyers': true,
  'created_at': '2026-10-04T07:00:00Z',
  'published_at': '2026-10-04T07:29:50Z',
  'sold_at': null,
  'cancelled_at': null,
};

Map<String, Object?> review(int n, {int rating = 5}) => {
  'review_id': 'REV-${'$n'.padLeft(12, '0')}',
  'rating': rating,
  'reviewer': 'su***p',
  'text': 'Lovely light in this one.',
  'created_at': '2026-10-04T19:00:00Z',
};

Map<String, Object?> reviewPage(List<Map<String, Object?>> items, {int count = 0, String? average, String? next}) => {
  'items': items,
  'next_cursor': next,
  'summary': {'average_rating': average, 'count': count},
};

Map<String, Object?> rewardSummary([String total = '₹136.99']) {
  Map<String, Object?> totals(String display) => {
    'purchase_rewards': money(13699, display),
    'confirmed_referral_commission': money(0, '₹0.00'),
    'total_reward': money(13699, display),
  };
  return {
    'today': totals('₹0.00'),
    'total': totals(total),
    'label':
        'Rewards are platform credits. They are not cash, cannot be withdrawn or transferred, and are not an investment.',
  };
}

Map<String, Object?> order({
  String title = 'Sunset over the ghats',
  String status = 'COMPLETED',
  String role = 'BUYER',
}) => {
  'order_id': 'ORD-AAAAAAAAAAAA',
  'title': title,
  'amount': money(212900, '₹2,129'),
  'created_at': '2026-10-04T07:29:50Z',
  'payment_route': 'UPI',
  'role': role,
  'status': status,
};

Map<String, Object?> myListing({String status = 'PENDING_CONTROLS'}) => {
  'listing_id': 'LST-BBBBBBBBBBBB',
  'listing_type': 'ORIGINAL',
  'status': status,
  'product_id': 'PRD-BBBBBBBBBBBB',
  'title': 'Monsoon reel',
  'price': money(50000, '₹500'),
  'created_at': '2026-10-05T07:29:50Z',
};

Map<String, Object?> page(List<Map<String, Object?>> items, {String? next}) => {'items': items, 'next_cursor': next};

/// A 1×1 transparent PNG.
final List<int> pngBytes = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=',
);

http.Response pngResponse() => http.Response.bytes(pngBytes, 200, headers: {'content-type': 'image/png'});

/// A signed-in account with HOME and BUY answering like the local stack.
Future<void> go(WidgetTester tester, String location) async {
  GoRouter.of(tester.element(find.byType(StNavBar))).go(location);
  await settle(tester);
}

void marketplace(
  FakeBackend backend, {
  Map<String, Object?>? account,
  List<Map<String, Object?>> bought = const [],
  List<Map<String, Object?>> sold = const [],
  List<Map<String, Object?>> listed = const [],
  List<Map<String, Object?>>? cards,
}) {
  backend.existingAccount(account: account);
  backend.on('/v1/rewards/summary', (_) => ok(rewardSummary()));
  backend.on('/v1/orders', (request) => ok(page(request.url.queryParameters['role'] == 'SELLER' ? sold : bought)));
  backend.on('/v1/listings/my', (_) => ok(page(listed)));
  backend.on('/v1/listings', (_) => ok(discovery(cards ?? [card()])));
  backend.on('/v1/listings/$listingA', (_) => ok(publicListing()));
  backend.on(
    '/v1/products/$productA/reviews',
    (_) => ok(reviewPage([review(1), review(2, rating: 4)], count: 2, average: '4.5')),
  );
}

/// Pumps the real app (router, session guard, shell) with a stored session.
Future<void> pumpSignedIn(
  WidgetTester tester,
  AuthHarness h, {
  Size size = const Size(390, 844),
  double textScale = 1,
  bool reducedMotion = false,
}) async {
  await h.storeSession();
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: h.container,
      child: MediaQuery(
        data: MediaQueryData(size: size, textScaler: TextScaler.linear(textScale), disableAnimations: reducedMotion),
        child: const StradingRoot(),
      ),
    ),
  );
  await settle(tester);
}

/// Settles fake responses, read retries (0.4 s + 1.2 s), the 300 ms skeleton delay and
/// sheet or page transitions. Not pumpAndSettle: a pulsing skeleton never settles.
Future<void> settle(WidgetTester tester) async {
  for (var i = 0; i < 24; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

/// Taps a widget found by its semantics label.
Future<void> tapLabel(WidgetTester tester, Pattern label) async {
  final target = find.bySemanticsLabel(label).first;
  await tester.ensureVisible(target);
  await tester.pump();
  await tester.tap(target);
  await settle(tester);
}

Future<void> openBuy(WidgetTester tester) => tapLabel(tester, 'Buy, tab 2 of 5');

/// Every text currently on screen, lower-cased, for wording checks.
String screenText(WidgetTester tester) => tester
    .widgetList<Text>(find.byType(Text))
    .map((t) => t.data ?? t.textSpan?.toPlainText() ?? '')
    .join(' | ')
    .toLowerCase();

Color? textColor(WidgetTester tester, String text) => tester.widget<Text>(find.text(text).first).style?.color;
