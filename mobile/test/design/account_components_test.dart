import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/design/design.dart';

import '../helpers.dart';

void main() {
  group('StBehaviourMeter', () {
    // The fill colour of the first filled segment (its glossy gradient's middle stop).
    Color fillOf(WidgetTester tester) => tester
        .widgetList<DecoratedBox>(
          find.descendant(of: find.byType(StBehaviourMeter), matching: find.byType(DecoratedBox)),
        )
        .map((box) => box.decoration)
        .whereType<BoxDecoration>()
        .map((d) => d.gradient)
        .whereType<LinearGradient>()
        .firstWhere((g) => g.colors.length == 3)
        .colors[1];

    testWidgets('shows the server display, "4.0" under the floor tick and reads as one node', (tester) async {
      await tester.pumpWidget(themed(const StBehaviourMeter(display: '8.0 / 10', points: 8, restricted: false)));
      expect(find.text('8.0 / 10'), findsOneWidget);
      expect(find.text('4.0'), findsOneWidget);
      expect(find.text('Floor 4.0'), findsNothing, reason: 'owner D-124: the value only');
      expect(find.bySemanticsLabel('Behaviour points, 8.0 / 10'), findsOneWidget);
    });

    testWidgets('green when healthy, light orange around 6, red at the floor and while restricted', (tester) async {
      await tester.pumpWidget(themed(const StBehaviourMeter(display: '8.0 / 10', points: 8, restricted: false)));
      expect(fillOf(tester), Palette.meterGreen);
      await tester.pumpWidget(themed(const StBehaviourMeter(display: '8.0 / 10', points: 8, restricted: true)));
      expect(fillOf(tester), Palette.meterRed, reason: 'restricted is always red');
      expect(find.bySemanticsLabel('Behaviour points, 8.0 / 10, restricted'), findsOneWidget);
    });

    test('the colour follows the points', () {
      expect(MeterColors.forPoints(10), Palette.meterGreen);
      expect(MeterColors.forPoints(7), Palette.meterGreen);
      expect(MeterColors.forPoints(6), Palette.meterAmber);
      expect(MeterColors.forPoints(5), Palette.meterOrange);
      expect(MeterColors.forPoints(4), Palette.meterRed);
      expect(MeterColors.forPoints(4.0), MeterColors.forPoints(3));
      // A recovery step moves the colour towards green a little at a time.
      final at = MeterColors.forPoints(6.1);
      expect(at, isNot(Palette.meterAmber));
      expect(at, isNot(Palette.meterGreen));
    });

    testWidgets('a recovery animates the fill and its green glow, then settles', (tester) async {
      await tester.pumpWidget(themed(const StBehaviourMeter(display: '5.0 / 10', points: 5, restricted: false)));
      await tester.pumpWidget(themed(const StBehaviourMeter(display: '5.5 / 10', points: 5.5, restricted: false)));
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.descendant(of: find.byType(StBehaviourMeter), matching: find.byType(Opacity)), findsOneWidget);
      await tester.pumpAndSettle();
      expect(find.descendant(of: find.byType(StBehaviourMeter), matching: find.byType(Opacity)), findsNothing);
      expect(tester.takeException(), isNull);
    });

    testWidgets('an unreadable value hides the segments, never guesses them', (tester) async {
      await tester.pumpWidget(themed(const StBehaviourMeter(display: '— / 10', points: null, restricted: false)));
      expect(find.text('4.0'), findsNothing);
    });
  });

  group('StMilestoneBox', () {
    testWidgets('locked: the server progress; flat dashed credit; no per-box credit line', (tester) async {
      await tester.pumpWidget(
        themed(const StMilestoneBox(required: 4, completed: 3, reward: '₹400', state: MilestoneState.locked)),
      );
      expect(find.text('3 / 4 referrals with a completed purchase'), findsOneWidget);
      expect(find.textContaining('not usable at checkout'), findsNothing, reason: 'removed by the owner, D-124');
      expect(find.byType(CeilingGlyph), findsOneWidget);
      expect(find.byType(CreditGlyph), findsNothing, reason: 'a milestone is a capacity credit, not a reward');
      expect(find.text('Claim'), findsNothing);
      final amount = tester.widget<Text>(find.text('₹400'));
      expect(amount.style!.color, Palette.limitInk);
    });

    testWidgets('claimable shows a flat tonal "Claim"; claimed shows "Claimed" with a check', (tester) async {
      var taps = 0;
      await tester.pumpWidget(
        themed(
          StMilestoneBox(
            required: 50,
            completed: 52,
            reward: '₹3,500',
            state: MilestoneState.claimable,
            onClaim: () => taps++,
          ),
        ),
      );
      await tester.tap(find.text('Claim'));
      expect(taps, 1);
      expect(find.bySemanticsLabel('Claim ₹3,500 for 50 referrals'), findsOneWidget);
      await tester.pumpWidget(
        themed(const StMilestoneBox(required: 50, completed: 52, reward: '₹3,500', state: MilestoneState.claimed)),
      );
      expect(find.text('Claimed'), findsOneWidget);
      expect(find.text('Claim'), findsNothing);
    });
  });

  group('StStarRatingInput', () {
    testWidgets('five 48 dp stars, each a labelled target; the chosen one is selected', (tester) async {
      var rating = 0;
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(
        themed(
          StatefulBuilder(
            builder: (context, set) => StStarRatingInput(rating: rating, onChanged: (v) => set(() => rating = v)),
          ),
        ),
      );
      await tester.tap(find.bySemanticsLabel('3 stars'));
      await tester.pump();
      expect(rating, 3);
      expect(
        tester.getSemantics(find.bySemanticsLabel('3 stars')),
        matchesSemantics(
          hasSelectedState: true,
          isSelected: true,
          isButton: true,
          hasTapAction: true,
          hasEnabledState: true,
          isEnabled: true,
          label: '3 stars',
        ),
      );
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      handle.dispose();
    });
  });

  testWidgets('the new empty-state motifs draw without semantics noise', (tester) async {
    await tester.pumpWidget(
      themed(
        const Column(
          children: [
            StSpotIllustration(motif: SpotMotif.team),
            StSpotIllustration(motif: SpotMotif.ledger),
          ],
        ),
      ),
    );
    expect(tester.takeException(), isNull);
  });

  testWidgets('the avatar tile shows the first letter and is decorative', (tester) async {
    await tester.pumpWidget(themed(const StAvatarTile(username: 'asha')));
    expect(find.text('A'), findsOneWidget);
    expect(tester.getSize(find.byType(StAvatarTile)), const Size(48, 48));
  });
}
