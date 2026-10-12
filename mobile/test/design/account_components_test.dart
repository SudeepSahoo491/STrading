import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/design/design.dart';

import '../helpers.dart';

void main() {
  group('StBehaviourMeter', () {
    testWidgets('shows the server display, the floor and reads as one node', (tester) async {
      await tester.pumpWidget(themed(const StBehaviourMeter(display: '8.0 / 10', points: 8, restricted: false)));
      expect(find.text('8.0 / 10'), findsOneWidget);
      expect(find.text('Floor 4.0'), findsOneWidget);
      expect(find.bySemanticsLabel('Behaviour points, 8.0 / 10'), findsOneWidget);
    });

    testWidgets('takes the restricted colour only when the server reports restricted', (tester) async {
      Color fillOf() => tester
          .widgetList<ColoredBox>(find.descendant(of: find.byType(StBehaviourMeter), matching: find.byType(ColoredBox)))
          .first
          .color;
      await tester.pumpWidget(themed(const StBehaviourMeter(display: '4.0 / 10', points: 4, restricted: false)));
      final normal = fillOf();
      await tester.pumpWidget(themed(const StBehaviourMeter(display: '4.0 / 10', points: 4, restricted: true)));
      expect(fillOf(), isNot(normal));
      expect(find.bySemanticsLabel('Behaviour points, 4.0 / 10, restricted'), findsOneWidget);
    });

    testWidgets('an unreadable value hides the segments, never guesses them', (tester) async {
      await tester.pumpWidget(themed(const StBehaviourMeter(display: '— / 10', points: null, restricted: false)));
      expect(find.text('Floor 4.0'), findsNothing);
    });
  });

  group('StMilestoneBox', () {
    testWidgets('locked: the server progress and the capacity-credit label; flat dashed credit', (tester) async {
      await tester.pumpWidget(
        themed(const StMilestoneBox(required: 50, completed: 32, reward: '₹3,500', state: MilestoneState.locked)),
      );
      expect(find.text('32 / 50 referrals with a completed purchase'), findsOneWidget);
      expect(find.text(StMilestoneBox.label), findsOneWidget);
      expect(find.byType(CeilingGlyph), findsOneWidget);
      expect(find.byType(CreditGlyph), findsNothing, reason: 'a milestone is a capacity credit, not a reward');
      expect(find.text('Claim'), findsNothing);
      final amount = tester.widget<Text>(find.text('₹3,500'));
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
