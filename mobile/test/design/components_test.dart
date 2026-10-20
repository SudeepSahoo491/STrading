import 'dart:ui' show SemanticsAction, SemanticsFlag;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_symbols_icons/symbols.dart';
import 'package:strading/design/design.dart';

import '../helpers.dart';

void main() {
  group('StButton states', () {
    testWidgets('default: tapping calls the action', (tester) async {
      var taps = 0;
      await tester.pumpWidget(themed(StButton(label: 'Buy now', onPressed: () => taps++)));
      await tester.tap(find.text('Buy now'));
      expect(taps, 1);
    });

    testWidgets('disabled: flat, no action, announced as disabled', (tester) async {
      await tester.pumpWidget(themed(const StButton(label: 'Buy now', onPressed: null)));
      final surface = tester.widget<ClaySurface>(find.byType(ClaySurface));
      expect(surface.level, ClayLevel.flat);
      expect(surface.color, AppColors.light.surfaceInset);
      final node = tester.getSemantics(find.byType(StButton));
      expect(node.hasFlag(SemanticsFlag.isEnabled), isFalse);
    });

    testWidgets('loading: spinner, no action, width unchanged', (tester) async {
      var taps = 0;
      await tester.pumpWidget(themed(StButton(label: 'Submit evidence', onPressed: () => taps++)));
      final width = tester.getSize(find.byType(StButton)).width;
      await tester.pumpWidget(themed(StButton(label: 'Submit evidence', loading: true, onPressed: () => taps++)));
      expect(find.byType(CircularProgressIndicator), findsOneWidget);
      await tester.tap(find.byType(StButton), warnIfMissed: false);
      expect(taps, 0);
      expect(tester.getSize(find.byType(StButton)).width, width);
    });

    testWidgets('pressed: the fill darkens and the surface sinks', (tester) async {
      await tester.pumpWidget(themed(StButton(label: 'Buy now', onPressed: () {})));
      final gesture = await tester.startGesture(tester.getCenter(find.text('Buy now')));
      await tester.pump(const Duration(milliseconds: 200));
      final surface = tester.widget<ClaySurface>(find.byType(ClaySurface));
      expect(surface.pressed, isTrue);
      expect(surface.color, AppColors.light.primaryPressed);
      await gesture.up();
    });

    testWidgets('focused: a ring is drawn (not colour or shadow alone)', (tester) async {
      FocusManager.instance.highlightStrategy = FocusHighlightStrategy.alwaysTraditional;
      await tester.pumpWidget(themed(StButton(label: 'Buy now', onPressed: () {})));
      await tester.sendKeyEvent(LogicalKeyboardKey.tab);
      await tester.pump();
      expect(find.byWidgetPredicate((w) => w.runtimeType.toString() == '_FocusRing'), findsOneWidget);
    });

    testWidgets('primary is elevated Cyprus clay; secondary has a 3:1 outline', (tester) async {
      await tester.pumpWidget(
        themed(
          Column(
            children: [
              StButton(label: 'Primary', onPressed: () {}),
              StButton.secondary(label: 'Secondary', onPressed: () {}),
            ],
          ),
        ),
      );
      final surfaces = tester.widgetList<ClaySurface>(find.byType(ClaySurface)).toList();
      expect(surfaces[0].level, ClayLevel.elevated);
      expect(surfaces[0].color, Palette.cyprus);
      expect(surfaces[1].level, ClayLevel.subtle);
      expect(surfaces[1].border, isNotNull);
    });

    testWidgets('targets are at least 48 dp, including text buttons', (tester) async {
      await tester.pumpWidget(themed(StButton.text(label: 'Report', onPressed: () {})));
      final size = tester.getSize(find.byType(StButton));
      expect(size.height, greaterThanOrEqualTo(48));
      expect(size.width, greaterThanOrEqualTo(48));
    });
  });

  testWidgets('floating icon button: 48 dp target, labelled with its unread count', (tester) async {
    await tester.pumpWidget(
      themed(
        StFloatingIconButton(
          icon: Symbols.inbox_rounded,
          semanticLabel: 'Message Box',
          badgeCount: 3,
          onPressed: () {},
        ),
      ),
    );
    expect(tester.getSize(find.byType(StFloatingIconButton)), const Size(48, 48));
    expect(find.bySemanticsLabel('Message Box, 3 unread'), findsOneWidget);
    expect(StBadge.labelFor(120), '99+');
  });

  testWidgets('status pills always show an icon and text', (tester) async {
    await tester.pumpWidget(
      themed(const StStatusPill(family: StatusFamily.restricted, label: 'Restricted', icon: Symbols.lock_rounded)),
    );
    expect(find.text('Restricted'), findsOneWidget);
    expect(find.byIcon(Symbols.lock_rounded), findsOneWidget);
    expect(find.bySemanticsLabel('Restricted'), findsOneWidget);
  });

  group('selection', () {
    testWidgets('a selected chip shows a check and is announced as selected', (tester) async {
      await tester.pumpWidget(
        themed(
          Row(
            children: [
              StFilterChip(label: '₹500–₹1,999', selected: true, onSelected: (_) {}),
              StFilterChip(label: '₹100–₹500', selected: false, onSelected: (_) {}),
            ],
          ),
        ),
      );
      expect(find.byIcon(Symbols.check_rounded), findsOneWidget);
      final selected = tester.getSemantics(find.bySemanticsLabel('₹500–₹1,999'));
      expect(selected.hasFlag(SemanticsFlag.isSelected), isTrue);
    });

    testWidgets('segmented tabs report the tapped index', (tester) async {
      int? picked;
      await tester.pumpWidget(
        themed(StSegmentedTabs(labels: const ['Income', 'Expense'], selectedIndex: 0, onChanged: (i) => picked = i)),
      );
      await tester.tap(find.text('Expense'));
      expect(picked, 1);
    });
  });

  group('inputs', () {
    testWidgets('a field error shows text with the accessible error colour', (tester) async {
      await tester.pumpWidget(
        themed(const StTextField(label: 'Price', prefixText: '₹', errorText: 'The minimum price is ₹101')),
      );
      final message = tester.widget<Text>(find.text('The minimum price is ₹101'));
      expect(message.style!.color, Palette.truePinkDeep);
      expect(find.text('Price'), findsOneWidget, reason: 'labels stay visible above the field');
    });

    testWidgets('a fixed prefix is visible on an empty field; an error draws the error outline', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(themed(const StTextField(label: 'Mobile number', prefixText: '+91')));
      expect(find.text('+91'), findsOneWidget);
      expect(tester.getSize(find.text('+91')).width, greaterThan(0));
      InputDecoration decoration() => tester.widget<TextField>(find.byType(TextField)).decoration!;
      expect((decoration().enabledBorder! as OutlineInputBorder).borderSide.color, Palette.borderStrong);
      await tester.pumpWidget(
        themed(const StTextField(label: 'Mobile number', prefixText: '+91', errorText: 'Enter a valid number')),
      );
      expect((decoration().enabledBorder! as OutlineInputBorder).borderSide.color, Palette.truePink);
      expect((decoration().focusedBorder! as OutlineInputBorder).borderSide.color, Palette.truePink);
      expect(
        find.bySemanticsLabel(RegExp('^Mobile number')),
        findsOneWidget,
        reason: 'the field carries its label once',
      );
      handle.dispose();
    });

    testWidgets('the OTP field completes after six digits', (tester) async {
      String? code;
      await tester.pumpWidget(themed(StOtpField(onCompleted: (value) => code = value)));
      await tester.enterText(find.byType(TextField), '482913');
      await tester.pump();
      expect(code, '482913');
      expect(find.text('4'), findsOneWidget);
    });
  });

  group('payment building blocks', () {
    testWidgets('copy field copies the full value and confirms', (tester) async {
      String? copied;
      await tester.pumpWidget(
        themed(
          StCopyField(
            label: 'Account number',
            value: '502100004417239',
            displayValue: '5021 0000 4417 239',
            copy: (value) async => copied = value,
          ),
        ),
      );
      await tester.tap(find.byType(IconButton));
      await tester.pump();
      expect(copied, '502100004417239');
      expect(find.byIcon(Symbols.check_rounded), findsOneWidget);
      await tester.pump(const Duration(seconds: 2));
      expect(find.byIcon(Symbols.content_copy_rounded), findsOneWidget);
    });

    testWidgets('countdown formats time and switches to the warning state at 5 minutes', (tester) async {
      expect(StCountdown.format(const Duration(minutes: 18, seconds: 4)), '18:04');
      expect(StCountdown.format(const Duration(seconds: -3)), '00:00');
      await tester.pumpWidget(
        themed(
          const StCountdown(
            remaining: Duration(minutes: 4, seconds: 41),
            total: Duration(minutes: 29),
            label: 'Order locked for you',
          ),
        ),
      );
      expect(find.text('5 minutes left'), findsOneWidget);
      expect(find.text('04:41'), findsOneWidget);
    });

    testWidgets('an empty evidence card is an inset well, never dashed', (tester) async {
      await tester.pumpWidget(
        themed(
          StEvidenceCard(
            state: EvidenceState.empty,
            title: 'Add payment screenshot',
            hint: 'JPEG, PNG or WebP · up to 8 MiB',
            onPick: () {},
          ),
        ),
      );
      expect(tester.widget<ClaySurface>(find.byType(ClaySurface)).level, ClayLevel.inset);
      expect(find.byType(CapacityIndicator), findsNothing);
    });

    testWidgets('timeline items announce their state in words', (tester) async {
      await tester.pumpWidget(
        themed(const StTimelineItem(title: "Seller's evidence", state: TimelineNodeState.current)),
      );
      expect(find.bySemanticsLabel("Seller's evidence, current step"), findsOneWidget);
    });
  });

  group('found on the Android device (physical-device verification)', () {
    bool tappable(WidgetTester tester, Finder finder) =>
        tester.getSemantics(finder).getSemanticsData().hasAction(SemanticsAction.tap);

    testWidgets('every button-like control exposes a tap action for TalkBack', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(
        themed(
          Column(
            children: [
              StButton(label: 'Send OTP', onPressed: () {}),
              StFloatingIconButton(icon: Symbols.arrow_back_rounded, semanticLabel: 'Back', onPressed: () {}),
              StFilterChip(label: 'Band', selected: false, onSelected: (_) {}),
              StSegmentedTabs(labels: const ['Income', 'Expense'], selectedIndex: 0, onChanged: (_) {}),
              StExtendedFab(icon: Symbols.support_agent_rounded, label: 'Customer Care', onPressed: () {}),
              const StButton(label: 'Disabled', onPressed: null),
            ],
          ),
        ),
      );
      expect(tappable(tester, find.byType(StButton).first), isTrue);
      expect(tappable(tester, find.byType(StFloatingIconButton)), isTrue);
      expect(tappable(tester, find.byType(StFilterChip)), isTrue);
      expect(tappable(tester, find.bySemanticsLabel('Expense')), isTrue);
      expect(tappable(tester, find.byType(StExtendedFab)), isTrue);
      expect(tappable(tester, find.byType(StButton).last), isFalse, reason: 'a disabled button offers no action');
      handle.dispose();
    });

    testWidgets('the collapsed Customer Care button is a circle that keeps its label and its action (C-9)', (
      tester,
    ) async {
      final handle = tester.ensureSemantics();
      var taps = 0;
      await tester.pumpWidget(
        themed(
          Center(
            child: StExtendedFab(
              icon: Symbols.support_agent_rounded,
              label: 'Customer Care',
              extended: false,
              onPressed: () => taps++,
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Customer Care'), findsNothing);
      expect(find.bySemanticsLabel('Customer Care'), findsOneWidget);
      final size = tester.getSize(find.byType(StExtendedFab));
      expect(size.width, size.height);
      expect(size.height, greaterThanOrEqualTo(48));
      expect(tappable(tester, find.byType(StExtendedFab)), isTrue);
      await tester.tap(find.byType(StExtendedFab));
      expect(taps, 1);
      handle.dispose();
    });

    testWidgets('the semantic tap runs the action', (tester) async {
      final handle = tester.ensureSemantics();
      var taps = 0;
      await tester.pumpWidget(themed(StButton(label: 'Verify', onPressed: () => taps++)));
      tester.semantics.tap(find.semantics.byLabel('Verify'));
      expect(taps, 1);
      handle.dispose();
    });

    testWidgets('a button keeps its own height inside a parent with bounded height', (tester) async {
      await tester.pumpWidget(
        themed(
          SizedBox(
            height: 600,
            child: Align(
              alignment: Alignment.topLeft,
              child: StButton.secondary(label: 'Sign out', onPressed: () {}),
            ),
          ),
        ),
      );
      // 48 dp plus the secondary outline; never stretched to the parent's height.
      expect(tester.getSize(find.byType(StButton)).height, lessThanOrEqualTo(Sizes.button + 2));
    });

    testWidgets('the OTP field is one TalkBack text field with its label', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(themed(StOtpField(onCompleted: (_) {})));
      final field = find.bySemanticsLabel(RegExp('Verification code'));
      expect(field, findsOneWidget);
      expect(tester.getSemantics(field).getSemanticsData().hasFlag(SemanticsFlag.isTextField), isTrue);
      handle.dispose();
    });
  });

  group('accessibility baseline', () {
    testWidgets('component panel meets tap-target, labelling and contrast guidelines', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(
        themed(
          Column(
            children: [
              StButton(label: 'Buy now', onPressed: () {}),
              StButton.secondary(label: 'Back', onPressed: () {}),
              StButton.text(label: 'Explain the rule', onPressed: () {}),
              StFloatingIconButton(icon: Symbols.inbox_rounded, semanticLabel: 'Message Box', onPressed: () {}),
              StFilterChip(label: '₹2,000–₹10,000', selected: false, onSelected: (_) {}),
              const StStatusPill(family: StatusFamily.info, label: 'Verifying', icon: Symbols.hourglass_top_rounded),
            ],
          ),
        ),
      );
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets('layouts survive 200 % text scaling without overflow', (tester) async {
      await tester.pumpWidget(
        themed(
          Column(
            children: [
              StListRow(
                title: 'Level-1 referral commission',
                subtitle: '4 Oct 2026, 12:59:50 am',
                trailing: const SignedAmount(display: '+₹10.64'),
                onTap: () {},
              ),
              const MoneyAmount(display: '₹1,25,000.00', size: AmountSize.l, label: 'Order amount'),
              const CapacityIndicator(display: '₹2,154.00'),
            ],
          ),
          textScale: 2,
        ),
      );
      expect(tester.takeException(), isNull);
    });

    testWidgets('press depth animates with the approved timing, and not under reduced motion', (tester) async {
      Future<Duration> pressDuration({required bool reduced}) async {
        await tester.pumpWidget(
          themed(
            StButton(label: 'Buy now', onPressed: () {}),
            disableAnimations: reduced,
          ),
        );
        final gesture = await tester.startGesture(tester.getCenter(find.text('Buy now')));
        await tester.pump(const Duration(milliseconds: 200));
        final container = tester.widget<AnimatedContainer>(
          find.descendant(of: find.byType(ClaySurface), matching: find.byType(AnimatedContainer)),
        );
        await gesture.up();
        await tester.pumpAndSettle();
        return container.duration;
      }

      expect(await pressDuration(reduced: false), AppMotion.pressIn);
      expect(await pressDuration(reduced: true), Duration.zero);
    });

    testWidgets('reduced motion turns animation durations to zero', (tester) async {
      late Duration resolved;
      await tester.pumpWidget(
        themed(
          Builder(
            builder: (context) {
              resolved = AppMotion.of(context, AppMotion.page);
              return const SizedBox();
            },
          ),
          disableAnimations: true,
        ),
      );
      expect(resolved, Duration.zero);
    });
  });
}
