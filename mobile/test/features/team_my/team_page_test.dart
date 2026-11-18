import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/my/presentation/milestones.dart';
import 'package:strading/features/team/presentation/commission_history_page.dart';
import 'package:strading/features/team/presentation/team_page.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';
import 'team_my_fakes.dart';

void main() {
  late AuthHarness h;
  final copied = <String>[];

  setUp(() {
    h = AuthHarness();
    copied.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      SystemChannels.platform,
      (call) async {
        if (call.method == 'Clipboard.setData') copied.add((call.arguments as Map)['text'] as String);
        return null;
      },
    );
  });
  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      SystemChannels.platform,
      null,
    );
    h.dispose();
  });

  Future<void> openTeam(WidgetTester tester) => tapLabel(tester, 'Team, tab 4 of 5');

  Future<void> scrollTo(WidgetTester tester, Finder finder) async {
    await tester.scrollUntilVisible(finder, 200, scrollable: find.byType(Scrollable).first);
    await tester.pump();
  }

  group('TEAM', () {
    testWidgets('the referral code copies; the dashboard shows the server values as platform credit', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      expect(find.byType(TeamPage), findsOneWidget);
      expect(find.text('ASHA7K2Q'), findsOneWidget);
      await tapLabel(tester, 'Copy referral code');
      expect(copied, ['ASHA7K2Q']);
      expect(find.text('Referral code copied'), findsOneWidget);
      // The dashboard cards, verbatim from the server.
      expect(find.bySemanticsLabel('Total direct referrals, 12'), findsOneWidget);
      expect(find.bySemanticsLabel('Level A transactions, 31'), findsOneWidget);
      expect(find.bySemanticsLabel('Commission today, ₹10.65, platform credit'), findsOneWidget);
      expect(find.bySemanticsLabel('Commission total, ₹311.50, platform credit'), findsOneWidget);
      expect(find.text(commissionLabel), findsOneWidget);
      // Owner change request #15: the Level A rate is stated once on the Team page.
      expect(find.text(TeamText.commissionRate(250)), findsOneWidget);
      final text = screenText(tester);
      expect(text, isNot(contains('cash earned')));
      expect(text, isNot(contains('wallet')));
      expect(text, isNot(contains('withdraw ')));
    });

    testWidgets('share is unavailable until the server supplies a link (D-6); with a link it copies it', (
      tester,
    ) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      expect(find.text(TeamText.shareUnavailable), findsOneWidget);
      // Device finding T1 (D-098): the code and the caption are their own nodes, not merged into the card.
      expect(find.bySemanticsLabel(TeamText.shareUnavailable), findsOneWidget);
      expect(find.bySemanticsLabel(RegExp(r'^Referral code\sASHA7K2Q$')), findsOneWidget);
      final share = tester.widget<StButton>(find.widgetWithText(StButton, 'Share link'));
      expect(share.onPressed, isNull);

      h.backend.reset('/v1/team', (_) => ok(team(link: 'https://example.test/r/ASHA7K2Q')));
      await tester.drag(find.byType(Scrollable).first, const Offset(0, 400));
      await settle(tester);
      expect(find.text(TeamText.shareUnavailable), findsNothing);
      await tester.tap(find.text('Copy invite link'));
      await settle(tester);
      expect(copied, ['https://example.test/r/ASHA7K2Q']);
    });

    testWidgets('a paused code (BLOCKED) cannot be copied or shared and says why', (tester) async {
      teamMy(
        h.backend,
        teamBody: team(status: 'BLOCKED', link: 'https://example.test/r/ASHA7K2Q'),
      );
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      expect(find.text(TeamText.codePaused), findsOneWidget);
      expect(find.bySemanticsLabel('Copy referral code'), findsNothing);
      expect(find.text('Copy invite link'), findsNothing);
      expect(tester.widget<StButton>(find.widgetWithText(StButton, 'Share link')).onPressed, isNull);
    });

    testWidgets('Level A shows usernames, purchases and commission; never a phone number', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      await scrollTo(tester, find.text('meera_s'));
      expect(find.text('ravi_k'), findsOneWidget);
      expect(find.text('3 eligible purchases'), findsNWidgets(2));
      expect(
        find.bySemanticsLabel(RegExp(r'^ravi_k, Joined 1 Oct 2026, 3 eligible purchases, commission ₹31\.95')),
        findsOneWidget,
      );
      expect(screenText(tester), isNot(matches(RegExp(r'\d{10}|\+91'))));
    });

    testWidgets('Level B: masked usernames and the count only, under "Commission: ₹0 from Level B"', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      await scrollTo(tester, find.text('Level B'));
      await tester.tap(find.text('Level B'));
      await settle(tester);
      expect(find.text(TeamText.levelBCommission), findsOneWidget);
      expect(find.text('2 people referred by your Level A'), findsOneWidget);
      expect(find.text('ma***a'), findsOneWidget);
      expect(find.text('ka***n'), findsOneWidget);
      // No amount, commission or transaction appears next to a Level B row.
      for (final row in ['ma***a', 'ka***n']) {
        expect(find.bySemanticsLabel('Level B, $row'), findsOneWidget);
      }
      expect(find.text('ravi_k'), findsNothing);
      expect(h.backend.to('/v1/referral/level-b'), isNotEmpty);
    });

    testWidgets('Level A pages on the server cursor', (tester) async {
      teamMy(h.backend);
      h.backend.reset('/v1/referral/level-a', (request) {
        final cursor = request.url.queryParameters['cursor'];
        return cursor == null
            ? ok(page([for (var i = 1; i <= 8; i++) levelA(i, username: 'user_$i')], next: 'c2'))
            : ok(page([levelA(9, username: 'user_9')]));
      });
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      await scrollTo(tester, find.text('user_9'));
      expect(h.backend.to('/v1/referral/level-a').map((r) => r.url.queryParameters['cursor']), contains('c2'));
    });

    testWidgets('the referral dashboard: counts, money volume, credit; no reversed row; pending only when reported', (
      tester,
    ) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      await scrollTo(tester, find.text('Commission history'));
      expect(find.bySemanticsLabel('Active direct referrals, 9'), findsOneWidget);
      // Device finding T2 (D-098): rows span the card (label at the start, value at the end).
      expect(tester.getSize(find.bySemanticsLabel('Active direct referrals, 9')).width, greaterThan(330));
      expect(find.bySemanticsLabel('Eligible transaction volume, ₹62,300'), findsOneWidget);
      expect(find.bySemanticsLabel('Commission earned, ₹311.50, platform credit'), findsOneWidget);
      expect(find.textContaining('Reversed commission'), findsNothing, reason: 'removed by the owner, D-124');
      expect(find.textContaining('Commission pending'), findsNothing);
    });

    testWidgets('a pending commission is shown only because the server reports it', (tester) async {
      teamMy(h.backend, teamBody: team(pendingPaise: 400));
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      await scrollTo(tester, find.text('Commission history'));
      expect(find.bySemanticsLabel('Commission pending, ₹4.00, platform credit, pending'), findsOneWidget);
    });

    testWidgets('the milestones link shows the nearest box from the server and opens MY', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      expect(find.text('32 / 50 referrals with a completed purchase'), findsOneWidget);
      await tapLabel(tester, RegExp('^Referral milestones'));
      expect(find.byType(MilestoneBoxes), findsOneWidget);
    });

    testWidgets('commission history: rows with the server status and paging', (tester) async {
      teamMy(h.backend);
      h.backend.reset('/v1/referral/commission-history', (request) {
        return request.url.queryParameters['cursor'] == null
            ? ok(
                commissionPage([
                  for (var i = 1; i <= 7; i++) commission(i),
                  commission(8, status: 'REVERSED'),
                ], next: 'n2'),
              )
            : ok(commissionPage([commission(9, status: 'PENDING')]));
      });
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      await scrollTo(tester, find.text('Commission history'));
      await tester.tap(find.text('Commission history'));
      await settle(tester);
      expect(find.byType(CommissionHistoryPage), findsOneWidget);
      expect(find.text('Credited'), findsWidgets);
      await tester.scrollUntilVisible(find.text('Pending'), 300, scrollable: find.byType(Scrollable).first);
      expect(find.text('Reversed'), findsOneWidget);
      expect(
        find.bySemanticsLabel(RegExp(r'^Referral commission, From ravi_k, ₹10\.65, platform credit')),
        findsWidgets,
      );
    });

    testWidgets('no referrals: the empty state', (tester) async {
      teamMy(h.backend, levelAItems: const []);
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      await scrollTo(tester, find.text(TeamText.noReferrals));
      expect(find.text(TeamText.noReferralsLine), findsOneWidget);
    });

    testWidgets('error then retry; offline shows the offline state', (tester) async {
      teamMy(h.backend);
      h.backend.reset('/v1/team', (_) => err(503, 'SERVICE_UNAVAILABLE'));
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      expect(find.text('Something went wrong'), findsOneWidget);
      h.backend.reset('/v1/team', (_) => ok(team()));
      await tester.tap(find.text('Retry'));
      await settle(tester);
      expect(find.text('ASHA7K2Q'), findsOneWidget);

      h.backend.offline = true;
      h.backend.reset('/v1/team', (_) => ok(team()));
      await tester.drag(find.byType(Scrollable).first, const Offset(0, 400));
      await settle(tester);
      expect(find.text("You're offline"), findsWidgets);
    });

    testWidgets('a rate-limited read says when to try again', (tester) async {
      teamMy(h.backend);
      h.backend.reset('/v1/team', (_) => err(429, 'RATE_LIMITED', extra: {'retry_after_seconds': 120}));
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      expect(find.text('Too many attempts, try again in 2 min'), findsOneWidget);
    });

    testWidgets('a revoked session on TEAM returns to sign-in and clears the device', (tester) async {
      teamMy(h.backend);
      h.backend.reset('/v1/team', (_) => err(401, 'SESSION_REVOKED'));
      await pumpSignedIn(tester, h);
      await openTeam(tester);
      expect(find.text('Sign in with your phone'), findsOneWidget);
      expect(h.store.values.keys.where((k) => k.startsWith('session.')), isEmpty);
    });

    testWidgets('TEAM survives 200 % text, landscape and meets tap-target and label guidelines', (tester) async {
      teamMy(h.backend);
      final handle = tester.ensureSemantics();
      await pumpSignedIn(tester, h, textScale: 2, reducedMotion: true);
      await openTeam(tester);
      expect(tester.takeException(), isNull);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets('TEAM in landscape (navigation rail)', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h, size: const Size(844, 390));
      await tester.tap(find.text('Team'));
      await settle(tester);
      expect(tester.takeException(), isNull);
      expect(find.byType(StNavRail), findsOneWidget);
      expect(find.text('ASHA7K2Q'), findsOneWidget);
    });
  });
}
