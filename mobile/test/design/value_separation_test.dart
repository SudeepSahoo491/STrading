import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/design/design.dart';

import '../helpers.dart';

void main() {
  group('real money', () {
    testWidgets('is neutral Dark Gray and carries no credit glyph', (tester) async {
      await tester.pumpWidget(themed(const MoneyAmount(display: '₹2,129', size: AmountSize.l, label: 'Order amount')));
      final text = tester.widget<Text>(find.text('₹2,129'));
      expect(text.style!.color, Palette.darkGray);
      expect(text.style!.fontSize, AppType.amountL.fontSize);
      expect(find.byType(CreditGlyph), findsNothing);
      expect(find.bySemanticsLabel('Order amount, ₹2,129'), findsOneWidget);
    });

    test('the extra-large size is reserved for the amount to pay', () {
      expect(() => MoneyAmount(display: '₹2,129', size: AmountSize.xl), throwsAssertionError);
      expect(const MoneyAmount(display: '₹2,129', size: AmountSize.xl, payable: true).payable, isTrue);
    });
  });

  group('platform credit', () {
    testWidgets('is Charcoal Violet with the credit glyph and a label', (tester) async {
      await tester.pumpWidget(themed(const CreditAmount(display: '₹136.99', label: 'Purchase Reward')));
      expect(tester.widget<Text>(find.text('₹136.99')).style!.color, Palette.charcoalViolet);
      expect(find.byType(CreditGlyph), findsOneWidget);
      expect(find.text('Purchase Reward'), findsOneWidget);
      expect(find.bySemanticsLabel('Purchase Reward, ₹136.99, platform credit'), findsOneWidget);
    });

    testWidgets('a pending reward says so in words', (tester) async {
      await tester.pumpWidget(themed(const CreditAmount(display: '₹94.90', label: 'Purchase Reward', pending: true)));
      expect(find.text('Pending'), findsOneWidget);
    });

    test('is never shown at the largest size and always has a label', () {
      expect(() => CreditAmount(display: '₹1', label: 'Purchase Reward', size: AmountSize.xl), throwsAssertionError);
      expect(() => CreditAmount(display: '₹1', label: ''), throwsAssertionError);
    });
  });

  group('remaining selling capacity', () {
    testWidgets('uses the exact wording, the ceiling glyph and a flat dashed boundary', (tester) async {
      await tester.pumpWidget(themed(const CapacityIndicator(display: '₹2,154.00')));
      expect(find.text('Remaining selling capacity: ₹2,154.00'), findsOneWidget);
      expect(find.byType(CeilingGlyph), findsOneWidget);
      expect(find.byType(ClaySurface), findsNothing, reason: 'capacity is never tactile');
      expect(find.byType(CreditGlyph), findsNothing);
      final text = tester.widget<Text>(find.text('Remaining selling capacity: ₹2,154.00'));
      expect(text.style!.color, Palette.limitInk);
    });

    testWidgets('the price step uses the UI_SPEC wording', (tester) async {
      await tester.pumpWidget(
        themed(const CapacityIndicator(display: '₹2,154', wording: CapacityWording.maximumPrice)),
      );
      expect(find.text('Maximum price you can set: ₹2,154'), findsOneWidget);
    });

    test('the constant is exactly the approved wording', () {
      expect(kRemainingSellingCapacity, 'Remaining selling capacity');
    });
  });

  group('Balance Record amounts', () {
    testWidgets('signed amounts are neutral for income and expense', (tester) async {
      await tester.pumpWidget(
        themed(
          const Column(
            children: [
              SignedAmount(display: '+₹500.00'),
              SignedAmount(display: '−₹299.00'),
            ],
          ),
        ),
      );
      expect(tester.widget<Text>(find.text('+₹500.00')).style!.color, Palette.darkGray);
      expect(tester.widget<Text>(find.text('−₹299.00')).style!.color, Palette.darkGray);
      expect(find.bySemanticsLabel('plus ₹500.00'), findsOneWidget);
      expect(find.bySemanticsLabel('minus ₹299.00'), findsOneWidget);
    });
  });
}
