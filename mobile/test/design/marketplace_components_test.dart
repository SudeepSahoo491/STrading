import 'dart:ui' show SemanticsFlag;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_symbols_icons/symbols.dart';
import 'package:strading/design/design.dart';

import '../helpers.dart';

void main() {
  group('found while building HOME and BUY', () {
    testWidgets('a button in a stretched column is centred where its tap lands', (tester) async {
      var taps = 0;
      await tester.pumpWidget(
        themed(
          Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [StButton.text(label: 'Not now', onPressed: () => taps++)],
          ),
        ),
      );
      final row = tester.getRect(find.byType(StButton));
      final label = tester.getRect(find.text('Not now'));
      expect((label.center.dx - row.center.dx).abs(), lessThan(1), reason: 'not stuck in the top-left corner');
      await tester.tapAt(row.center);
      expect(taps, 1);
    });

    testWidgets('an action next to a heading is its own TalkBack node, not merged into the heading', (tester) async {
      var taps = 0;
      await tester.pumpWidget(
        themed(
          StStateBlock(
            motif: SpotMotif.error,
            title: 'Something went wrong',
            message: 'Try again.',
            action: StButton.secondary(label: 'Retry', onPressed: () => taps++),
          ),
        ),
      );
      final retry = tester.getSemantics(find.bySemanticsLabel('Retry'));
      expect(retry.hasFlag(SemanticsFlag.isButton), isTrue);
      expect(retry.hasFlag(SemanticsFlag.isHeader), isFalse);
      final heading = tester.getSemantics(find.bySemanticsLabel('Something went wrong'));
      expect(heading.hasFlag(SemanticsFlag.isHeader), isTrue);
      expect(heading.hasFlag(SemanticsFlag.isButton), isFalse);
    });

    testWidgets('each segmented tab is a full 48 dp target', (tester) async {
      await tester.pumpWidget(
        themed(StSegmentedTabs(labels: const ['Bought', 'Sold', 'Listed'], selectedIndex: 0, onChanged: (_) {})),
      );
      for (final label in ['Bought', 'Sold', 'Listed']) {
        expect(tester.getSemantics(find.bySemanticsLabel(label)).rect.height, greaterThanOrEqualTo(48), reason: label);
      }
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
    });
  });

  group('value presentation', () {
    testWidgets('the rewards card: credit glyph, violet amount, "Platform credit, not cash", never elevated', (
      tester,
    ) async {
      await tester.pumpWidget(themed(const StRewardCard(display: '₹136.99')));
      expect(find.byType(CreditGlyph), findsOneWidget);
      expect(tester.widget<Text>(find.text('₹136.99')).style!.color, Palette.charcoalViolet);
      expect(find.text('Platform credit, not cash'), findsOneWidget);
      expect(find.bySemanticsLabel('Total Purchase Rewards, ₹136.99, platform credit, not cash'), findsOneWidget);
      expect(tester.widget<ClaySurface>(find.byType(ClaySurface)).level, ClayLevel.subtle);
      expect(find.byType(CapacityIndicator), findsNothing);
    });

    testWidgets('a credit chip is never a bare violet number', (tester) async {
      await tester.pumpWidget(themed(const StCreditChip(text: '₹136.99 (6.2% + ₹5)')));
      expect(find.byType(CreditGlyph), findsOneWidget);
      expect(find.bySemanticsLabel('Purchase Reward, ₹136.99 (6.2% + ₹5), platform credit'), findsOneWidget);
    });

    testWidgets('a pending reward shows the schedule icon and the words', (tester) async {
      await tester.pumpWidget(
        themed(
          const CreditAmount(
            display: '₹136.99',
            label: 'Purchase Reward',
            pending: true,
            pendingText: 'Pending until verified',
          ),
        ),
      );
      expect(find.byIcon(Symbols.schedule_rounded), findsOneWidget);
      expect(find.text('Pending until verified'), findsOneWidget);
      expect(
        find.bySemanticsLabel('Purchase Reward, ₹136.99, platform credit, pending until verified'),
        findsOneWidget,
      );
    });
  });

  group('content components', () {
    testWidgets('the media card: two focus targets, price as money, reward as credit, no seller', (tester) async {
      var opened = 0;
      var bought = 0;
      await tester.pumpWidget(
        themed(
          StMediaRowCard(
            preview: const StProductTypeTile(icon: Symbols.image_rounded),
            title: 'Sunset',
            typeLabel: 'Photo',
            licenceLabel: 'Transferable',
            licenceIcon: Symbols.swap_horiz_rounded,
            price: '₹2,129',
            rewardText: '₹136.99 (6.2% + ₹5)',
            onOpen: () => opened++,
            onBuy: () => bought++,
          ),
        ),
      );
      expect(tester.widget<Text>(find.text('₹2,129')).style!.color, Palette.darkGray);
      expect(tester.widget<Text>(find.text('₹136.99 (6.2% + ₹5)')).style!.color, Palette.charcoalViolet);
      expect(
        find.bySemanticsLabel(
          'Sunset, Photo, Transferable, price ₹2,129, Purchase Reward ₹136.99 (6.2% + ₹5), platform credit',
        ),
        findsOneWidget,
      );
      await tester.tap(find.text('Sunset'));
      await tester.tap(find.bySemanticsLabel('Buy Sunset'));
      expect((opened, bought), (1, 1));
      // Card contents stay flat: no clay inside the card (design system §6.4).
      expect(tester.takeException(), isNull);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
    });

    testWidgets('radio rows are a mutually exclusive group with 48 dp rows', (tester) async {
      await tester.pumpWidget(
        themed(
          Column(
            children: [
              StRadioRow(label: 'Newest', selected: true, onTap: () {}),
              StRadioRow(label: 'Price low to high', selected: false, onTap: () {}),
            ],
          ),
        ),
      );
      final selected = tester.getSemantics(find.bySemanticsLabel('Newest'));
      expect(selected.hasFlag(SemanticsFlag.isInMutuallyExclusiveGroup), isTrue);
      expect(selected.hasFlag(SemanticsFlag.isChecked), isTrue);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
    });

    testWidgets('the active-order strip reads the order and the server\'s next action', (tester) async {
      var taps = 0;
      await tester.pumpWidget(
        themed(
          StActiveOrderStrip(title: 'Sunset', action: 'Pay and submit your payment evidence', onTap: () => taps++),
        ),
      );
      await tester.tap(find.bySemanticsLabel('Sunset, Pay and submit your payment evidence'));
      expect(taps, 1);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
    });

    testWidgets('reviews: stars are read as a rating, names stay masked', (tester) async {
      await tester.pumpWidget(
        themed(const StReviewItem(rating: 4, reviewer: 'su***p', date: '5 Oct 2026', text: 'Nice')),
      );
      expect(find.bySemanticsLabel(RegExp('Rated 4 out of 5')), findsOneWidget);
      expect(find.text('su***p'), findsOneWidget);
    });

    testWidgets('the identity block is one 48 dp target that copies the UID on long-press', (tester) async {
      var copies = 0;
      await tester.pumpWidget(
        themed(
          Builder(
            builder: (context) => SizedBox(
              height: StIdentityTopBar.heightFor(context),
              child: StIdentityTopBar(
                username: 'asha',
                uid: 'USR-ABCDEFGHJKMN',
                phoneLast4: '3210',
                height: StIdentityTopBar.heightFor(context),
                messageBox: const SizedBox.shrink(),
                onCopyUid: () => copies++,
              ),
            ),
          ),
        ),
      );
      final node = tester.getSemantics(find.bySemanticsLabel(RegExp('^asha, UID U S R')));
      expect(node.rect.height, greaterThanOrEqualTo(48));
      await tester.longPress(find.text('USR-ABCDEFGHJKMN'));
      expect(copies, 1);
      expect(find.textContaining('9876'), findsNothing);
    });

    testWidgets('empty-state motifs and the definition list survive 200 % text', (tester) async {
      await tester.pumpWidget(
        themed(
          const Column(
            children: [
              StStateBlock(motif: SpotMotif.shelf, title: 'No products in this range', message: 'Try another range.'),
              StStateBlock(motif: SpotMotif.seal, title: 'No purchases yet', message: 'Products appear here.'),
              StStateBlock(motif: SpotMotif.tag, title: 'No listings yet', message: 'Listings appear here.'),
              StDefinitionList(entries: [('Licence type', 'Personal use, resellable'), ('Size', '2.4 MB')]),
            ],
          ),
          textScale: 2,
        ),
      );
      expect(tester.takeException(), isNull);
    });
  });
}
