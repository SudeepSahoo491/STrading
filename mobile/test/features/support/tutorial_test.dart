// Owner D-155 (change requests #20 and #21): the Telegram button in Customer Care, and the
// floating Tutorial button on Home with its overlay.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:strading/app/routes.dart';
import 'package:strading/core/media/protected_player.dart';
import 'package:strading/core/providers.dart';
import 'package:strading/core/security/platform_security.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/support/presentation/customer_care_pages.dart';
import 'package:strading/features/support/presentation/tutorial_overlay.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';
import '../owned/owned_fakes.dart';
import 'support_fakes.dart';

class RecordingSecurity extends PlatformSecurity {
  final List<String> opened = [];

  @override
  Future<bool> openCommunity(String url) async {
    opened.add(url);
    return true;
  }
}

class FakeStreams implements StreamPlayerFactory {
  final List<String> urls = [];
  final List<FakePlayer> players = [];

  @override
  Future<ProtectedPlayer> stream(String url) async {
    urls.add(url);
    final player = FakePlayer(11 + players.length);
    players.add(player);
    return player;
  }
}

const String _community = 'https://t.me/+TestCommunity1';

Map<String, Object?> _item(int slot, String heading, {String? body, bool video = true}) => {
  'slot': slot,
  'heading': heading,
  'body': body,
  'video_url': video ? 'https://storage.googleapis.com/tutorials/slot$slot.mp4?X-Goog-Signature=redacted' : null,
  'updated_at': '2026-11-26T10:00:00Z',
};

void main() {
  late AuthHarness h;
  late RecordingSecurity security;
  late FakeStreams streams;

  setUp(() {
    security = RecordingSecurity();
    streams = FakeStreams();
    h = AuthHarness(
      overrides: [
        platformSecurityProvider.overrideWithValue(security),
        streamPlayerFactoryProvider.overrideWithValue(streams),
      ],
    );
  });
  tearDown(() => h.dispose());

  void resources(List<Map<String, Object?>> items, {String version = 'v1'}) {
    h.backend.reset(
      '/v1/support/help-resources',
      (_) => ok({
        'community_url': _community,
        'tutorials': items,
        'content_version': items.isEmpty ? null : version,
        'expires_at': null,
      }),
    );
  }

  Future<void> go(WidgetTester tester, String location) async {
    GoRouter.of(tester.element(find.byType(Scaffold).last)).go(location);
    await settle(tester);
  }

  Finder fab() => find.byType(TutorialFab);
  Finder fabButton() => find.descendant(of: fab(), matching: find.byType(StExtendedFab));

  Future<void> openMenu(WidgetTester tester, String choice) async {
    await tester.tap(find.byTooltip(TutorialText.menu));
    await settle(tester);
    await tester.tap(find.text(choice).last);
    await settle(tester);
  }

  testWidgets('Customer Care: Telegram above New ticket, no Tutorial there; Telegram opens the link', (tester) async {
    support(h.backend);
    resources([_item(1, 'How to buy')]);
    await pumpSignedIn(tester, h);
    await go(tester, Routes.mySupport);
    expect(find.byType(CustomerCarePage), findsOneWidget);
    expect(find.text(TutorialText.button), findsNothing);
    final telegram = tester.getRect(find.byType(TelegramCommunityButton));
    final newTicket = tester.getRect(find.text(SupportText.newTicket));
    expect(telegram.top, lessThan(newTicket.top));
    await tester.tap(find.byType(TelegramCommunityButton));
    await settle(tester);
    expect(security.opened, [_community]);
  });

  testWidgets('Home: the button has a red dot; the overlay shows text and video, swipes, and a tap outside closes it', (
    tester,
  ) async {
    support(h.backend);
    resources([_item(1, 'How to buy', body: 'Tap Buy, then pay the seller.'), _item(2, 'Rules', video: false)]);
    await pumpSignedIn(tester, h);
    expect(fabButton(), findsOneWidget);
    expect(tester.widget<StExtendedFab>(fabButton()).alert, isTrue);

    await tester.tap(fabButton());
    await settle(tester);
    expect(find.byType(TutorialOverlay), findsOneWidget);
    expect(find.text('How to buy'), findsOneWidget);
    expect(find.text('Tap Buy, then pay the seller.'), findsOneWidget);
    expect(streams.urls.single, contains('slot1.mp4'));
    expect(streams.players.single.calls, contains('play'));
    expect(find.byType(GridView), findsNothing);

    await tester.drag(find.byType(PageView), const Offset(-400, 0));
    await settle(tester);
    expect(find.bySemanticsLabel('Part 2 of 2'), findsOneWidget);
    expect(streams.players.single.calls, contains('dispose'));
    expect(streams.urls, hasLength(1), reason: 'the second part has no video');

    // A tap on the blurred page outside the card closes the tutorial.
    await tester.tapAt(const Offset(5, 5));
    await settle(tester);
    expect(find.byType(TutorialOverlay), findsNothing);
    // Opening it read it: no red dot any more.
    expect(tester.widget<StExtendedFab>(fabButton()).alert, isFalse);
  });

  testWidgets('Mark as read clears the dot; Hide for now hides the button', (tester) async {
    support(h.backend);
    resources([_item(1, 'How to buy')]);
    await pumpSignedIn(tester, h);
    await openMenu(tester, TutorialText.markRead);
    expect(tester.widget<StExtendedFab>(fabButton()).alert, isFalse);
    expect(streams.urls, isEmpty, reason: 'marking as read opens nothing');
    await openMenu(tester, TutorialText.hide);
    expect(fabButton(), findsNothing);
  });

  testWidgets('Remove permanently asks first; new content brings the button back once, with the dot', (tester) async {
    support(h.backend);
    resources([_item(1, 'How to buy')]);
    await pumpSignedIn(tester, h);
    await openMenu(tester, TutorialText.remove);
    expect(find.text(TutorialText.removeQuestion), findsOneWidget);
    await tester.tap(find.text(TutorialText.removeConfirm).last);
    await settle(tester);
    expect(fabButton(), findsNothing);
    expect(h.store.values.keys.where((key) => key.startsWith('tutorial.button.')), hasLength(1));

    // The Super Admin publishes something new.
    resources([_item(1, 'How to buy'), _item(2, 'How to sell')], version: 'v2');
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await settle(tester);
    expect(fabButton(), findsOneWidget);
    expect(tester.widget<StExtendedFab>(fabButton()).alert, isTrue);
  });

  testWidgets('no tutorial content: no button', (tester) async {
    support(h.backend);
    resources([]);
    await pumpSignedIn(tester, h);
    expect(fabButton(), findsNothing);
  });
}
