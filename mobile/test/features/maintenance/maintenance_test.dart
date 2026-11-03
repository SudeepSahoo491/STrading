import 'package:flutter_test/flutter_test.dart';
import 'package:strading/core/network/api_failure.dart';
import 'package:strading/features/maintenance/maintenance.dart';
import 'package:strading/features/shared/status_display.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';

Map<String, Object?> _config({required bool active, String? message}) => {
  'maintenance': {'active': active, 'message': message, 'since': active ? '2099-01-01T00:00:00Z' : null},
};

void main() {
  late AuthHarness h;

  setUp(() {
    h = AuthHarness();
    marketplace(h.backend);
  });

  tearDown(() => h.dispose());

  testWidgets('the server switched maintenance on: the notice shows its text', (tester) async {
    h.backend.on('/v1/config/public', (_) => ok(_config(active: true, message: 'Back at 3 am.')));
    await pumpSignedIn(tester, h);
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text(MaintenanceText.title), findsOneWidget);
    expect(find.text('Back at 3 am.'), findsOneWidget);
    expect(find.text(MaintenanceText.tryAgain), findsOneWidget);
  });

  testWidgets('a running order can still be finished from the notice', (tester) async {
    h.backend.on('/v1/config/public', (_) => ok(_config(active: true, message: 'Back at 3 am.')));
    await pumpSignedIn(tester, h);
    await tester.pump(const Duration(milliseconds: 300));
    await tapLabel(tester, MaintenanceText.openOrders);
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text(MaintenanceText.title), findsNothing);
    // Owner, D-121: the order pages are not a way into the rest of the app.
    await tapLabel(tester, 'Home, tab 1 of 5');
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text(MaintenanceText.title), findsOneWidget);
  });

  test('only the order pages and Customer Care stay open during maintenance', () {
    expect(openDuringMaintenance('/my/purchases'), isTrue);
    expect(openDuringMaintenance('/my/sales'), isTrue);
    expect(openDuringMaintenance('/my/support/ticket/TKT-1'), isTrue);
    for (final path in ['/home', '/buy', '/sell', '/team', '/my', '/my/purchasesx', '/sell/new']) {
      expect(openDuringMaintenance(path), isFalse, reason: path);
    }
  });

  testWidgets('no notice when maintenance is off or cannot be read', (tester) async {
    await pumpSignedIn(tester, h); // the fake answers 404: the app stays usable
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text(MaintenanceText.title), findsNothing);
  });

  test('a refused action shows the server maintenance text', () {
    const failure = ApiFailure(kind: ApiFailureKind.maintenance, message: 'Back at 3 am.');
    expect(FailureText.of(failure), 'Back at 3 am.');
    expect(FailureText.of(const ApiFailure(kind: ApiFailureKind.maintenance)), FailureText.maintenance);
  });
}
