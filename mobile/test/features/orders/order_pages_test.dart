import 'dart:convert';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/app/routes.dart';
import 'package:strading/core/security/platform_security.dart';
import 'package:strading/features/orders/application/order_providers.dart';
import 'package:strading/features/orders/presentation/order_page.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';

const String _path = '/v1/orders/$orderA';

void main() {
  late AuthHarness h;

  setUp(() {
    h = AuthHarness();
    marketplace(h.backend);
  });

  tearDown(() => h.dispose());

  Future<void> open(WidgetTester tester, Map<String, Object?> order, {String? route}) async {
    h.backend.on(_path, (_) => ok(order));
    await pumpSignedIn(tester, h);
    await go(tester, route ?? Routes.order(orderA));
    await tester.pump(const Duration(seconds: 1));
  }

  group('parseRupees', () {
    test('reads whole rupees and paise without any float', () {
      expect(parseRupees('1000'), 100000);
      expect(parseRupees('1,000'), 100000);
      expect(parseRupees('999.5'), 99950);
      expect(parseRupees('999.05'), 99905);
    });

    test('refuses anything that is not a plain amount', () {
      expect(parseRupees(''), isNull);
      expect(parseRupees('0'), isNull);
      expect(parseRupees('abc'), isNull);
      expect(parseRupees('1.234'), isNull);
      expect(parseRupees('-5'), isNull);
    });
  });

  group('buyer', () {
    testWidgets('sees the exact amount, frozen details and the countdown', (tester) async {
      await open(tester, orderJson());
      expect(find.text('Pay exactly'), findsOneWidget);
      expect(find.text('₹2,129'), findsWidgets);
      expect(find.text('seller@upi'), findsOneWidget);
      expect(find.text('Order locked for you'), findsOneWidget);
      expect(find.text(OrderText.iHavePaid), findsOneWidget);
      await tester.scrollUntilVisible(find.text('Cancel order'), 300, scrollable: find.byType(Scrollable).first);
      expect(find.text('Cancel order'), findsOneWidget);
    });

    testWidgets('D-155: the amount has its own copy field, in the form a UPI app accepts', (tester) async {
      await open(tester, orderJson());
      expect(find.text('Amount to pay'), findsOneWidget);
      expect(find.text('2129'), findsOneWidget);
      expect(upiAmount(212950), '2129.50');
      expect(upiAmount(10100), '101');
      // The UPI route keeps the page protected from screenshots.
      expect(find.byType(SecureScreen), findsOneWidget);
    });

    testWidgets('D-155: the QR route can be screenshotted and offers Save QR to phone', (tester) async {
      final order = orderJson();
      await open(tester, {
        ...order,
        'payment_route': 'QR',
        'instruction': {
          ...(order['instruction']! as Map<String, Object?>),
          'route': 'QR',
          'qr_url': 'https://storage.googleapis.com/previews/qr.png?X-Goog-Signature=redacted',
        },
      });
      expect(find.byType(SecureScreen), findsNothing);
      await tester.scrollUntilVisible(find.text('Save QR to phone'), 200, scrollable: find.byType(Scrollable).first);
      expect(find.text('Save QR to phone'), findsOneWidget);
    });

    testWidgets('never sees a success before the server completes the order', (tester) async {
      await open(
        tester,
        orderJson(
          status: 'AWAITING_SELLER_EVIDENCE',
          nextAction: 'WAIT_FOR_SELLER',
          message: 'Payment evidence submitted. Verification pending.',
          instruction: null,
          buyerEvidence: 'ACCEPTED',
        ),
      );
      expect(find.text('Payment evidence submitted. Verification pending.'), findsOneWidget);
      await tester.scrollUntilVisible(
        find.text(OrderText.afterEvidenceNote),
        300,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.text(OrderText.afterEvidenceNote), findsOneWidget);
      expect(find.text('Ask for help'), findsOneWidget); // the seller has not answered: Customer Care
      await tester.scrollUntilVisible(
        find.text('Pending until verification'),
        300,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.text('Pending until verification'), findsOneWidget);
      expect(find.textContaining('Successful'), findsNothing);
      expect(find.text(OrderText.iHavePaid), findsNothing);
      expect(find.text('Cancel order'), findsNothing, reason: 'cancel ends once evidence is in (D-055)');
    });

    testWidgets('an underpayment shows the remaining amount and the same details', (tester) async {
      await open(
        tester,
        orderJson(
          status: 'UNDER_REVIEW',
          nextAction: 'PAY_REMAINING_AMOUNT',
          reviewCaseId: 'PRC-AAAAAAAAAAAA',
          shortfall: money(10000, '₹100'),
        ),
      );
      expect(find.text('Pay the remaining amount'), findsOneWidget);
      expect(find.text('₹100'), findsWidgets);
      expect(find.text('seller@upi'), findsOneWidget);
      expect(find.text('Add evidence of the remaining payment'), findsOneWidget);
    });

    testWidgets('a held mismatch offers help, and the request is sent once', (tester) async {
      h.backend.on(
        '$_path/verification/request',
        (_) => ok({
          'order_id': orderA,
          'status': 'VERIFYING',
          'message': 'Help requested. Staff will review the payment details.',
          'buyer_evidence_status': 'ACCEPTED',
          'seller_evidence_status': 'ACCEPTED',
          'next_action': 'WAIT_FOR_VERIFICATION',
        }),
      );
      await open(tester, orderJson(status: 'VERIFYING', nextAction: 'REQUEST_HELP', instruction: null));
      await tapLabel(tester, 'Ask for help');
      await tester.pump(const Duration(seconds: 1));
      expect(h.backend.to('$_path/verification/request'), hasLength(1));
      expect(h.backend.to('$_path/verification/request').single.headers['Idempotency-Key'], isNotEmpty);
    });

    testWidgets('an expired order offers a help path without reopening it', (tester) async {
      await open(
        tester,
        orderJson(
          status: 'EXPIRED',
          nextAction: 'NONE',
          message: 'The time to pay for this order has ended.',
          instruction: null,
        ),
      );
      await tester.scrollUntilVisible(
        find.text(OrderText.paidAfterExpiryAction),
        300,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.text(OrderText.paidAfterExpiry), findsOneWidget);
      expect(find.text(OrderText.iHavePaid), findsNothing);
      await tapLabel(tester, OrderText.paidAfterExpiryAction);
      expect(find.text('New ticket'), findsWidgets);
    });

    testWidgets('completion comes only from the server and opens Owned Things', (tester) async {
      await open(
        tester,
        orderJson(
          status: 'COMPLETED',
          nextAction: 'OPEN_OWNED_ITEM',
          message: 'Purchase completed.',
          instruction: null,
        ),
      );
      expect(find.text('Open in Owned Things'), findsOneWidget);
    });
  });

  group('evidence form', () {
    testWidgets('nothing is pre-filled, and an incomplete form sends nothing', (tester) async {
      await open(tester, orderJson(), route: Routes.orderEvidence(orderA));
      expect(find.text('2129'), findsNothing, reason: 'the amount is the customer\'s own statement');
      await tapLabel(tester, 'Submit evidence');
      await tester.pump(const Duration(milliseconds: 200));
      expect(find.text('Enter the reference from your payment app'), findsOneWidget);
      expect(find.text('Enter the amount, for example 1000'), findsOneWidget);
      expect(find.text('Add the payment screenshot'), findsOneWidget);
      expect(h.backend.to('$_path/buyer-payment-evidence'), isEmpty);
    });
  });

  group('seller', () {
    testWidgets('types no amount: it is read from the screenshot', (tester) async {
      await open(
        tester,
        orderJson(role: 'SELLER', status: 'AWAITING_SELLER_EVIDENCE', nextAction: 'SUBMIT_EVIDENCE', instruction: null),
        route: Routes.orderEvidence(orderA),
      );
      expect(find.text('Amount received'), findsNothing);
      expect(find.text('Amount paid'), findsNothing);
      await tapLabel(tester, 'Submit evidence');
      await tester.pump(const Duration(milliseconds: 200));
      expect(find.text('Enter the amount, for example 1000'), findsNothing);
      expect(find.text('Add the payment screenshot'), findsOneWidget);
    });

    testWidgets('sees the server deadline, the deduction rule and payment not received', (tester) async {
      await open(
        tester,
        orderJson(
          role: 'SELLER',
          status: 'AWAITING_SELLER_EVIDENCE',
          nextAction: 'SUBMIT_EVIDENCE',
          instruction: null,
          deadline: '2099-01-01T12:00:00Z',
          buyerEvidence: 'ACCEPTED',
        ),
      );
      expect(find.textContaining('Add your evidence before'), findsOneWidget);
      expect(find.text(OrderText.deductionRule), findsOneWidget);
      expect(find.text('Submit evidence'), findsOneWidget);
      expect(find.text('Payment not received'), findsOneWidget);
      expect(find.text('Cancel order'), findsNothing);
    });

    testWidgets('after the deadline, sees when late evidence opens and no submit button', (tester) async {
      await open(
        tester,
        orderJson(
          role: 'SELLER',
          status: 'AWAITING_SELLER_EVIDENCE',
          nextAction: 'WAIT_FOR_LATE_WINDOW',
          instruction: null,
          lateWindow: const {
            'state': 'NOT_YET',
            'opens_at': '2099-01-01T16:00:00Z',
            'closes_at': '2099-01-03T16:00:00Z',
            'note': 'Late evidence is always checked by our team before the sale completes.',
          },
        ),
      );
      expect(find.textContaining('You can send late evidence from'), findsOneWidget);
      expect(find.text('Submit evidence'), findsNothing);
    });

    testWidgets('inside the late window, sees its end and that the team checks it', (tester) async {
      await open(
        tester,
        orderJson(
          role: 'SELLER',
          status: 'AWAITING_SELLER_EVIDENCE',
          nextAction: 'SUBMIT_EVIDENCE',
          instruction: null,
          lateWindow: const {
            'state': 'LATE',
            'opens_at': '2099-01-01T16:00:00Z',
            'closes_at': '2099-01-03T16:00:00Z',
            'note': 'Late evidence is always checked by our team before the sale completes.',
          },
        ),
      );
      expect(find.textContaining('Send your late evidence before'), findsOneWidget);
      expect(find.text('Late evidence is always checked by our team before the sale completes.'), findsOneWidget);
      expect(find.text('Submit evidence'), findsOneWidget);
    });

    testWidgets('payment not received says it does not stop the deadline', (tester) async {
      h.backend.on('$_path/payment-not-received', (_) => ok({'order_id': orderA, 'statement': 'PAYMENT_NOT_RECEIVED'}));
      await open(
        tester,
        orderJson(role: 'SELLER', status: 'AWAITING_SELLER_EVIDENCE', nextAction: 'SUBMIT_EVIDENCE', instruction: null),
      );
      await tapLabel(tester, 'Payment not received');
      expect(find.text(OrderText.notReceivedExplain), findsOneWidget);
      await tapLabel(tester, 'Report payment not received');
      await tester.pump(const Duration(seconds: 1));
      expect(h.backend.to('$_path/payment-not-received'), hasLength(1));
    });
  });

  test('money never goes through jsonEncode as a float', () {
    expect(jsonEncode({'amount_paise': parseRupees('1000')}), '{"amount_paise":100000}');
  });
}
