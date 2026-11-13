import 'dart:ui' show SemanticsFlag;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_symbols_icons/symbols.dart';
import 'package:strading/design/design.dart';

import '../helpers.dart';

void main() {
  group('select card', () {
    testWidgets('one 48 dp node read with its description; selected is not shown by depth alone', (tester) async {
      var taps = 0;
      await tester.pumpWidget(
        themed(
          Column(
            children: [
              StSelectCard(
                title: 'Photo',
                description: 'A still image',
                icon: Symbols.image_rounded,
                selected: true,
                onTap: () => taps++,
              ),
              StSelectCard(title: 'Video', selected: false, onTap: () => taps++),
            ],
          ),
        ),
      );
      final node = tester.getSemantics(find.bySemanticsLabel('Photo. A still image'));
      expect(node.hasFlag(SemanticsFlag.isChecked), isTrue);
      expect(node.hasFlag(SemanticsFlag.isInMutuallyExclusiveGroup), isTrue);
      expect(tester.getSize(find.byType(StSelectCard).first).height, greaterThanOrEqualTo(48));
      // The selected card carries a check and a 2 dp outline besides rising.
      expect(find.byIcon(Symbols.check_rounded), findsOneWidget);
      await tester.tap(find.text('Video'));
      expect(taps, 1);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
    });

    testWidgets('several selected multiple-choice cards stay within the elevated budget', (tester) async {
      await tester.pumpWidget(
        themed(
          Column(
            children: [
              for (var i = 0; i < 5; i++)
                StSelectCard(title: 'Destination $i', multiple: true, selected: true, onTap: () {}),
              StButton(label: 'Continue', onPressed: () {}),
            ],
          ),
        ),
      );
      expect(tester.takeException(), isNull);
      final node = tester.getSemantics(find.bySemanticsLabel('Destination 0'));
      expect(node.hasFlag(SemanticsFlag.isInMutuallyExclusiveGroup), isFalse);
      expect(node.hasFlag(SemanticsFlag.isChecked), isTrue);
    });

    testWidgets('a disabled card says so', (tester) async {
      await tester.pumpWidget(themed(const StSelectCard(title: 'Personal use', selected: false, onTap: null)));
      final node = tester.getSemantics(find.bySemanticsLabel('Personal use'));
      expect(node.hasFlag(SemanticsFlag.isEnabled), isFalse);
    });
  });

  testWidgets('wizard stepper reads "Step 3 of 11, Upload" once and shows the progress', (tester) async {
    await tester.pumpWidget(themed(const StWizardStepper(step: 3, total: 11, label: 'Upload')));
    expect(find.text('Step 3 of 11 · Upload'), findsOneWidget);
    expect(find.bySemanticsLabel('Step 3 of 11, Upload'), findsOneWidget);
    expect(find.byType(StLinearProgress), findsOneWidget);
  });

  testWidgets('a sensitive field asks the keyboard not to suggest or learn', (tester) async {
    await tester.pumpWidget(themed(const StTextField(label: 'Account number', sensitive: true)));
    final field = tester.widget<TextField>(find.byType(TextField));
    expect(field.autocorrect, isFalse);
    expect(field.enableSuggestions, isFalse);
    expect(field.enableIMEPersonalizedLearning, isFalse);
    await tester.pumpWidget(themed(const StTextField(label: 'Name')));
    expect(tester.widget<TextField>(find.byType(TextField)).enableSuggestions, isTrue);
  });
}
