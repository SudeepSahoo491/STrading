import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/home/presentation/home_page.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';

void main() {
  late AuthHarness h;

  setUp(() => h = AuthHarness());
  tearDown(() => h.dispose());

  group('HOME', () {
    testWidgets('a confirmed session shows the identity block, the rewards card and Bought', (tester) async {
      marketplace(h.backend, bought: [order()]);
      await pumpSignedIn(tester, h);

      expect(find.byType(HomePage), findsOneWidget);
      expect(find.text('asha'), findsOneWidget);
      expect(find.text('USR-ABCDEFGHJKMN'), findsOneWidget);
      expect(find.text('•••3210'), findsOneWidget);
      expect(find.bySemanticsLabel('asha, UID U S R - A B C D E F G H J K M N, Phone ending 3210'), findsOneWidget);
      expect(find.bySemanticsLabel('Total Purchase Rewards, ₹136.99, platform credit, not cash'), findsOneWidget);
      expect(find.text('Sunset over the ghats'), findsOneWidget);
      expect(find.text('₹2,129'), findsOneWidget);
      expect(find.text('Completed'), findsOneWidget);
      expect(
        h.backend
            .to('/v1/orders')
            .firstWhere((r) => r.url.queryParameters.containsKey('role'))
            .url
            .queryParameters['role'],
        'BUYER',
      );
    });

    testWidgets('the reward is platform credit: violet, with the glyph and the label; money stays neutral', (
      tester,
    ) async {
      marketplace(h.backend, bought: [order()]);
      await pumpSignedIn(tester, h);

      final card = find.byType(StRewardCard);
      expect(find.descendant(of: card, matching: find.byType(CreditGlyph)), findsOneWidget);
      expect(find.descendant(of: card, matching: find.text('Platform credit, not cash')), findsOneWidget);
      expect(textColor(tester, '₹136.99'), Palette.charcoalViolet);
      expect(textColor(tester, '₹2,129'), Palette.darkGray);
      // Rewards are never elevated clay (design system §4 rule 6).
      final surface = tester.widget<ClaySurface>(find.descendant(of: card, matching: find.byType(ClaySurface)).first);
      expect(surface.level, ClayLevel.subtle);
    });

    testWidgets('no capacity, wallet or balance wording appears on HOME (D-065)', (tester) async {
      marketplace(
        h.backend,
        bought: [order()],
        sold: [order(role: 'SELLER')],
        listed: [myListing()],
      );
      await pumpSignedIn(tester, h);
      for (final section in ['Bought', 'Sold', 'Listed']) {
        await tester.tap(find.bySemanticsLabel(section));
        await settle(tester);
        final text = screenText(tester);
        for (final banned in ['capacity', 'wallet', 'balance', 'quota', 'earn', 'cash balance']) {
          expect(text.contains(banned), isFalse, reason: '"$banned" on HOME ($section)');
        }
      }
      expect(find.byType(CapacityIndicator), findsNothing);
      for (final request in h.backend.requests) {
        expect(request.url.path, isNot(contains('resale-preview')), reason: 'HOME never reads capacity');
        expect(request.url.path, isNot(contains('balance')), reason: 'HOME never reads the Balance Record');
      }
    });

    testWidgets('Sold shows the order status; Listed shows the listing status', (tester) async {
      marketplace(
        h.backend,
        sold: [order(role: 'SELLER', status: 'AWAITING_SELLER_EVIDENCE')],
        listed: [myListing()],
      );
      await pumpSignedIn(tester, h);
      await tester.tap(find.bySemanticsLabel('Sold'));
      await settle(tester);
      expect(find.text('Add your evidence'), findsOneWidget);
      expect(h.backend.to('/v1/orders').last.url.queryParameters['role'], 'SELLER');

      await tester.tap(find.bySemanticsLabel('Listed'));
      await settle(tester);
      expect(find.text('Monsoon reel'), findsOneWidget);
      expect(find.text('Awaiting checks'), findsOneWidget);
      expect(find.text('₹500'), findsOneWidget);
    });

    testWidgets('loading shows nothing for 300 ms, then a skeleton', (tester) async {
      marketplace(h.backend);
      final hold = Completer<void>();
      h.backend.holds['/v1/orders'] = hold;
      await pumpSignedIn(tester, h);
      expect(find.byType(StSkeleton), findsWidgets);
      hold.complete();
      await settle(tester);
      expect(find.byType(StSkeleton), findsNothing);
      expect(find.text('No purchases yet — explore BUY'), findsOneWidget);
    });

    testWidgets('each section has its empty state', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h);
      expect(find.text('No purchases yet — explore BUY'), findsOneWidget);
      await tester.tap(find.bySemanticsLabel('Sold'));
      await settle(tester);
      expect(find.text('No sales yet'), findsOneWidget);
      await tester.tap(find.bySemanticsLabel('Listed'));
      await settle(tester);
      expect(find.text('No listings yet'), findsOneWidget);
    });

    testWidgets('"Explore Buy" opens the Buy tab', (tester) async {
      marketplace(h.backend);
      await pumpSignedIn(tester, h);
      await tapLabel(tester, 'Explore Buy');
      expect(find.descendant(of: find.byType(StTabTopBar), matching: find.text('Buy')), findsOneWidget);
    });

    testWidgets('a server error shows the error state, and Retry re-runs the request', (tester) async {
      marketplace(h.backend);
      var failed = false;
      h.backend.reset('/v1/orders', (request) {
        if (!request.url.queryParameters.containsKey('role')) return ok(page(const []));
        if (failed) return ok(page([order()]));
        failed = true;
        return err(500, 'INTERNAL_ERROR');
      });
      await pumpSignedIn(tester, h);
      expect(find.text('Something went wrong'), findsOneWidget);
      expect(find.textContaining('Safe message'), findsNothing, reason: 'no server internals on a 500');

      await tapLabel(tester, 'Retry');
      expect(find.text('Sunset over the ghats'), findsOneWidget);
    });

    testWidgets('the rewards card fails on its own with Retry', (tester) async {
      marketplace(h.backend);
      h.backend.routes['/v1/rewards/summary'] = [(_) => err(503, 'SERVICE_UNAVAILABLE'), (_) => ok(rewardSummary())];
      await pumpSignedIn(tester, h);
      expect(find.text("Couldn't load your rewards"), findsOneWidget);
      await tapLabel(tester, 'Retry');
      expect(find.byType(StRewardCard), findsOneWidget);
    });

    testWidgets('offline: the banner and the offline state, then content again after Try again', (tester) async {
      marketplace(h.backend, sold: [order(role: 'SELLER')]);
      await pumpSignedIn(tester, h);
      h.backend.offline = true;
      await tester.tap(find.bySemanticsLabel('Sold'));
      await settle(tester);
      expect(find.text("You're offline"), findsWidgets);
      expect(find.text('Connect to the internet to see this.'), findsWidgets);

      h.backend.offline = false;
      await tapLabel(tester, 'Try again');
      await tester.tap(find.bySemanticsLabel('Sold'));
      await settle(tester);
      expect(find.text('Sunset over the ghats'), findsOneWidget);
      expect(find.text('Connect to the internet to see this.'), findsNothing);
    });

    testWidgets('a restricted account still sees its history and rewards after the interstitial', (tester) async {
      marketplace(
        h.backend,
        account: user(status: 'FROZEN'),
        bought: [order()],
      );
      await pumpSignedIn(tester, h);
      expect(find.text('Your account is restricted'), findsOneWidget);
      await tapLabel(tester, 'Continue');
      expect(find.byType(HomePage), findsOneWidget);
      expect(find.byType(StRewardCard), findsOneWidget);
      expect(find.text('Sunset over the ghats'), findsOneWidget);
    });

    testWidgets('long-pressing the UID copies it', (tester) async {
      marketplace(h.backend);
      String? copied;
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') copied = (call.arguments as Map<Object?, Object?>)['text'] as String?;
        return null;
      });
      addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, null));
      await pumpSignedIn(tester, h);
      await tester.longPress(find.text('USR-ABCDEFGHJKMN'));
      await tester.pump();
      expect(find.text('UID copied'), findsOneWidget);
      expect(copied, 'USR-ABCDEFGHJKMN');
    });

    testWidgets('200 % text and reduced motion: no overflow, rows stack, targets stay 48 dp', (tester) async {
      marketplace(h.backend, bought: [order(title: 'A long product title that wraps over several lines')]);
      await pumpSignedIn(tester, h, textScale: 2, reducedMotion: true);
      expect(tester.takeException(), isNull);
      expect(find.byType(HomeRecordRow), findsOneWidget);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
    });

    testWidgets('accessibility guidelines: tap targets, labels and text contrast', (tester) async {
      marketplace(h.backend, bought: [order()]);
      await pumpSignedIn(tester, h);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
    });

    testWidgets('landscape phones reflow without overflow', (tester) async {
      marketplace(h.backend, bought: [order()]);
      await pumpSignedIn(tester, h, size: const Size(844, 390));
      expect(tester.takeException(), isNull);
      expect(find.byType(StNavRail), findsOneWidget);
    });

    testWidgets('tablets use the rail and one centred 640 dp column', (tester) async {
      marketplace(h.backend, bought: [order()]);
      await pumpSignedIn(tester, h, size: const Size(1200, 900));
      expect(tester.takeException(), isNull);
      expect(find.byType(StNavRail), findsOneWidget);
      expect(tester.getSize(find.byType(StRewardCard)).width, lessThanOrEqualTo(640));
    });
  });
}
