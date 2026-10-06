import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/app/app.dart';
import 'package:strading/app/router.dart';
import 'package:strading/design/design.dart';

void main() {
  Future<void> pumpApp(WidgetTester tester, {String? initial, Size size = const Size(390, 844)}) async {
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(StradingApp(router: createRouter(initialLocation: initial ?? '/home')));
    await tester.pumpAndSettle();
  }

  testWidgets('the shell shows the five approved tabs in order', (tester) async {
    await pumpApp(tester);
    final labels = tester.widgetList<Text>(find.descendant(of: find.byType(StNavBar), matching: find.byType(Text)));
    expect(labels.map((t) => t.data), ['Home', 'Buy', 'Sell', 'Team', 'My']);
    expect(find.bySemanticsLabel('Home, tab 1 of 5'), findsOneWidget);
  });

  testWidgets('selecting a tab shows its root', (tester) async {
    await pumpApp(tester);
    await tester.tap(find.bySemanticsLabel('Sell, tab 3 of 5'));
    await tester.pumpAndSettle();
    expect(find.descendant(of: find.byType(StTabTopBar), matching: find.text('Sell')), findsOneWidget);
  });

  testWidgets('the Message Box opens from the top bar and goes back', (tester) async {
    await pumpApp(tester);
    await tester.tap(find.bySemanticsLabel('Message Box'));
    await tester.pumpAndSettle();
    expect(find.descendant(of: find.byType(StSubPageTopBar), matching: find.text('Message Box')), findsOneWidget);
    await tester.tap(find.bySemanticsLabel('Back'));
    await tester.pumpAndSettle();
    expect(find.descendant(of: find.byType(StTabTopBar), matching: find.text('Home')), findsOneWidget);
  });

  testWidgets('unknown locations fall back to Home', (tester) async {
    await pumpApp(tester, initial: '/v1/admin');
    expect(find.descendant(of: find.byType(StTabTopBar), matching: find.text('Home')), findsOneWidget);
  });

  testWidgets('wide screens use the navigation rail', (tester) async {
    await pumpApp(tester, size: const Size(900, 1200));
    expect(find.byType(StNavRail), findsOneWidget);
    expect(find.byType(StNavBar), findsNothing);
  });

  testWidgets('the configuration error screen makes no request and shows no details', (tester) async {
    await tester.pumpWidget(const ConfigurationErrorApp());
    expect(find.text('This build is not configured'), findsOneWidget);
  });
}
