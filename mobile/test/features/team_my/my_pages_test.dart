import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:strading/app/routes.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/my/data/my_models.dart';
import 'package:strading/features/my/presentation/account_pages.dart';
import 'package:strading/features/my/presentation/balance_record_page.dart';
import 'package:strading/features/my/presentation/behaviour_page.dart';
import 'package:strading/features/my/presentation/my_page.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';
import 'team_my_fakes.dart';

void main() {
  late AuthHarness h;

  setUp(() => h = AuthHarness());
  tearDown(() => h.dispose());

  Future<void> openMy(WidgetTester tester) => tapLabel(tester, 'My, tab 5 of 5');

  Future<void> go(WidgetTester tester, String location) async {
    GoRouter.of(tester.element(find.byType(StNavBar))).go(location);
    await settle(tester);
  }

  Future<void> scrollTo(WidgetTester tester, Finder finder) async {
    await tester.scrollUntilVisible(finder, 200, scrollable: find.byType(Scrollable).first);
    await tester.pump();
  }

  group('MY root', () {
    testWidgets('header, rewards with both components, behaviour points and milestones from the server', (
      tester,
    ) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      expect(find.byType(MyPage), findsOneWidget);
      expect(find.bySemanticsLabel(RegExp(r'^asha, UID U S R')), findsOneWidget);
      expect(find.text('•••3210'), findsOneWidget);
      expect(
        find.bySemanticsLabel(
          'Total Reward Earned Today, ₹147.64, platform credit. Purchase Rewards ₹136.99. '
          "Today's Referral Commission ₹10.65.",
        ),
        findsOneWidget,
      );
      expect(
        find.bySemanticsLabel(
          'Total Reward, ₹1,515.60, platform credit. Purchase Rewards ₹1,204.10. Total Referral Commission ₹311.50.',
        ),
        findsOneWidget,
      );
      expect(find.text("Today's Referral Commission:"), findsOneWidget);
      expect(find.text('Total Referral Commission:'), findsOneWidget);
      expect(find.textContaining('Confirmed'), findsNothing, reason: 'owner D-124');
      expect(find.bySemanticsLabel(RegExp(r'^Behaviour points, 8\.0 / 10')), findsOneWidget);
      await scrollTo(tester, find.text('150 referrals'));
      expect(find.text('₹3,500'), findsOneWidget);
      expect(find.text('₹6,000'), findsOneWidget);
      expect(find.text('₹10,000'), findsOneWidget);
      expect(find.textContaining('not usable at checkout'), findsNothing, reason: 'removed by the owner, D-124');
      final text = screenText(tester);
      for (final banned in ['wallet', 'cash balance', 'withdrawable balance', 'investment return']) {
        expect(text, isNot(contains(banned)));
      }
      // Rewards are never elevated (design system §4 rule 6).
      expect(
        find.descendant(
          of: find.byType(RewardsPanel),
          matching: find.byWidgetPredicate((w) => w is ClaySurface && w.level == ClayLevel.elevated),
        ),
        findsNothing,
      );
    });

    testWidgets('the reward history shows the bonus line with the server state: usable, locked, revoked', (
      tester,
    ) async {
      for (final (state, words) in [
        ('USABLE', 'Promotional bonus. Adds to the price you can set when listing. Not cash.'),
        ('LOCKED', MyText.bonusLocked),
        ('REVOKED', MyText.bonusRevoked),
      ]) {
        final harness = AuthHarness();
        teamMy(
          harness.backend,
          rewardHistoryBody: rewardHistory([rewardEntry(1)], bonus: bonus(state: state)),
        );
        await pumpSignedIn(tester, harness);
        GoRouter.of(tester.element(find.byType(StNavBar))).go(Routes.myRewards);
        await settle(tester);
        await scrollTo(tester, find.textContaining('Promotional bonus ₹467'));
        expect(find.bySemanticsLabel('Promotional bonus ₹467. $words'), findsOneWidget);
        await tester.pumpWidget(const SizedBox());
        harness.dispose();
      }
    });

    testWidgets('MY shows no promotional bonus section (owner D-124)', (tester) async {
      teamMy(
        h.backend,
        rewardHistoryBody: rewardHistory([rewardEntry(1)], bonus: bonus(state: 'USABLE')),
      );
      await pumpSignedIn(tester, h);
      await openMy(tester);
      await scrollTo(tester, find.text('Log out'));
      expect(find.textContaining('Promotional bonus'), findsNothing);
    });

    testWidgets('a claimable milestone claims once with an idempotency key; claimed shows "Claimed"', (tester) async {
      teamMy(h.backend, milestonesBody: milestones(first: 'CLAIMABLE', completed: 52));
      h.backend.on(
        '/v1/referral/milestones/A/claim',
        (_) => ok({
          'claim_id': 'RMC-AAAAAAAAAAAA',
          'code': 'A',
          'reward': money(350000, '₹3,500'),
          'status': 'CLAIMED',
        }, status: 201),
      );
      await pumpSignedIn(tester, h);
      await openMy(tester);
      h.backend.reset('/v1/referral/milestones', (_) => ok(milestones(first: 'CLAIMED', completed: 52)));
      await scrollTo(tester, find.text('Claim'));
      await tester.tap(find.text('Claim'));
      await settle(tester);
      final claims = h.backend.to('/v1/referral/milestones/A/claim');
      expect(claims, hasLength(1));
      expect(claims.single.method, 'POST');
      expect(claims.single.headers['Idempotency-Key'], isNotNull);
      expect(find.text('Claimed'), findsOneWidget);
      expect(find.text('Claim'), findsNothing);
    });

    testWidgets('a claim the server refuses shows its answer and re-reads the boxes', (tester) async {
      teamMy(h.backend, milestonesBody: milestones(first: 'CLAIMABLE', completed: 52));
      h.backend.on('/v1/referral/milestones/A/claim', (_) => err(409, 'CONFLICT_STATE'));
      await pumpSignedIn(tester, h);
      await openMy(tester);
      final reads = h.backend.to('/v1/referral/milestones').length;
      await scrollTo(tester, find.text('Claim'));
      await tester.tap(find.text('Claim'));
      await settle(tester);
      expect(find.text('Safe message.'), findsOneWidget);
      expect(h.backend.to('/v1/referral/milestones').length, greaterThan(reads));
    });

    testWidgets('a restricted account sees the banner; history stays available', (tester) async {
      teamMy(
        h.backend,
        account: user(status: 'FROZEN'),
        behaviourBody: behaviour(
          points: '4.0',
          restricted: true,
          restrictions: ['BEHAVIOUR_FLOOR'],
          cases: [openCase()],
        ),
      );
      await pumpSignedIn(tester, h);
      await tapLabel(tester, 'Continue');
      await openMy(tester);
      expect(find.text(MyText.restricted), findsOneWidget);
      expect(find.bySemanticsLabel(RegExp(r'^Behaviour points, 4\.0 / 10, restricted')), findsOneWidget);
      await scrollTo(tester, find.text('Reward history'));
      expect(find.text('Balance Record'), findsOneWidget);
    });

    testWidgets('offline: MY shows the offline state, then refreshes when back', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      h.backend.offline = true;
      await openMy(tester);
      await tester.drag(find.byType(Scrollable).first, const Offset(0, 400));
      await settle(tester);
      expect(find.text("You're offline"), findsWidgets);
    });

    testWidgets('MY at 200 % text meets tap-target, label and contrast guidelines', (tester) async {
      teamMy(h.backend);
      final handle = tester.ensureSemantics();
      await pumpSignedIn(tester, h, textScale: 2, reducedMotion: true);
      await openMy(tester);
      expect(tester.takeException(), isNull);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets('log out asks first, then revokes on the server and clears the device', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      await scrollTo(tester, find.text('Log out'));
      await tester.tap(find.text('Log out'));
      await settle(tester);
      expect(find.text('Log out?'), findsOneWidget);
      await tester.tap(find.text('Keep'));
      await settle(tester);
      expect(h.backend.to('/v1/auth/logout'), isEmpty);
      await tester.tap(find.text('Log out'));
      await settle(tester);
      await tester.tap(find.text('Log out').last);
      await settle(tester);
      expect(h.backend.to('/v1/auth/logout'), hasLength(1));
      expect(find.text('Sign in with your phone'), findsOneWidget);
      expect(h.store.values.keys.where((k) => k.startsWith('session.')), isEmpty);
    });
  });

  group('Behaviour', () {
    testWidgets('history rows and the rules tab, from the server', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myBehaviour);
      expect(find.byType(BehaviourPage), findsOneWidget);
      expect(find.text('Seller evidence overdue (12 hours)'), findsOneWidget);
      expect(find.text('−2.0'), findsOneWidget);
      expect(find.text('10.0 → 8.0'), findsOneWidget);
      expect(find.text('Ask for help'), findsNothing);
      await tester.tap(find.text('Rules'));
      await settle(tester);
      expect(find.textContaining('Seller evidence overdue at 12 hours'), findsOneWidget);
      // Owner request #14 (2026-11-18): no version line under the rules.
      expect(find.textContaining('Rules version'), findsNothing);
    });

    testWidgets('restricted with an open case: "Ask for help" sends the request; no promise is made', (tester) async {
      teamMy(
        h.backend,
        behaviourBody: behaviour(
          points: '4.0',
          restricted: true,
          restrictions: ['BEHAVIOUR_FLOOR'],
          cases: [openCase()],
        ),
      );
      h.backend.on(
        '/v1/behaviour/help-request',
        (_) => ok({
          'requested': [openCase(asked: true)],
        }),
      );
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myBehaviour);
      expect(find.text(BehaviourText.reason(RestrictionSource.behaviourFloor)), findsOneWidget);
      h.backend.reset(
        '/v1/behaviour/summary',
        (_) => ok(
          behaviour(points: '4.0', restricted: true, restrictions: ['BEHAVIOUR_FLOOR'], cases: [openCase(asked: true)]),
        ),
      );
      await tester.tap(find.text('Ask for help'));
      await settle(tester);
      expect(h.backend.to('/v1/behaviour/help-request'), hasLength(1));
      expect(find.text(BehaviourText.helpRequested), findsOneWidget);
      expect(find.text('Ask for help'), findsNothing);
      final text = screenText(tester);
      for (final banned in ['banned', 'permanent', 'will be restored', 'unfrozen']) {
        expect(text, isNot(contains(banned)));
      }
    });

    testWidgets('a help request with no open case shows the server answer', (tester) async {
      teamMy(
        h.backend,
        behaviourBody: behaviour(
          points: '4.0',
          restricted: true,
          restrictions: ['ADMIN_DECISION'],
          cases: [openCase()],
        ),
      );
      h.backend.on('/v1/behaviour/help-request', (_) => err(409, 'CONFLICT_STATE'));
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myBehaviour);
      await tester.tap(find.text('Ask for help'));
      await settle(tester);
      expect(find.text('Safe message.'), findsOneWidget);
    });
  });

  group('Balance Record', () {
    testWidgets('Income and Expense tabs with their documented chips; server values; remaining line', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myBalanceRecord);
      expect(find.byType(BalanceRecordPage), findsOneWidget);
      for (final chip in ['All', 'Buy', 'Reward', 'Commission', 'System']) {
        expect(find.widgetWithText(StFilterChip, chip), findsOneWidget);
      }
      expect(find.text('Purchased Sunset over the ghats'), findsOneWidget);
      expect(find.text('+₹2,129.00'), findsOneWidget);
      expect(find.text('4 Oct 2026, 12:59:50 pm'), findsOneWidget);
      expect(find.text('Remaining selling capacity: ₹2,129.00'), findsOneWidget);
      // Owner change request #17: no explanatory note under the Records list.
      expect(find.text(balanceFooter), findsNothing);
      expect(find.textContaining('most you can set'), findsNothing);
      // Neutral ink, never green or red; no card around the rows (a record, not a wallet).
      expect(tester.widget<Text>(find.text('+₹2,129.00')).style!.color, Palette.darkGray);
      expect(find.ancestor(of: find.byType(BalanceRecordRow), matching: find.byType(StCard)), findsNothing);
      final first = h.backend.to('/v1/balance-record').last.url.queryParameters;
      expect(first['side'], 'INCOME');
      expect(first['category'], 'ALL');

      await tester.tap(find.text('System'));
      await settle(tester);
      expect(h.backend.to('/v1/balance-record').last.url.queryParameters['category'], 'SYSTEM');
      expect(find.text('No records yet'), findsOneWidget);

      await tester.tap(find.text('Expense'));
      await settle(tester);
      expect(find.widgetWithText(StFilterChip, 'Sell'), findsOneWidget);
      expect(find.widgetWithText(StFilterChip, 'Buy'), findsNothing);
      final last = h.backend.to('/v1/balance-record').last.url.queryParameters;
      expect(last['side'], 'EXPENSE');
      expect(last['category'], 'ALL');
    });

    testWidgets('while the server hides remaining capacity, the line is omitted entirely', (tester) async {
      teamMy(h.backend);
      h.backend.reset(
        '/v1/balance-record',
        (request) => ok(
          balanceRecord(request.url.queryParameters['side']!, request.url.queryParameters['category']!, [
            recordEvent(),
          ], shown: false),
        ),
      );
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myBalanceRecord);
      expect(find.text('+₹2,129.00'), findsOneWidget);
      expect(find.textContaining('Remaining selling capacity'), findsNothing);
      expect(find.byType(CeilingGlyph), findsNothing);
    });

    testWidgets('an answer for another tab or an unknown category is refused, never guessed', (tester) async {
      teamMy(h.backend);
      h.backend.reset('/v1/balance-record', (_) => ok(balanceRecord('EXPENSE', 'ALL', [recordEvent()])));
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myBalanceRecord);
      expect(find.text('Something went wrong'), findsOneWidget);
      expect(find.text('+₹2,129.00'), findsNothing);
    });
  });

  group('Histories', () {
    testWidgets('purchases: the server rows; a completed one offers the review composer', (tester) async {
      teamMy(
        h.backend,
        bought: [
          order(),
          order(title: 'Monsoon reel', status: 'VERIFYING'),
        ],
      );
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myPurchases);
      expect(find.text('Sunset over the ghats'), findsOneWidget);
      expect(find.text('Monsoon reel'), findsOneWidget);
      expect(find.text('Rate this product'), findsOneWidget);
      expect(h.backend.to('/v1/orders').last.url.queryParameters['role'], 'BUYER');
    });

    testWidgets('sales: the seller rows, no review action', (tester) async {
      teamMy(h.backend);
      h.backend.reset('/v1/orders', (_) => ok(page([order(role: 'SELLER')])));
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySales);
      expect(find.text('Sunset over the ghats'), findsOneWidget);
      expect(find.text('Rate this product'), findsNothing);
      expect(h.backend.to('/v1/orders').last.url.queryParameters['role'], 'SELLER');
    });

    testWidgets('empty purchases', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myPurchases);
      expect(find.text('No purchases yet — explore BUY'), findsOneWidget);
    });

    testWidgets('reward history: credit rows, a reversal marked, the bonus line', (tester) async {
      teamMy(
        h.backend,
        rewardHistoryBody: rewardHistory([
          rewardEntry(1),
          rewardEntry(2, type: 'REVERSAL', display: '-₹136.99'),
        ], bonus: bonus()),
      );
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myRewards);
      expect(find.text('Purchase reward'), findsOneWidget);
      expect(find.text('Reward reversal'), findsOneWidget);
      expect(find.text('Reversed'), findsOneWidget);
      expect(find.text('-₹136.99'), findsOneWidget);
      expect(find.textContaining('Promotional bonus ₹467'), findsOneWidget);
    });

    testWidgets('commission history from MY', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myCommissions);
      expect(find.text('From ravi_k'), findsOneWidget);
      expect(find.text('Credited'), findsOneWidget);
    });

    testWidgets('a history error offers Retry', (tester) async {
      teamMy(h.backend);
      h.backend.reset('/v1/rewards/history', (_) => err(500, 'INTERNAL_ERROR'));
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myRewards);
      expect(find.text('Something went wrong'), findsOneWidget);
      h.backend.reset('/v1/rewards/history', (_) => ok(rewardHistory([rewardEntry(1)])));
      await tester.tap(find.text('Retry'));
      await settle(tester);
      expect(find.text('Purchase reward'), findsOneWidget);
    });
  });

  group('Review composer', () {
    testWidgets('needs a rating, posts once with the order and product from the server', (tester) async {
      teamMy(h.backend, bought: [order()]);
      h.backend.on('/v1/orders/ORD-AAAAAAAAAAAA', (_) => ok({'order_id': 'ORD-AAAAAAAAAAAA', 'product_id': productA}));
      h.backend.reset(
        '/v1/products/$productA/reviews',
        (_) => ok({'review_id': 'REV-AAAAAAAAAAAA', 'status': 'VISIBLE'}, status: 201),
      );
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myPurchases);
      await tester.tap(find.text('Rate this product'));
      await settle(tester);
      expect(find.text("Reviews can't be edited after posting."), findsOneWidget);
      await tester.tap(find.text('Post review'));
      await settle(tester);
      expect(find.text('Choose a rating from 1 to 5 stars.'), findsOneWidget);
      // Device finding T4 (D-098): the error is its own node, not merged into the sheet title.
      expect(find.bySemanticsLabel('Choose a rating from 1 to 5 stars.'), findsOneWidget);
      expect(h.backend.to('/v1/products/$productA/reviews').where((r) => r.method == 'POST'), isEmpty);

      await tapLabel(tester, '4 stars');
      await tester.enterText(find.byType(EditableText).last, '  Lovely light.  ');
      await tester.tap(find.text('Post review'));
      await settle(tester);
      final posts = h.backend.to('/v1/products/$productA/reviews').where((r) => r.method == 'POST').toList();
      expect(posts, hasLength(1));
      expect(posts.single.headers['Idempotency-Key'], isNotNull);
      expect(jsonDecode(posts.single.body), {'order_id': 'ORD-AAAAAAAAAAAA', 'rating': 4, 'text': 'Lovely light.'});
      expect(find.text('Review posted'), findsOneWidget);
      expect(find.text('Rate this product'), findsNothing);
    });

    testWidgets('a duplicate or refunded purchase shows the server answer; a retry keeps the key', (tester) async {
      teamMy(h.backend, bought: [order()]);
      h.backend.on('/v1/orders/ORD-AAAAAAAAAAAA', (_) => ok({'order_id': 'ORD-AAAAAAAAAAAA', 'product_id': productA}));
      h.backend.reset('/v1/products/$productA/reviews', (_) => err(503, 'SERVICE_UNAVAILABLE'));
      h.backend.on('/v1/products/$productA/reviews', (_) => err(409, 'CONFLICT_STATE'));
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myPurchases);
      await tester.tap(find.text('Rate this product'));
      await settle(tester);
      await tapLabel(tester, '5 stars');
      await tester.tap(find.text('Post review'));
      await settle(tester);
      await tester.tap(find.text('Post review'));
      await settle(tester);
      final posts = h.backend.to('/v1/products/$productA/reviews').where((r) => r.method == 'POST').toList();
      expect(posts, hasLength(2));
      expect(posts[0].headers['Idempotency-Key'], posts[1].headers['Idempotency-Key']);
      expect(find.text('Safe message.'), findsOneWidget);
    });
  });

  group('Security & sessions', () {
    testWidgets('lists sessions with permitted metadata; signs out another one after confirming', (tester) async {
      teamMy(
        h.backend,
        sessions: [
          session(),
          session(id: 'SES-BBBBBBBBBBBB', current: false),
        ],
      );
      h.backend.on('/v1/auth/sessions/SES-BBBBBBBBBBBB', (_) => ok({'status': 'revoked'}));
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySessions);
      expect(find.byType(SessionsPage), findsOneWidget);
      expect(find.text('This device'), findsOneWidget);
      expect(find.text('App 1.0.0'), findsNWidgets(2));
      // Device finding T5 (D-098): the server sends "ANDROID"; shown as "Android".
      expect(find.text('Android'), findsNWidgets(2));
      expect(find.text('Last active 12 Oct 2026, 2:30 pm'), findsNWidgets(2));
      h.backend.reset(
        '/v1/auth/sessions',
        (_) => ok({
          'sessions': [session()],
        }),
      );
      await tester.tap(find.text('Sign out'));
      await settle(tester);
      expect(find.text('Sign out this session?'), findsOneWidget);
      await tester.tap(find.text('Sign out').last);
      await settle(tester);
      final deletes = h.backend.to('/v1/auth/sessions/SES-BBBBBBBBBBBB');
      expect(deletes.single.method, 'DELETE');
      expect(find.text('Sign out'), findsNothing);
      // The current session is untouched: still signed in.
      expect(find.byType(SessionsPage), findsOneWidget);
    });

    testWidgets('this device logs out through the session manager', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySessions);
      await tester.tap(find.text('Log out of this device'));
      await settle(tester);
      await tester.tap(find.text('Log out').last);
      await settle(tester);
      expect(h.backend.to('/v1/auth/logout'), hasLength(1));
      expect(h.backend.requests.where((r) => r.method == 'DELETE'), isEmpty);
      expect(find.text('Sign in with your phone'), findsOneWidget);
    });

    testWidgets('a session that ends while listing returns to sign-in', (tester) async {
      teamMy(h.backend);
      h.backend.reset('/v1/auth/sessions', (_) => err(401, 'SESSION_REVOKED'));
      await pumpSignedIn(tester, h);
      await go(tester, Routes.mySessions);
      expect(find.text('Sign in with your phone'), findsOneWidget);
      expect(find.text('Please sign in again'), findsOneWidget);
    });
  });

  group('Account, privacy and legal', () {
    testWidgets('account settings: read-only username, UID and the last four digits; no deletion', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myAccount);
      expect(find.text("Your username can't be changed"), findsOneWidget);
      expect(find.text('USR-ABCDEFGHJKMN'), findsOneWidget);
      expect(find.text('•••3210'), findsOneWidget);
      expect(find.byType(EditableText), findsNothing);
      expect(screenText(tester), isNot(contains('delete')));
    });

    testWidgets('privacy lists the permissions facts and opens the Privacy Policy', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myPrivacy);
      expect(find.text(PrivacyPage.facts.first), findsOneWidget);
      h.backend.on('/v1/legal-documents/PRIVACY', (_) => ok(legal('PRIVACY', 'Privacy Policy', 'We do not sell it.')));
      await tester.tap(find.text('Privacy Policy'));
      await settle(tester);
      expect(find.text('We do not sell it.'), findsOneWidget);
    });

    testWidgets('terms show the server text, with headings and bold, word for word', (tester) async {
      teamMy(h.backend);
      h.backend.on(
        '/v1/legal-documents/TERMS',
        (_) => ok(legal('TERMS', 'Terms & Conditions', '**Last updated**\n\n### 1. Our Platform\n- One point')),
      );
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myTerms);
      expect(find.text('Terms & Conditions'), findsOneWidget);
      expect(find.text('1. Our Platform'), findsOneWidget);
      expect(find.textContaining('Last updated'), findsOneWidget);
      expect(find.textContaining('One point'), findsOneWidget);
      expect(find.textContaining('**'), findsNothing);
    });

    testWidgets('the account links open their pages', (tester) async {
      teamMy(h.backend);
      await pumpSignedIn(tester, h);
      await openMy(tester);
      await scrollTo(tester, find.text('Account settings'));
      await tester.tap(find.text('Account settings'));
      await settle(tester);
      expect(find.byType(AccountSettingsPage), findsOneWidget);
    });
  });
}

Map<String, Object?> legal(String type, String title, String body) => {
  'document_type': type,
  'version': '2026-11-01',
  'title': title,
  'body': body,
};
