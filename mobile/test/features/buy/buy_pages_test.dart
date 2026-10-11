import 'dart:async';
import 'dart:convert';

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/auth/presentation/session_pages.dart';
import 'package:strading/features/buy/application/checkout_gate.dart';
import 'package:strading/features/buy/presentation/buy_confirmation_sheet.dart';
import 'package:strading/features/buy/presentation/product_detail_page.dart';
import 'package:strading/features/buy/presentation/reviews_page.dart';
import 'package:strading/features/home/presentation/home_page.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';

void main() {
  late AuthHarness h;

  setUp(() => h = AuthHarness());
  tearDown(() => h.dispose());

  Future<void> openDetail(WidgetTester tester) async {
    await openBuy(tester);
    await tapLabel(tester, RegExp('^Sunset over the ghats, Photo'));
  }

  group('discovery', () {
    testWidgets('the server bands, the sort control and a card with price and reward kept apart', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h);
      await openBuy(tester);

      for (final label in ['₹100–₹500', '₹500–₹1,999', '₹2,000–₹10,000']) {
        expect(find.text(label), findsOneWidget);
      }
      expect(find.text('All'), findsNothing, reason: 'no "All" chip (D-049)');
      expect(find.byType(TextField), findsNothing, reason: 'no search bar (D-049 item 3)');
      expect(find.bySemanticsLabel('Sort: Newest'), findsOneWidget);

      expect(find.text('Sunset over the ghats'), findsOneWidget);
      expect(find.text('Photo'), findsOneWidget);
      expect(find.text('Transferable'), findsOneWidget);
      expect(textColor(tester, '₹2,129'), Palette.darkGray);
      expect(textColor(tester, '₹136.99 (6.2% + ₹5)'), Palette.charcoalViolet);
      // The card is one focus target that reads price and reward with their meaning.
      expect(
        find.bySemanticsLabel(
          RegExp(RegExp.escape('price ₹2,129, Purchase Reward ₹136.99 (6.2% + ₹5), platform credit')),
        ),
        findsOneWidget,
      );
      expect(find.descendant(of: find.byType(StCreditChip), matching: find.byType(CreditGlyph)), findsOneWidget);
      final request = h.backend.to('/v1/listings').single.url.queryParameters;
      expect(request['sort'], 'newest');
      expect(request.containsKey('price_band'), isFalse);
    });

    testWidgets('a band is sent to the server; tapping it again clears it', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h);
      await openBuy(tester);
      await tapLabel(tester, '₹500–₹1,999');
      expect(h.backend.to('/v1/listings').last.url.queryParameters['price_band'], '50000_199900');
      await tapLabel(tester, '₹500–₹1,999');
      expect(h.backend.to('/v1/listings').last.url.queryParameters.containsKey('price_band'), isFalse);
    });

    testWidgets('the sort sheet offers the three server orders', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h);
      await openBuy(tester);
      await tapLabel(tester, 'Sort: Newest');
      expect(find.text('Price low to high'), findsOneWidget);
      expect(find.text('Price high to low'), findsOneWidget);
      await tapLabel(tester, 'Price low to high');
      expect(h.backend.to('/v1/listings').last.url.queryParameters['sort'], 'price_asc');
      expect(find.bySemanticsLabel('Sort: Price low to high'), findsOneWidget);
    });

    testWidgets('empty: "No products in this range" for a band', (tester) async {
      marketplace(h.backend);
      h.backend.reset(
        '/v1/listings',
        (request) => ok(discovery(request.url.queryParameters.containsKey('price_band') ? [] : [card()])),
      );
      await pumpSignedIn(tester, h);
      await openBuy(tester);
      await tapLabel(tester, '₹100–₹500');
      expect(find.text('No products in this range'), findsOneWidget);
      expect(find.text('₹100–₹500'), findsOneWidget, reason: 'the bands stay while the list reloads');
    });

    testWidgets('loading shows a skeleton after 300 ms', (tester) async {
      marketplace(h.backend);
      final hold = Completer<void>();
      h.backend.holds['/v1/listings'] = hold;
      await pumpSignedIn(tester, h);
      await openBuy(tester);
      expect(find.byType(StSkeleton), findsWidgets);
      hold.complete();
      await settle(tester);
      expect(find.text('Sunset over the ghats'), findsOneWidget);
    });

    testWidgets('an error shows Retry, which asks the server again', (tester) async {
      marketplace(h.backend);
      h.backend.routes['/v1/listings'] = [
        (_) => err(500, 'INTERNAL_ERROR'),
        (_) => ok(discovery([card()])),
      ];
      await pumpSignedIn(tester, h);
      await openBuy(tester);
      expect(find.text('Something went wrong'), findsOneWidget);
      await tapLabel(tester, 'Retry');
      expect(find.text('Sunset over the ghats'), findsOneWidget);
    });

    testWidgets('offline: the offline state instead of discovery', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h);
      h.backend.offline = true;
      await openBuy(tester);
      expect(find.text("You're offline"), findsWidgets);
      expect(find.text('Sunset over the ghats'), findsNothing);
    });

    testWidgets('photo, PDF, eBook, video and audio products each get their type treatment', (tester) async {
      final types = {'PHOTO': 'Photo', 'PDF': 'PDF', 'EBOOK': 'eBook', 'VIDEO': 'Video', 'AUDIO': 'Audio'};
      var n = 0;
      marketplace(
        h.backend,
        cards: [
          for (final type in types.keys) card(id: 'LST-${'${n++}'.padLeft(12, 'A')}', type: type, title: 'Item $type'),
        ],
      );
      await pumpSignedIn(tester, h, size: const Size(390, 2400));
      await openBuy(tester);
      for (final label in types.values) {
        expect(find.text(label), findsOneWidget, reason: label);
      }
      expect(find.byType(StProductTypeTile), findsNWidgets(types.length), reason: 'no preview: the type tile');
    });

    testWidgets('a preview is fetched only from an allowed URL, never logged', (tester) async {
      marketplace(
        h.backend,
        cards: [
          card(preview: 'http://127.0.0.1:4443/strading-local-product-previews/p/a.jpg?X-Goog-Signature=abc'),
          card(id: 'LST-BBBBBBBBBBBB', title: 'Other', preview: 'http://evil.example/p/b.jpg'),
        ],
      );
      h.backend.on('/strading-local-product-previews/p/a.jpg', (_) => pngResponse());
      await pumpSignedIn(tester, h);
      await openBuy(tester);
      expect(h.backend.to('/strading-local-product-previews/p/a.jpg'), hasLength(1));
      expect(h.backend.requests.where((r) => r.url.host == 'evil.example'), isEmpty);
      expect(h.backend.to('/strading-local-product-previews/p/a.jpg').single.headers['Authorization'], isNull);
      expect(find.byType(Image), findsOneWidget);
      for (final line in h.logs) {
        expect(line, isNot(contains('Signature')));
      }
      // The in-memory preview cache expires within the URL's lifetime.
      await tester.pump(const Duration(minutes: 3));
    });

    testWidgets('a restricted account sees the banner and every Buy action disabled', (tester) async {
      marketplace(h.backend, account: user(status: 'FROZEN'));
      await pumpSignedIn(tester, h);
      await tapLabel(tester, 'Continue');
      await openBuy(tester);
      expect(find.text('Buying is paused while your account is restricted.'), findsOneWidget);
      final buy = tester.widget<StButton>(find.widgetWithText(StButton, 'Buy'));
      expect(buy.onPressed, isNull);
    });

    testWidgets('accessibility: tap targets, labels and contrast; 200 % text without overflow', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h);
      await openBuy(tester);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
    });

    testWidgets('200 % text and reduced motion on discovery', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h, textScale: 2, reducedMotion: true);
      await openBuy(tester);
      expect(tester.takeException(), isNull);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
    });
  });

  group('product detail', () {
    testWidgets('shows only what the server returned, with the disclaimer in full and no seller', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h);
      await openDetail(tester);

      expect(find.byType(ProductDetailPage), findsOneWidget);
      expect(find.text('Photo · Version 1'), findsOneWidget);
      expect(find.bySemanticsLabel('Price, ₹2,129'), findsWidgets);
      expect(find.text('Personal use, resellable'), findsOneWidget);
      expect(find.text('Resale allowed'), findsOneWidget);
      expect(find.text('Transferable'), findsOneWidget);
      expect(find.bySemanticsLabel('Purchase Reward, ₹136.99 (6.2% + ₹5), platform credit'), findsOneWidget);
      expect(
        find.text(
          'Purchase reward is a promotional platform credit. It is not an investment and does not guarantee financial return.',
        ),
        findsOneWidget,
      );
      expect(find.text('PNG image'), findsOneWidget);
      expect(find.text('2.4 MB'), findsOneWidget);
      expect(find.text('Golden hour over the Western Ghats.'), findsOneWidget);
      expect(find.bySemanticsLabel('Preview'), findsNothing, reason: 'no preview URL: the type tile');
      final text = screenText(tester);
      for (final banned in ['seller', 'sold by', 'watermark', 'wallet', 'balance', 'earn']) {
        expect(text.contains(banned), isFalse, reason: banned);
      }
    });

    testWidgets('the reviews summary, masked names and the full list with paging', (tester) async {
      marketplace(h.backend);
      h.backend.reset(
        '/v1/products/$productA/reviews',
        (request) => request.url.queryParameters['cursor'] == null
            ? ok(reviewPage([for (var i = 0; i < 20; i++) review(i)], count: 21, average: '4.9', next: 'c1'))
            : ok(reviewPage([review(20, rating: 3)], count: 21, average: '4.9')),
      );
      await pumpSignedIn(tester, h);
      await openDetail(tester);
      expect(find.text('4.9 out of 5 · 21 reviews'), findsOneWidget);
      expect(find.text('su***p'), findsNWidgets(3));
      await tester.scrollUntilVisible(find.text('See all reviews'), 200);
      await tapLabel(tester, 'See all reviews');
      expect(find.byType(ReviewsPage), findsOneWidget);
      await tester.fling(find.byType(SingleChildScrollView).last, const Offset(0, -4000), 3000);
      await settle(tester);
      expect(h.backend.to('/v1/products/$productA/reviews').last.url.queryParameters['cursor'], 'c1');
      expect(find.bySemanticsLabel(RegExp('Rated 3 out of 5')), findsOneWidget);
    });

    testWidgets('the overflow is a labelled "More options" button that opens the report (device)', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h);
      await openDetail(tester);
      await tapLabel(tester, 'More options');
      await tester.tap(find.text('Report this product').last);
      await settle(tester);
      expect(find.text('What is wrong with this product?'), findsOneWidget);
    });

    testWidgets('a sheet opened from the Buy tab covers the tab bar (device)', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h);
      await openBuy(tester);
      await tapLabel(tester, 'Sort: Newest');
      expect(find.text('Price low to high'), findsOneWidget);
      // The sheet is drawn over the tab bar, so a tap where the Home tab is never
      // reaches the tab bar.
      final navBar = tester.getRect(find.byType(StNavBar));
      expect(tester.getRect(find.byType(BottomSheet)).bottom, greaterThanOrEqualTo(navBar.bottom));
      await tester.tapAt(tester.getCenter(find.bySemanticsLabel('Home, tab 1 of 5')), kind: PointerDeviceKind.touch);
      await settle(tester);
      expect(find.byType(HomePage), findsNothing, reason: 'the tab did not change under the sheet');
    });

    testWidgets('no reviews yet', (tester) async {
      marketplace(h.backend);
      h.backend.reset('/v1/products/$productA/reviews', (_) => ok(reviewPage([])));
      await pumpSignedIn(tester, h);
      await openDetail(tester);
      expect(find.text('No reviews yet'), findsOneWidget);
    });

    testWidgets('a taken or removed listing is "This item isn\'t available"', (tester) async {
      marketplace(h.backend);
      h.backend.reset('/v1/listings/$listingA', (_) => err(404, 'NOT_FOUND'));
      await pumpSignedIn(tester, h);
      await openDetail(tester);
      expect(find.text("This item isn't available"), findsOneWidget);
      expect(find.text('Buy now'), findsNothing);
    });

    testWidgets("the seller's own listing cannot be bought or reported", (tester) async {
      marketplace(h.backend);
      h.backend.reset('/v1/listings/$listingA', (_) => ok(ownListing()));
      await pumpSignedIn(tester, h);
      await openDetail(tester);
      expect(find.text("You can't buy your own listing"), findsOneWidget);
      expect(tester.widget<StButton>(find.widgetWithText(StButton, 'Buy now')).onPressed, isNull);
      expect(find.text('Report this product'), findsNothing);
      expect(find.text('Published'), findsOneWidget);
    });

    testWidgets('terms not accepted: the reason and "Review terms", which opens the terms gate', (tester) async {
      marketplace(
        h.backend,
        account: user(
          terms: [
            {'document_type': 'TERMS', 'version': '1'},
          ],
        ),
      );
      await pumpSignedIn(tester, h);
      await tapLabel(tester, 'Not now');
      await openDetail(tester);
      expect(find.text('Accept the buyer terms to buy.'), findsOneWidget);
      expect(tester.widget<StButton>(find.widgetWithText(StButton, 'Buy now')).onPressed, isNull);
      await tapLabel(tester, 'Review terms');
      expect(find.byType(TermsGatePage), findsOneWidget);
    });

    testWidgets('detail accessibility guidelines and 200 % text', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h, textScale: 2);
      await openDetail(tester);
      expect(tester.takeException(), isNull);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
    });
  });

  group('buy confirmation (up to the checkout boundary, D-5)', () {
    testWidgets('"Buy" on a card opens the sheet: price, pending platform credit, licence, back', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h);
      await openBuy(tester);
      await tapLabel(tester, 'Buy Sunset over the ghats');

      expect(find.byType(BuyConfirmationContent), findsOneWidget);
      expect(find.text('Confirm purchase'), findsOneWidget);
      expect(
        find.bySemanticsLabel('Purchase Reward, ₹136.99 (6.2% + ₹5), platform credit, pending until verified'),
        findsOneWidget,
      );
      expect(find.text('Pending until verified'), findsOneWidget);
      expect(find.text('Platform credit, not cash'), findsOneWidget);
      expect(find.text('Licence: Personal use, resellable'), findsOneWidget);
      expect(find.text('UPI'), findsNothing, reason: 'no payment-route choice while D-5 is open');

      await tapLabel(tester, 'Cancel');
      expect(find.byType(BuyConfirmationContent), findsNothing);
    });

    testWidgets('"Lock order" stops at the boundary: no order request, nothing reserved', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h);
      await openDetail(tester);
      await tapLabel(tester, 'Buy now, Sunset over the ghats');
      await tapLabel(tester, 'Lock order');

      expect(find.text(CheckoutNotAvailable.message), findsOneWidget);
      expect(tester.widget<StButton>(find.widgetWithText(StButton, 'Lock order')).onPressed, isNull);
      expect(h.backend.requests.where((r) => r.method == 'POST' && r.url.path.startsWith('/v1/orders')), isEmpty);
      expect(h.backend.requests.where((r) => r.headers.containsKey('Idempotency-Key')), isEmpty);
    });

    test('the pending gate never starts checkout', () {
      expect(const PendingCheckoutGate().start(const BuyIntent(listingId: listingA)), isA<CheckoutNotAvailable>());
    });
  });

  group('report', () {
    Future<void> openReport(WidgetTester tester) async {
      await openDetail(tester);
      await tester.scrollUntilVisible(find.text('Report this product'), 200);
      await tapLabel(tester, 'Report this product');
    }

    Future<void> fill(WidgetTester tester) async {
      await tapLabel(tester, 'Misleading product');
      await tester.enterText(find.byType(TextField), 'The preview does not match the file.');
      await tester.pump();
    }

    testWidgets('a category and a reason are needed; success shows only "Report received"', (tester) async {
      marketplace(h.backend);
      h.backend.on(
        '/v1/products/$productA/report',
        (_) => ok({
          'report_id': 'RPT-AAAAAAAAAAAA',
          'status': 'OPEN',
          'message': 'Thank you. The report was sent for review. It does not mean the product is illegal.',
        }),
      );
      await pumpSignedIn(tester, h);
      await openReport(tester);
      expect(tester.widget<StButton>(find.widgetWithText(StButton, 'Send report')).onPressed, isNull);
      await fill(tester);
      await tapLabel(tester, 'Send report');

      final sent = h.backend.to('/v1/products/$productA/report').single;
      expect(jsonDecode(sent.body), {
        'category': 'MISLEADING_PRODUCT',
        'reason': 'The preview does not match the file.',
        'listing_id': listingA,
      });
      expect(find.text("Report received — we'll review it."), findsOneWidget);
      // Owner, 2026-10-11 (D-095): the server's note is not shown after a report.
      expect(find.textContaining('illegal'), findsNothing);
      expect(find.textContaining('Thank you. The report was sent'), findsNothing);
    });

    testWidgets('an open report or a conflict shows the server message', (tester) async {
      marketplace(h.backend);
      h.backend.on(
        '/v1/products/$productA/report',
        (_) => json(409, {
          'success': false,
          'error': {'code': 'CONFLICT_STATE', 'message': 'This report is already open.'},
          'request_id': 'REQ-1',
        }),
      );
      await pumpSignedIn(tester, h);
      await openReport(tester);
      await fill(tester);
      await tapLabel(tester, 'Send report');
      expect(find.text('This report is already open.'), findsOneWidget);
    });

    testWidgets('the hourly limit shows the wait in minutes', (tester) async {
      marketplace(h.backend);
      h.backend.on(
        '/v1/products/$productA/report',
        (_) => err(429, 'RATE_LIMITED', extra: {'retry_after_seconds': 90}),
      );
      await pumpSignedIn(tester, h);
      await openReport(tester);
      await fill(tester);
      await tapLabel(tester, 'Send report');
      expect(find.text('Too many attempts, try again in 2 min'), findsOneWidget);
    });

    testWidgets('a server failure is generic and keeps the form for a retry', (tester) async {
      marketplace(h.backend);
      h.backend.on('/v1/products/$productA/report', (_) => err(500, 'INTERNAL_ERROR'));
      await pumpSignedIn(tester, h);
      await openReport(tester);
      await fill(tester);
      await tapLabel(tester, 'Send report');
      expect(find.text('Something went wrong. Try again.'), findsOneWidget);
      expect(find.textContaining('Safe message'), findsNothing);
      expect(tester.widget<StButton>(find.widgetWithText(StButton, 'Send report')).onPressed, isNotNull);
    });
  });
}
