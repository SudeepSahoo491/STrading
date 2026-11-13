import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:strading/app/routes.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/messages/data/message_models.dart';
import 'package:strading/features/messages/presentation/message_box_page.dart';
import 'package:strading/features/sell/presentation/my_listings_page.dart';
import 'package:strading/features/support/presentation/customer_care_pages.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';
import '../support/support_fakes.dart';
import 'message_fakes.dart';

void main() {
  late AuthHarness h;

  setUp(() => h = AuthHarness());
  tearDown(() => h.dispose());

  Future<void> go(WidgetTester tester, String location) async {
    GoRouter.of(tester.element(find.byType(Scaffold).last)).go(location);
    await settle(tester);
  }

  int countsRead() => h.backend.to('/v1/notifications').where((r) => r.url.queryParameters['limit'] == '1').length;

  group('The Message Box button', () {
    testWidgets('every tab root has it, with the server unread count announced', (tester) async {
      messages(h.backend, unread: 3);
      await pumpSignedIn(tester, h);
      for (final tab in [
        'Home, tab 1 of 5',
        'Buy, tab 2 of 5',
        'Sell, tab 3 of 5',
        'Team, tab 4 of 5',
        'My, tab 5 of 5',
      ]) {
        await tapLabel(tester, tab);
        expect(find.bySemanticsLabel('Message Box, 3 unread'), findsOneWidget, reason: tab);
        expect(find.text('3'), findsOneWidget, reason: tab);
      }
      await tapLabel(tester, 'Message Box, 3 unread');
      expect(find.byType(MessageBoxPage), findsOneWidget);
    });

    testWidgets('no unread messages: no badge, the plain label', (tester) async {
      messages(h.backend, unread: 0);
      await pumpSignedIn(tester, h);
      expect(find.bySemanticsLabel('Message Box'), findsOneWidget);
      expect(find.byType(StBadge), findsNothing);
    });

    testWidgets('a failed count shows no number rather than a guess', (tester) async {
      messages(h.backend);
      h.backend.reset('/v1/notifications', (_) => err(500, 'INTERNAL_ERROR'));
      await pumpSignedIn(tester, h);
      expect(find.byType(StBadge), findsNothing);
      expect(find.bySemanticsLabel('Message Box'), findsOneWidget);
    });

    testWidgets('the count is read again when the app resumes and when the connection returns; no polling', (
      tester,
    ) async {
      messages(h.backend, unread: 1);
      await pumpSignedIn(tester, h);
      final first = countsRead();
      await tester.pump(const Duration(minutes: 5));
      expect(countsRead(), first, reason: 'no timer polls the count');
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await settle(tester);
      expect(countsRead(), first + 1);

      h.backend.offline = true;
      await tester.drag(find.byType(Scrollable).first, const Offset(0, 300));
      await settle(tester);
      await tester.pump(const Duration(seconds: 10));
      h.backend.offline = false;
      await tester.drag(find.byType(Scrollable).first, const Offset(0, 300));
      await settle(tester);
      await tester.pump(const Duration(seconds: 3));
      expect(countsRead(), greaterThan(first + 1));
    });
  });

  group('The inbox', () {
    testWidgets('rows are the server messages with title, body, time, unread state and Edited', (tester) async {
      messages(
        h.backend,
        items: [
          supportAlert(1),
          notificationBody(
            2,
            kind: 'ALERT',
            category: 'ALERT',
            template: 'ADMIN_ALERT',
            title: 'Refund instruction',
            body: 'Refund ₹299 for order ORD-AAAAAAAAAAAA.',
            target: null,
            edited: true,
            read: true,
          ),
        ],
      );
      await pumpSignedIn(tester, h);
      await go(tester, Routes.messageBox);
      expect(find.text('Evidence requested'), findsOneWidget);
      expect(find.text('Customer Care asks for the payment screenshot in your ticket.'), findsOneWidget);
      expect(find.text('Refund instruction'), findsOneWidget);
      expect(find.textContaining('Edited'), findsOneWidget);
      expect(find.byKey(const ValueKey('unread-dot')), findsOneWidget);
      expect(
        find.bySemanticsLabel(RegExp(r'^Unread\. Evidence requested\. .*\. Opens the Customer Care ticket$')),
        findsOneWidget,
      );
      expect(find.bySemanticsLabel(RegExp(r'^Refund instruction\. .*\. Edited$')), findsOneWidget);
      // One list for V1 (C-8 amended, D-102): no section tabs.
      expect(find.text('Orders'), findsNothing);
      expect(find.text('Security'), findsNothing);
    });

    testWidgets('every category is in one chronological list, newest first, with no section filter (C-8, D-102)', (
      tester,
    ) async {
      const kinds = [
        ('ORDER', 'PRODUCT_SOLD', 'Product sold'),
        ('PAYMENT', 'PAYMENT_FAILED', 'Payment failed'),
        ('REWARD', 'PURCHASE_REWARD_ADDED', 'Purchase reward added'),
        ('BEHAVIOUR', 'BEHAVIOUR_POINTS_DECREASED', 'Behaviour points changed'),
        ('REPORT', 'REPORT_RESOLVED', 'Report resolved'),
        ('SUPPORT', 'ADDITIONAL_EVIDENCE_REQUIRED', 'Additional evidence required'),
        ('SECURITY', 'ACCOUNT_SECURITY_ALERT', 'Security alert'),
        ('LISTING', 'LISTING_APPROVED', 'Listing approved'),
        ('ACCOUNT', 'ACCOUNT_RESTRICTED', 'Account restricted'),
        ('REFUND', 'REFUND_CASE_OPENED', 'Refund case opened'),
      ];
      messages(
        h.backend,
        items: [
          for (var i = 0; i < kinds.length; i++)
            notificationBody(i + 1, category: kinds[i].$1, template: kinds[i].$2, title: kinds[i].$3, target: null),
          notificationBody(
            11,
            kind: 'ANNOUNCEMENT',
            category: 'ANNOUNCEMENT',
            template: 'MAINTENANCE',
            title: 'Maintenance tonight',
            target: null,
          ),
        ],
      );
      await pumpSignedIn(tester, h, size: const Size(390, 2400));
      await go(tester, Routes.messageBox);
      double y(String title) => tester.getTopLeft(find.text(title)).dy;
      for (var i = 0; i < kinds.length; i++) {
        expect(find.text(kinds[i].$3), findsOneWidget, reason: kinds[i].$1);
        if (i > 0) expect(y(kinds[i - 1].$3), lessThan(y(kinds[i].$3)), reason: 'server order');
      }
      expect(find.text('Maintenance tonight'), findsOneWidget);
      final pages = h.backend.to('/v1/notifications').where((r) => r.url.queryParameters['limit'] != '1');
      for (final request in pages) {
        expect(request.url.queryParameters.keys, isNot(contains('category')));
        expect(request.url.queryParameters.keys, isNot(contains('section')));
      }
    });

    testWidgets('an announcement at the top of a long list is not washed out by the card highlight', (tester) async {
      messages(
        h.backend,
        items: [
          notificationBody(
            1,
            kind: 'ANNOUNCEMENT',
            category: 'ANNOUNCEMENT',
            template: 'ANNOUNCEMENT',
            title: 'Local announcement',
            body: 'Maintenance tonight.',
            target: null,
          ),
          for (var i = 2; i <= 20; i++) notificationBody(i, target: null),
        ],
      );
      await pumpSignedIn(tester, h, size: const Size(390, 2400));
      await go(tester, Routes.messageBox);
      final title = find.text('Local announcement');
      // The grouped list card paints its clay highlight over the rows (a foreground gradient).
      final card = find.ancestor(of: title, matching: find.byType(ClaySurface)).first;
      final surface = tester.widget<AnimatedContainer>(
        find.descendant(of: card, matching: find.byType(AnimatedContainer)).first,
      );
      final gradient = (surface.foregroundDecoration! as BoxDecoration).gradient! as LinearGradient;
      final rect = tester.getRect(card);
      final stops = gradient is ClayBands ? ClayBands.stopsFor(rect.height) : gradient.stops!;
      final band = stops[1] * rect.height;
      expect(rect.height, greaterThan(1000));
      expect(band, lessThanOrEqualTo(ClayBands.maxBand));
      expect(tester.getTopLeft(title).dy - rect.top, greaterThan(band), reason: 'the highlight ends above the text');
      // The announcement's own colours are the readable text tokens on the Cyprus container.
      const colors = AppColors.light;
      expect(tester.widget<Text>(title).style!.color, colors.textPrimary);
      expect(tester.widget<Text>(find.text('Maintenance tonight.')).style!.color, colors.textSecondary);
    });

    testWidgets('empty, error with retry, and offline are distinct', (tester) async {
      messages(h.backend, items: []);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.messageBox);
      expect(find.text(MessageText.emptyTitle), findsOneWidget);

      h.backend.reset('/v1/notifications', (request) {
        if (request.url.queryParameters['limit'] == '1') return ok(inboxPage([]));
        return err(500, 'INTERNAL_ERROR');
      });
      await tester.drag(find.byType(Scrollable).first, const Offset(0, 300));
      await settle(tester);
      expect(find.text('Something went wrong. Try again.'), findsOneWidget);
      expect(find.text(MessageText.emptyTitle), findsNothing);

      h.backend.offline = true;
      await tapLabel(tester, 'Retry');
      await tester.pump(const Duration(seconds: 3));
      await settle(tester);
      expect(find.text("You're offline"), findsWidgets);

      h.backend.offline = false;
      h.backend.reset('/v1/notifications', (_) => ok(inboxPage([notificationBody(1)], unread: 1)));
      await tapLabel(tester, 'Try again');
      expect(find.text('Payment verified'), findsOneWidget);
    });

    testWidgets('pages follow the server cursor in order, without repeating a message', (tester) async {
      messages(h.backend);
      h.backend.reset('/v1/notifications', (request) {
        final query = request.url.queryParameters;
        if (query['limit'] == '1') return ok(inboxPage([], unread: 0));
        if (query['cursor'] == null) {
          return ok(
            inboxPage([for (var i = 1; i <= 20; i++) notificationBody(i, title: 'Message $i', read: true)], next: 'c2'),
          );
        }
        // The second page repeats the last item of the first one.
        return ok(
          inboxPage([
            notificationBody(20, title: 'Message 20', read: true),
            notificationBody(21, title: 'Message 21', read: true),
          ]),
        );
      });
      await pumpSignedIn(tester, h);
      await go(tester, Routes.messageBox);
      await tester.scrollUntilVisible(find.text('Message 21'), 400, scrollable: find.byType(Scrollable).first);
      await settle(tester);
      expect(find.text('Message 20'), findsOneWidget);
      expect(find.text('Message 21'), findsOneWidget);
      expect(h.backend.to('/v1/notifications').last.url.queryParameters['cursor'], 'c2');
      final y20 = tester.getTopLeft(find.text('Message 20')).dy;
      final y21 = tester.getTopLeft(find.text('Message 21')).dy;
      expect(y20, lessThan(y21));
    });

    testWidgets('an unknown category or a malformed message shows the error state, not a crash', (tester) async {
      messages(h.backend, items: [notificationBody(1, category: 'LOTTERY')]);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.messageBox);
      expect(find.text('Something went wrong. Try again.'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  });

  group('Opening a message', () {
    testWidgets('a support alert opens its ticket; it becomes read only after the server confirms', (tester) async {
      messages(h.backend, unread: 1, items: [supportAlert(1)]);
      h.backend.on(
        '/v1/notifications/NTF-000000000001/read',
        (_) => ok({'notification_id': 'NTF-000000000001', 'read': true}),
      );
      await pumpSignedIn(tester, h);
      await go(tester, Routes.messageBox);
      final before = countsRead();
      h.backend.reset('/v1/notifications', (request) {
        if (request.url.queryParameters['limit'] == '1') return ok(inboxPage([], unread: 0));
        return ok(inboxPage([supportAlert(1)], unread: 1));
      });
      await tester.tap(find.text('Evidence requested').first);
      await settle(tester);
      expect(find.byType(TicketThreadPage), findsOneWidget);
      expect(find.text('Thanks. Please share the payment screenshot.'), findsOneWidget);
      expect(h.backend.to('/v1/notifications/NTF-000000000001/read'), hasLength(1));
      expect(countsRead(), greaterThan(before), reason: 'the badge is read again from the server');
      await tester.binding.handlePopRoute();
      await settle(tester);
      expect(find.byType(MessageBoxPage), findsOneWidget);
      expect(find.byKey(const ValueKey('unread-dot')), findsNothing);
    });

    testWidgets('a failed read leaves the message unread and still opens it', (tester) async {
      messages(h.backend, items: [supportAlert(1)]);
      h.backend.on('/v1/notifications/NTF-000000000001/read', (_) => err(500, 'INTERNAL_ERROR'));
      await pumpSignedIn(tester, h);
      await go(tester, Routes.messageBox);
      await tester.tap(find.text('Evidence requested').first);
      await settle(tester);
      expect(find.byType(TicketThreadPage), findsOneWidget);
      await tester.binding.handlePopRoute();
      await settle(tester);
      expect(find.byKey(const ValueKey('unread-dot')), findsOneWidget);
    });

    testWidgets('an inaccessible ticket shows the safe not-available state', (tester) async {
      messages(h.backend, items: [supportAlert(1)]);
      h.backend.on(
        '/v1/notifications/NTF-000000000001/read',
        (_) => ok({'notification_id': 'NTF-000000000001', 'read': true}),
      );
      h.backend.reset('/v1/support/tickets/$ticketA', (_) => err(404, 'NOT_FOUND'));
      await pumpSignedIn(tester, h);
      await go(tester, Routes.messageBox);
      await tester.tap(find.text('Evidence requested').first);
      await settle(tester);
      expect(find.byType(TicketThreadPage), findsOneWidget);
      expect(find.text("This item isn't available"), findsOneWidget);
    });

    testWidgets('targets without a screen, and malformed IDs, stay in the Message Box', (tester) async {
      messages(
        h.backend,
        items: [
          notificationBody(
            1,
            category: 'ORDER',
            template: 'PAYMENT_VERIFIED',
            title: 'Payment verified',
            target: {'type': 'REPORT', 'id': 'RPT-AAAAAAAAAAAA'},
          ),
          notificationBody(2, title: 'Injected', target: {'type': 'TICKET', 'id': '../../admin'}),
          notificationBody(3, title: 'Web link', target: {'type': 'TICKET', 'id': 'https://evil.example'}),
        ],
      );
      for (final n in [1, 2, 3]) {
        final id = 'NTF-${'$n'.padLeft(12, '0')}';
        h.backend.on('/v1/notifications/$id/read', (_) => ok({'notification_id': id, 'read': true}));
      }
      await pumpSignedIn(tester, h);
      await go(tester, Routes.messageBox);
      for (final title in ['Payment verified', 'Injected', 'Web link']) {
        await tester.tap(find.text(title));
        await settle(tester);
        expect(find.byType(MessageBoxPage), findsOneWidget, reason: title);
        expect(find.byType(TicketThreadPage), findsNothing, reason: title);
      }
      expect(h.backend.to('/v1/notifications/NTF-000000000001/read'), hasLength(1));
    });

    testWidgets('a listing message opens the seller listing', (tester) async {
      messages(
        h.backend,
        items: [
          notificationBody(
            1,
            category: 'LISTING',
            template: 'LISTING_APPROVED',
            title: 'Listing update',
            target: {'type': 'LISTING', 'id': 'LST-AAAAAAAAAAAA'},
          ),
        ],
      );
      h.backend.on(
        '/v1/notifications/NTF-000000000001/read',
        (_) => ok({'notification_id': 'NTF-000000000001', 'read': true}),
      );
      await pumpSignedIn(tester, h);
      await go(tester, Routes.messageBox);
      await tester.tap(find.text('Listing update'));
      await settle(tester);
      expect(find.byType(SellerListingPage), findsOneWidget);
    });
  });

  test('the destination table accepts only existing screens and exact public IDs', () {
    expect(messageDestination(null), isNull);
    expect(
      messageDestination(const NotificationTarget(type: TargetType.ticket, id: ticketA)),
      Routes.mySupportTicket(ticketA),
    );
    expect(
      messageDestination(const NotificationTarget(type: TargetType.product, id: 'PRD-AAAAAAAAAAAA')),
      Routes.sellProduct('PRD-AAAAAAAAAAAA'),
    );
    expect(
      messageDestination(const NotificationTarget(type: TargetType.order, id: 'ORD-AAAAAAAAAAAA')),
      Routes.order('ORD-AAAAAAAAAAAA'),
    );
    expect(
      messageDestination(const NotificationTarget(type: TargetType.refund, id: 'RFD-AAAAAAAAAAAA')),
      Routes.myRefund('RFD-AAAAAAAAAAAA'),
    );
    expect(messageDestination(const NotificationTarget(type: TargetType.order, id: '../../admin')), isNull);
    for (final type in [TargetType.report, TargetType.caseFile, TargetType.review]) {
      expect(
        messageDestination(NotificationTarget(type: type, id: 'ORD-AAAAAAAAAAAA')),
        isNull,
        reason: type.code,
      );
    }
    expect(messageDestination(const NotificationTarget(type: TargetType.ticket, id: 'PRD-AAAAAAAAAAAA')), isNull);
    expect(messageDestination(const NotificationTarget(type: TargetType.ticket, id: 'TKT-AAAAAAAAAAAA/../x')), isNull);
  });

  group('Layouts', () {
    for (final (name, size, scale) in [
      ('small phone at 200 % text', const Size(360, 640), 2.0),
      ('landscape', const Size(844, 390), 1.0),
      ('tablet', const Size(1024, 1366), 1.3),
    ]) {
      testWidgets('the inbox renders without overflow: $name', (tester) async {
        messages(h.backend, unread: 120);
        await pumpSignedIn(tester, h, size: size, textScale: scale);
        expect(find.text('99+'), findsWidgets);
        await go(tester, Routes.messageBox);
        expect(find.byType(MessageBoxPage), findsOneWidget);
        expect(tester.takeException(), isNull);
      });
    }
  });
}
