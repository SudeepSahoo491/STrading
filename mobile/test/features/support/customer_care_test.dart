import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';
import 'package:strading/app/app.dart';
import 'package:strading/app/routes.dart';
import 'package:strading/core/files/document_picker.dart';
import 'package:strading/core/files/file_uploader.dart';
import 'package:strading/core/providers.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/my/presentation/my_page.dart';
import 'package:strading/features/sell/application/upload_flow.dart';
import 'package:strading/features/support/application/support_attachments.dart';
import 'package:strading/features/support/presentation/customer_care_pages.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';
import '../sell/sell_fakes.dart';
import 'support_fakes.dart';

void main() {
  late AuthHarness h;
  late FakeDocumentPicker picker;
  late FakeUploader uploader;

  setUp(() {
    picker = FakeDocumentPicker();
    uploader = FakeUploader();
    h = AuthHarness(
      overrides: [documentPickerProvider.overrideWithValue(picker), fileUploaderProvider.overrideWithValue(uploader)],
    );
  });
  tearDown(() => h.dispose());

  Future<void> openMy(WidgetTester tester) => tapLabel(tester, 'My, tab 5 of 5');

  Future<void> go(WidgetTester tester, String location) async {
    GoRouter.of(tester.element(find.byType(Scaffold).last)).go(location);
    await settle(tester);
  }

  Future<void> reveal(WidgetTester tester, Finder finder) async {
    await tester.scrollUntilVisible(finder, 200, scrollable: find.byType(Scrollable).first);
    await tester.pump();
  }

  Finder fab() => find.byType(StExtendedFab);

  Finder field(String label) => find.descendant(
    of: find.byWidgetPredicate((w) => w is StTextField && w.label == label),
    matching: find.byType(EditableText),
  );

  Future<void> typeInto(WidgetTester tester, String label, String text) async {
    final target = field(label);
    if (target.evaluate().isEmpty) {
      await reveal(tester, find.byWidgetPredicate((w) => w is StTextField && w.label == label));
    }
    await tester.ensureVisible(target);
    await tester.enterText(target, text);
    await tester.pump();
  }

  Future<void> openNewTicket(WidgetTester tester) async {
    await go(tester, Routes.mySupport);
    await tapLabel(tester, SupportText.newTicket);
    expect(find.byType(NewTicketPage), findsOneWidget);
  }

  Future<void> fillTicket(WidgetTester tester) async {
    await tester.tap(find.text('Reward'));
    await tester.pump();
    await typeInto(tester, SupportText.subject, 'Reward missing');
    await typeInto(tester, SupportText.message, 'My purchase reward is not in the history.');
  }

  group('The floating Customer Care button on MY (C-9)', () {
    testWidgets('opens Customer Care; back returns to MY; it opens again', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      expect(fab(), findsOneWidget);
      expect(find.bySemanticsLabel('Customer Care'), findsOneWidget);
      await tester.tap(fab());
      await settle(tester);
      expect(find.byType(CustomerCarePage), findsOneWidget);
      // Android back.
      await tester.binding.handlePopRoute();
      await settle(tester);
      expect(find.byType(MyPage), findsOneWidget);
      await tester.tap(fab());
      await settle(tester);
      expect(find.byType(CustomerCarePage), findsOneWidget);
    });

    testWidgets('collapses to a circle while scrolling down and extends again; the label stays announced', (
      tester,
    ) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      expect(tester.widget<StExtendedFab>(fab()).extended, isTrue);
      await tester.drag(find.byType(Scrollable).first, const Offset(0, -400));
      await settle(tester);
      expect(tester.widget<StExtendedFab>(fab()).extended, isFalse);
      expect(find.text('Customer Care'), findsNothing);
      expect(find.bySemanticsLabel('Customer Care'), findsOneWidget);
      await tester.drag(find.byType(Scrollable).first, const Offset(0, 200));
      await settle(tester);
      expect(tester.widget<StExtendedFab>(fab()).extended, isTrue);
    });

    testWidgets('never covers the last row: Log out stays reachable above the button', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      await tester.scrollUntilVisible(find.text('Log out'), 300, scrollable: find.byType(Scrollable).first);
      await tester.drag(find.byType(Scrollable).first, const Offset(0, -2000));
      await settle(tester);
      final logOut = tester.getRect(find.text('Log out'));
      final button = tester.getRect(fab());
      expect(logOut.overlaps(button), isFalse);
    });

    testWidgets('is hidden offline (Customer Care needs a connection)', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      expect(fab(), findsOneWidget);
      h.backend.offline = true;
      await tester.drag(find.byType(Scrollable).first, const Offset(0, 300));
      await settle(tester);
      await tester.pump(const Duration(seconds: 10));
      await settle(tester);
      expect(fab(), findsNothing);
    });

    testWidgets('stays available while the account is restricted (D-076, D-078)', (tester) async {
      support(h.backend, account: user(status: 'RESTRICTED'));
      await pumpSignedIn(tester, h);
      await openMy(tester);
      expect(fab(), findsOneWidget);
    });
  });

  group('The unread reply dot on Customer Care (D-102)', () {
    Finder dot() => find.byKey(const ValueKey('fab-alert-dot'));
    int acks() => h.backend.to('/v1/support/tickets/$ticketA/replies/read').length;

    testWidgets('shows from the server, keeps the Customer Care label and says it in words', (tester) async {
      support(h.backend, unreadReplies: true);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      expect(dot(), findsOneWidget);
      final node = tester.getSemantics(find.bySemanticsLabel('Customer Care'));
      expect(node.label, 'Customer Care');
      expect(node.value, 'New reply');
    });

    testWidgets('no unread reply, or an unknown state, shows no dot', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      expect(dot(), findsNothing);
      h.backend.reset('/v1/support/replies/unread', (_) => err(500, 'INTERNAL_ERROR'));
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await settle(tester);
      expect(dot(), findsNothing);
    });

    testWidgets('opening the list alone clears nothing', (tester) async {
      support(h.backend, unreadReplies: true);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      await tester.tap(fab());
      await settle(tester);
      expect(find.byType(CustomerCarePage), findsOneWidget);
      expect(acks(), 0);
      await tester.binding.handlePopRoute();
      await settle(tester);
      expect(dot(), findsOneWidget);
    });

    testWidgets('a shown thread acknowledges its replies; the dot follows the server answer', (tester) async {
      support(h.backend, unreadReplies: true, remainingAfterRead: true);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      await tester.tap(fab());
      await settle(tester);
      await tester.tap(find.text('Payment not showing'));
      await settle(tester);
      expect(find.text('Thanks. Please share the payment screenshot.'), findsOneWidget);
      expect(acks(), 1);
      await tester.binding.handlePopRoute();
      await settle(tester);
      await tester.binding.handlePopRoute();
      await settle(tester);
      // Another ticket still has an unread reply: the dot stays.
      expect(dot(), findsOneWidget);

      h.backend.reset(
        '/v1/support/tickets/$ticketA/replies/read',
        (_) => ok({'ticket_id': ticketA, 'has_unread_replies': false}),
      );
      await go(tester, Routes.mySupportTicket(ticketA));
      expect(acks(), 2);
      await go(tester, Routes.my);
      expect(dot(), findsNothing);
    });

    testWidgets('a failed thread load or a failed acknowledgement leaves the dot', (tester) async {
      support(h.backend, unreadReplies: true);
      h.backend.reset('/v1/support/tickets/$ticketA', (_) => err(500, 'INTERNAL_ERROR'));
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySupportTicket(ticketA));
      expect(acks(), 0, reason: 'nothing is acknowledged before the thread is shown');
      await go(tester, Routes.my);
      expect(dot(), findsOneWidget);

      h.backend.reset('/v1/support/tickets/$ticketA', (_) => ok(detailBody()));
      h.backend.reset('/v1/support/tickets/$ticketA/replies/read', (_) => err(503, 'SERVICE_UNAVAILABLE'));
      await go(tester, Routes.mySupportTicket(ticketA));
      expect(acks(), 1);
      await go(tester, Routes.my);
      expect(dot(), findsOneWidget);
    });

    testWidgets('a thread without a Customer Care reply acknowledges nothing', (tester) async {
      support(h.backend, detail: detailBody(messages: [messageBody(1)]));
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySupportTicket(ticketA));
      expect(acks(), 0);
    });

    testWidgets('the state is read again on resume and on reconnect, never by a timer', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      int reads() => h.backend.to('/v1/support/replies/unread').length;
      final first = reads();
      await tester.pump(const Duration(minutes: 5));
      expect(reads(), first);
      h.backend.reset('/v1/support/replies/unread', (_) => ok({'has_unread_replies': true}));
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await settle(tester);
      expect(reads(), first + 1);
      expect(dot(), findsOneWidget);
    });
  });

  group('Ticket list', () {
    testWidgets('rows show subject, category, last update and the status pill; a row opens its thread', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySupport);
      expect(find.text('Payment not showing'), findsOneWidget);
      expect(find.text('Waiting for you'), findsOneWidget);
      expect(find.text('Resolved'), findsOneWidget);
      expect(find.textContaining('Licence · Updated'), findsOneWidget);
      // Priority is never shown (D-078).
      expect(find.textContaining('Normal'), findsNothing);
      await tester.tap(find.text('Payment not showing'));
      await settle(tester);
      expect(find.byType(TicketThreadPage), findsOneWidget);
    });

    testWidgets('empty, error with retry, and offline states', (tester) async {
      support(h.backend, tickets: []);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySupport);
      expect(find.text(SupportText.emptyTitle), findsOneWidget);

      h.backend.reset('/v1/support/tickets', (_) => err(500, 'INTERNAL_ERROR'));
      await tester.drag(find.byType(Scrollable).first, const Offset(0, 300));
      await settle(tester);
      expect(find.text('Something went wrong. Try again.'), findsOneWidget);
      h.backend.reset('/v1/support/tickets', (_) => ok(ticketPage([ticketBody()])));
      await tapLabel(tester, 'Retry');
      expect(find.text('Payment not showing'), findsOneWidget);
    });
  });

  group('New ticket', () {
    testWidgets('nothing is sent until category, subject and message are given', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openNewTicket(tester);
      await tapLabel(tester, SupportText.send);
      expect(find.text(SupportText.chooseCategory), findsOneWidget);
      await reveal(tester, find.text(SupportText.subjectRequired));
      await reveal(tester, find.text(SupportText.messageRequired));
      expect(h.backend.to('/v1/support/tickets').where((r) => r.method == 'POST'), isEmpty);
    });

    testWidgets('sends exactly the contract body with an idempotency key, then opens the created thread', (
      tester,
    ) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openNewTicket(tester);
      await fillTicket(tester);
      await tapLabel(tester, SupportText.send);
      final post = h.backend.to('/v1/support/tickets').singleWhere((r) => r.method == 'POST');
      expect(bodyOf(post), {
        'category': 'REWARD',
        'subject': 'Reward missing',
        'message': 'My purchase reward is not in the history.',
        'attachment_upload_ids': <Object?>[],
      });
      expect(post.headers['Idempotency-Key'], isNotNull);
      expect(find.byType(TicketThreadPage), findsOneWidget);
      expect(find.text(SupportText.ticketSent), findsOneWidget);
      // Back from the thread returns to the list, not to the form.
      await tester.binding.handlePopRoute();
      await settle(tester);
      expect(find.byType(CustomerCarePage), findsOneWidget);
    });

    testWidgets('a failed send keeps the draft, says why, never claims success, and retries with the same key', (
      tester,
    ) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openNewTicket(tester);
      await fillTicket(tester);
      h.backend.reset('/v1/support/tickets', (request) {
        if (request.method == 'POST') return err(503, 'SERVICE_UNAVAILABLE');
        return ok(ticketPage([]));
      });
      await tapLabel(tester, SupportText.send);
      expect(find.byType(NewTicketPage), findsOneWidget);
      expect(find.text(SupportText.ticketSent), findsNothing);
      expect(find.text('Something went wrong. Try again.'), findsOneWidget);
      expect(find.text('Reward missing'), findsOneWidget);
      final first = h.backend.to('/v1/support/tickets').lastWhere((r) => r.method == 'POST');

      h.backend.offline = true;
      await tapLabel(tester, SupportText.send);
      expect(find.text("You're offline. Check your connection and try again."), findsOneWidget);
      expect(find.byType(NewTicketPage), findsOneWidget);

      h.backend.offline = false;
      h.backend.reset('/v1/support/tickets', (request) {
        if (request.method == 'POST') {
          return ok(detailBody(id: newTicketId, status: 'OPEN', subject: 'Reward missing'), status: 201);
        }
        return ok(ticketPage([]));
      });
      await tapLabel(tester, SupportText.send);
      final last = h.backend.to('/v1/support/tickets').lastWhere((r) => r.method == 'POST');
      expect(last.headers['Idempotency-Key'], first.headers['Idempotency-Key']);
      expect(find.byType(TicketThreadPage), findsOneWidget);
    });

    testWidgets('a business refusal shows the server message (rate limit included)', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openNewTicket(tester);
      await fillTicket(tester);
      h.backend.reset('/v1/support/tickets', (request) {
        if (request.method == 'POST') return err(429, 'RATE_LIMITED', extra: {'retry_after_seconds': 120});
        return ok(ticketPage([]));
      });
      await tapLabel(tester, SupportText.send);
      expect(find.text('Too many attempts, try again in 2 min'), findsOneWidget);
    });

    testWidgets('leaving a draft asks first (close and Android back); an empty form just closes', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openNewTicket(tester);
      await tapLabel(tester, 'Close');
      expect(find.byType(CustomerCarePage), findsOneWidget);

      await tapLabel(tester, SupportText.newTicket);
      await typeInto(tester, SupportText.subject, 'Draft');
      await tester.binding.handlePopRoute();
      await settle(tester);
      expect(find.text(SupportText.discardTicketTitle), findsOneWidget);
      await tester.tap(find.text(SupportText.keepEditing));
      await settle(tester);
      expect(find.byType(NewTicketPage), findsOneWidget);
      expect(find.text('Draft'), findsOneWidget);

      await tapLabel(tester, 'Close');
      await tester.tap(find.text(SupportText.discard));
      await settle(tester);
      expect(find.byType(CustomerCarePage), findsOneWidget);
      expect(h.backend.to('/v1/support/tickets').where((r) => r.method == 'POST'), isEmpty);
    });

    testWidgets('attachments upload through the signed URL and go with the ticket', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openNewTicket(tester);
      await fillTicket(tester);
      picker.results.add(picked('screenshot.png'));
      await reveal(tester, find.text(SupportText.addFile));
      await tester.tap(find.text(SupportText.addFile));
      await settle(tester);
      expect(uploader.puts, hasLength(1));
      expect(find.text(SupportFileHint.uploaded), findsOneWidget);
      expect(bodyOf(h.backend.to('/v1/support/attachment-uploads').single), {
        'content_type': 'image/png',
        'file_name': 'screenshot.png',
        'size_bytes': 2048,
      });
      await tapLabel(tester, SupportText.send);
      final post = h.backend.to('/v1/support/tickets').singleWhere((r) => r.method == 'POST');
      expect(bodyOf(post)['attachment_upload_ids'], ['UPL-000000000001']);
    });

    testWidgets('each type keeps its own size limit; a failed upload blocks Send until removed', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openNewTicket(tester);
      await fillTicket(tester);
      // A 9 MB PNG is over the 8 MB image limit (D-078).
      picker.results.add(picked('big.png', size: 9 * 1024 * 1024));
      await reveal(tester, find.text(SupportText.addFile));
      await tester.tap(find.text(SupportText.addFile));
      await settle(tester);
      expect(find.text(UploadText.tooLarge), findsOneWidget);
      expect(picker.discarded.single.name, 'big.png');
      expect(uploader.puts, isEmpty);
      await tapLabel(tester, SupportText.send);
      expect(find.text(SupportText.filesPending), findsOneWidget);
      expect(h.backend.to('/v1/support/tickets').where((r) => r.method == 'POST'), isEmpty);
      await tapLabel(tester, SupportText.removeFile);
      await tapLabel(tester, SupportText.send);
      expect(find.byType(TicketThreadPage), findsOneWidget);
    });

    testWidgets('at most five files', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openNewTicket(tester);
      for (var i = 0; i < 5; i++) {
        picker.results.add(picked('f$i.png'));
        await reveal(tester, find.text(SupportText.addFile));
        await tester.tap(find.text(SupportText.addFile));
        await settle(tester);
      }
      expect(uploader.puts, hasLength(5));
      final add = tester.widget<StButton>(find.widgetWithText(StButton, SupportText.addFile));
      expect(add.onPressed, isNull);
    });

    testWidgets('Send and the thread composer stay above the keyboard', (tester) async {
      // The app harness fixes MediaQuery, so this pumps the real app with a keyboard inset.
      support(h.backend);
      await h.storeSession();
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: h.container,
          child: const MediaQuery(
            data: MediaQueryData(size: Size(390, 844), viewInsets: EdgeInsets.only(bottom: 300)),
            child: StradingRoot(),
          ),
        ),
      );
      await settle(tester);
      await go(tester, Routes.mySupportNew);
      expect(tester.getRect(find.widgetWithText(StButton, SupportText.send)).bottom, lessThanOrEqualTo(844 - 300));
      await go(tester, Routes.mySupportTicket(ticketA));
      final composer = field(SupportText.writeMessage);
      expect(tester.getRect(composer).bottom, lessThanOrEqualTo(844 - 300));
    });
  });

  group('Thread', () {
    testWidgets('bubbles, the Customer Care signature, Edited markers and attachment status only', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySupportTicket(ticketA));
      expect(find.text('I paid but the order still says verifying.'), findsOneWidget);
      expect(find.text('Thanks. Please share the payment screenshot.'), findsOneWidget);
      expect(find.text('Customer Care'), findsWidgets);
      expect(find.textContaining('Edited'), findsOneWidget);
      expect(find.textContaining("This file type isn't accepted"), findsOneWidget);
      expect(find.byIcon(Symbols.support_agent_rounded), findsOneWidget);
      expect(
        find.bySemanticsLabel(
          RegExp(
            r"^Customer Care, .*Edited\. Attachments: Image, This file type isn't accepted here\. Choose a file of an accepted type\.$",
          ),
        ),
        findsOneWidget,
      );
      // Never a link, download or share action on an attachment (D-078).
      expect(find.byIcon(Symbols.download_rounded), findsNothing);
      expect(find.byIcon(Symbols.share_rounded), findsNothing);
    });

    testWidgets('a message is shown only from the server answer, with an idempotency key', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySupportTicket(ticketA));
      final send = tester.widget<StFloatingIconButton>(find.widgetWithIcon(StFloatingIconButton, Symbols.send_rounded));
      expect(send.onPressed, isNull, reason: 'an empty message cannot be sent');
      await typeInto(tester, SupportText.writeMessage, 'Here is the screenshot.');
      await tapLabel(tester, SupportText.sendMessage);
      final post = h.backend.to('/v1/support/tickets/$ticketA/messages').single;
      expect(bodyOf(post), {'message': 'Here is the screenshot.', 'attachment_upload_ids': <Object?>[]});
      expect(post.headers['Idempotency-Key'], isNotNull);
      expect(find.text('Here is the screenshot.'), findsOneWidget);
      expect(tester.widget<EditableText>(field(SupportText.writeMessage)).controller.text, isEmpty);
    });

    testWidgets('a failed message keeps the text and shows why; a closed ticket takes no message', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySupportTicket(ticketA));
      h.backend.reset(
        '/v1/support/tickets/$ticketA/messages',
        (_) => err(409, 'CONFLICT_STATE', extra: {'message': 'This ticket is closed. Please open a new ticket.'}),
      );
      await typeInto(tester, SupportText.writeMessage, 'Still waiting');
      await tapLabel(tester, SupportText.sendMessage);
      expect(find.text('Still waiting'), findsOneWidget);
      expect(find.byType(TicketThreadPage), findsOneWidget);

      h.backend.reset('/v1/support/tickets/$ticketA', (_) => ok(detailBody(status: 'CLOSED')));
      await go(tester, Routes.mySupport);
      await go(tester, Routes.mySupportTicket(ticketA));
      expect(find.text(SupportText.closed), findsOneWidget);
      expect(field(SupportText.writeMessage), findsNothing);
    });

    testWidgets('leaving with an unsent message asks first', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySupport);
      await tester.tap(find.text('Payment not showing'));
      await settle(tester);
      await typeInto(tester, SupportText.writeMessage, 'Unsent');
      await tester.binding.handlePopRoute();
      await settle(tester);
      expect(find.text(SupportText.discardMessageTitle), findsOneWidget);
      await tester.tap(find.text(SupportText.discard));
      await settle(tester);
      expect(find.byType(CustomerCarePage), findsOneWidget);
    });

    testWidgets('loading failure shows Retry; a deep link restores the thread', (tester) async {
      support(h.backend);
      h.backend.reset('/v1/support/tickets/$ticketA', (_) => err(500, 'INTERNAL_ERROR'));
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySupportTicket(ticketA));
      expect(find.text('Something went wrong. Try again.'), findsOneWidget);
      h.backend.reset('/v1/support/tickets/$ticketA', (_) => ok(detailBody()));
      await tapLabel(tester, 'Retry');
      expect(find.text('I paid but the order still says verifying.'), findsOneWidget);
    });
  });

  group('Layouts', () {
    for (final (name, size, scale) in [
      ('small phone at 200 % text', const Size(360, 640), 2.0),
      ('landscape', const Size(844, 390), 1.0),
      ('tablet', const Size(1024, 1366), 1.3),
    ]) {
      testWidgets('MY, the list, the form and the thread render without overflow: $name', (tester) async {
        support(h.backend);
        await pumpSignedIn(tester, h, size: size, textScale: scale);
        await go(tester, Routes.my);
        expect(fab(), findsOneWidget);
        await go(tester, Routes.mySupport);
        expect(find.byType(CustomerCarePage), findsOneWidget);
        await go(tester, Routes.mySupportNew);
        expect(find.byType(NewTicketPage), findsOneWidget);
        await go(tester, Routes.mySupportTicket(ticketA));
        expect(find.byType(TicketThreadPage), findsOneWidget);
        expect(tester.takeException(), isNull);
      });
    }

    testWidgets('touch targets of the floating button and the composer controls are at least 48 dp', (tester) async {
      support(h.backend);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      final button = tester.getSize(fab());
      expect(button.height, greaterThanOrEqualTo(48));
      await go(tester, Routes.mySupportTicket(ticketA));
      for (final icon in [Symbols.attach_file_rounded, Symbols.send_rounded]) {
        final size = tester.getSize(find.widgetWithIcon(StFloatingIconButton, icon));
        expect(size.shortestSide, greaterThanOrEqualTo(48));
      }
    });
  });

  test('the per-type limits match D-078', () {
    const mib = 1024 * 1024;
    expect(SupportFileHint.limits, {
      'image/jpeg': 8 * mib,
      'image/png': 8 * mib,
      'image/webp': 8 * mib,
      'image/svg+xml': 8 * mib,
      'application/pdf': 15 * mib,
      'video/mp4': 50 * mib,
      'video/x-matroska': 50 * mib,
      'audio/mpeg': 100 * mib,
    });
  });

  test('an upload ticket never prints its signed URL', () {
    final ticket = UploadTicket.fromJson(uploadTicket(1));
    expect(ticket.toString(), isNot(contains('signature')));
  });

  test('the limited picker discards an oversized file', () async {
    final inner = FakeDocumentPicker()..results.add(picked('clip.mp4', type: 'video/mp4', size: 51 * 1024 * 1024));
    final limited = LimitedDocumentPicker(inner);
    await expectLater(
      limited.pick(mimeTypes: SupportFileHint.mimeTypes, maxBytes: SupportFileHint.maxBytes),
      throwsA(isA<DocumentPickFailure>().having((f) => f.kind, 'kind', DocumentPickFailureKind.tooLarge)),
    );
    expect(inner.discarded.single.name, 'clip.mp4');
  });
}
