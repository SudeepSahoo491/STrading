import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/design/design.dart';

import '../helpers.dart';

Widget _box(ClayLevel level, {Widget? child, bool selectedControl = false}) => ClaySurface(
  level: level,
  selectedControl: selectedControl,
  child: SizedBox(width: 40, height: 40, child: child),
);

void main() {
  testWidgets('a subtle card may hold flat content and inset wells', (tester) async {
    await tester.pumpWidget(themed(_box(ClayLevel.subtle, child: _box(ClayLevel.inset))));
    expect(tester.takeException(), isNull);
  });

  testWidgets('no clay inside clay', (tester) async {
    await tester.pumpWidget(themed(_box(ClayLevel.subtle, child: _box(ClayLevel.subtle))));
    final error = tester.takeException();
    expect(error, isA<FlutterError>());
    expect(error.toString(), contains('No clay inside clay'));
  });

  testWidgets('a selected control may rise inside a subtle card', (tester) async {
    await tester.pumpWidget(themed(_box(ClayLevel.subtle, child: _box(ClayLevel.elevated, selectedControl: true))));
    expect(tester.takeException(), isNull);
  });

  testWidgets('no inset well inside an inset well', (tester) async {
    await tester.pumpWidget(themed(_box(ClayLevel.inset, child: _box(ClayLevel.inset))));
    expect(tester.takeException(), isA<FlutterError>());
  });

  testWidgets('three elevated surfaces per screen are allowed', (tester) async {
    await tester.pumpWidget(themed(Column(children: [for (var i = 0; i < 3; i++) _box(ClayLevel.elevated)])));
    expect(tester.takeException(), isNull);
    final scope = tester.state<ClayScopeState>(find.byType(ClayScope));
    expect(scope.elevatedCount, 3);
  });

  testWidgets('a fourth elevated surface breaks the budget', (tester) async {
    await tester.pumpWidget(themed(Column(children: [for (var i = 0; i < 4; i++) _box(ClayLevel.elevated)])));
    final error = tester.takeException();
    expect(error, isA<FlutterError>());
    expect(error.toString(), contains('at most 3 elevated'));
  });

  testWidgets('removing an elevated surface frees its budget', (tester) async {
    await tester.pumpWidget(themed(Column(children: [for (var i = 0; i < 3; i++) _box(ClayLevel.elevated)])));
    await tester.pumpWidget(themed(Column(children: [_box(ClayLevel.elevated)])));
    expect(tester.state<ClayScopeState>(find.byType(ClayScope)).elevatedCount, 1);
  });
}
