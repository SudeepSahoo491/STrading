import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_symbols_icons/symbols.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/messages/presentation/message_box_page.dart';
import 'package:strading/features/promotions/application/bonus_providers.dart';
import 'package:strading/features/promotions/presentation/bonus_rules.dart';
import 'package:strading/features/promotions/presentation/welcome_bonus_overlay.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';
import '../messages/message_fakes.dart';

Map<String, Object?> bonusStatus({bool claimable = true, bool claimed = false}) => {
  'claimable': claimable,
  'bonus': {
    'bonus_id': 'PRM-AAAAAAAAAAAA',
    'amount': money(91200, '₹912'),
    'state': 'USABLE',
    'claimed': claimed,
    'claimed_at': claimed ? '2026-11-03T10:00:00Z' : null,
  },
};

Map<String, Object?> bonusClaim() => {
  'bonus_id': 'PRM-AAAAAAAAAAAA',
  'claim_id': 'PBC-AAAAAAAAAAAA',
  'amount': money(91200, '₹912'),
  'state': 'USABLE',
  'claimed_at': '2026-11-03T10:00:00Z',
};

void main() {
  late AuthHarness h;

  setUp(() => h = AuthHarness());
  tearDown(() => h.dispose());

  group('The welcome bonus claim screen (owner D-124)', () {
    testWidgets('covers Home with the cups, the amount and Claim; nothing behind it can be used', (tester) async {
      marketplace(h.backend);
      h.backend.on('/v1/promotions/bonus', (_) => ok(bonusStatus()));
      await pumpSignedIn(tester, h);
      expect(find.byType(WelcomeBonusOverlay), findsOneWidget);
      expect(find.text(WelcomeBonusText.congratulations), findsOneWidget);
      expect(find.text(WelcomeBonusText.yourBonus.toUpperCase()), findsOneWidget);
      expect(find.text('₹912'), findsOneWidget);
      expect(find.text(WelcomeBonusText.claim), findsOneWidget);
      expect(find.byIcon(Symbols.emoji_events_rounded), findsNWidgets(2));
      // It never tells the user that the app is blocked.
      final text = screenText(tester).toLowerCase();
      for (final banned in ["can't access", 'cannot access', 'blocked', 'must claim', 'wallet']) {
        expect(text, isNot(contains(banned)));
      }
      // The tabs behind it do not react.
      await tester.tap(find.byType(StNavBar), warnIfMissed: false);
      await settle(tester);
      expect(find.byType(WelcomeBonusOverlay), findsOneWidget);
      expect(find.bySemanticsLabel('My, tab 5 of 5'), findsNothing, reason: 'hidden from assistive technology');
    });

    testWidgets('Claim sends one idempotent request; the screen closes only after the server confirms', (tester) async {
      marketplace(h.backend);
      h.backend.on('/v1/promotions/bonus', (_) => ok(bonusStatus()));
      h.backend.on('/v1/promotions/bonus/claim', (_) => ok(bonusClaim(), status: 201));
      await pumpSignedIn(tester, h);
      await tester.tap(find.text(WelcomeBonusText.claim));
      await settle(tester);
      final claims = h.backend.to('/v1/promotions/bonus/claim');
      expect(claims, hasLength(1));
      expect(claims.single.method, 'POST');
      expect(claims.single.headers['Idempotency-Key'], isNotEmpty);
      expect(find.byType(WelcomeBonusOverlay), findsNothing);
      expect(find.text(WelcomeBonusText.claimed('₹912')), findsOneWidget);
      // Home is usable now.
      await tapLabel(tester, 'My, tab 5 of 5');
      expect(find.byType(WelcomeBonusOverlay), findsNothing);
    });

    testWidgets('a failed claim keeps the screen with a short message; the retry reuses the key', (tester) async {
      marketplace(h.backend);
      h.backend.on('/v1/promotions/bonus', (_) => ok(bonusStatus()));
      h.backend.on('/v1/promotions/bonus/claim', (_) => err(503, 'SERVICE_UNAVAILABLE'));
      h.backend.on('/v1/promotions/bonus/claim', (_) => ok(bonusClaim(), status: 201));
      await pumpSignedIn(tester, h);
      await tester.tap(find.text(WelcomeBonusText.claim));
      await settle(tester);
      expect(find.byType(WelcomeBonusOverlay), findsOneWidget);
      expect(find.text(WelcomeBonusText.failed), findsOneWidget);
      await tester.tap(find.text(WelcomeBonusText.claim));
      await settle(tester);
      final keys = h.backend.to('/v1/promotions/bonus/claim').map((r) => r.headers['Idempotency-Key']).toSet();
      expect(h.backend.to('/v1/promotions/bonus/claim').length, greaterThanOrEqualTo(2));
      expect(keys, hasLength(1), reason: 'a retry of the same tap reuses its key');
      expect(find.byType(WelcomeBonusOverlay), findsNothing);
      await tester.pump(WelcomeBonusNotifier.messageDelay); // the badge re-read after the claim
    });

    testWidgets('no claim screen when the server reports nothing to claim, or the read fails', (tester) async {
      for (final answer in [ok(bonusStatus(claimable: false, claimed: true)), err(500, 'INTERNAL_ERROR')]) {
        final harness = AuthHarness();
        marketplace(harness.backend);
        harness.backend.on('/v1/promotions/bonus', (_) => answer);
        await pumpSignedIn(tester, harness);
        expect(find.byType(WelcomeBonusOverlay), findsNothing);
        await tester.pumpWidget(const SizedBox());
        harness.dispose();
      }
    });
  });

  group('The rule book', () {
    testWidgets('"You have claimed …" shows a Rule book link; it opens in the middle and X closes it', (tester) async {
      messages(
        h.backend,
        items: [
          notificationBody(
            1,
            category: 'REWARD',
            template: 'PROMOTION_BONUS_CLAIMED',
            title: 'Bonus claimed',
            body:
                'You have claimed ₹912. You can use it during your product listing. You can read the rule book '
                'from here.',
            target: const {'type': 'BONUS_RULES', 'id': 'PRM-AAAAAAAAAAAA'},
          ),
        ],
      );
      await pumpSignedIn(tester, h);
      await tapLabel(tester, 'Message Box, 2 unread');
      expect(find.byType(MessageBoxPage), findsOneWidget);
      expect(find.text(MessageText.ruleBook), findsOneWidget);
      expect(find.bySemanticsLabel(RegExp('${MessageText.ruleBookHint}\$')), findsOneWidget);
      await tester.tap(find.text('Bonus claimed'));
      await settle(tester);
      expect(find.byType(BonusRulesDialog), findsOneWidget);
      expect(find.text(BonusRules.title), findsOneWidget);
      for (final rule in BonusRules.rules) {
        expect(find.text(rule), findsOneWidget);
      }
      await tester.tap(find.byTooltip('Close'));
      await settle(tester);
      expect(find.byType(BonusRulesDialog), findsNothing);
      expect(find.byType(MessageBoxPage), findsOneWidget, reason: 'it stays in the Message Box');
    });
  });
}
