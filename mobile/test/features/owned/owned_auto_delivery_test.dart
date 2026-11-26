// Owner D-156 (change request #29): purchased items come onto the phone by themselves, and the
// buyer can delete an item's copy from the phone (it is never fetched again).
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:strading/app/routes.dart';
import 'package:strading/core/providers.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/owned/presentation/owned_pages.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';
import '../team_my/team_my_fakes.dart';
import 'owned_fakes.dart';

void main() {
  late AuthHarness h;
  late FakeProtectedStore store;

  setUp(() {
    store = FakeProtectedStore();
    h = AuthHarness(
      autoDelivery: true,
      overrides: [
        protectedMediaStoreProvider.overrideWithValue(store),
        protectedPlayerFactoryProvider.overrideWithValue(FakePlayerFactory()),
      ],
    );
  });
  tearDown(() => h.dispose());

  Future<void> go(WidgetTester tester, String location) async {
    GoRouter.of(tester.element(find.byType(StNavBar))).go(location);
    await settle(tester);
  }

  void onDevice() {
    store.items['$account|$licenceA'] = {1: Uint8List.fromList(pngBytes)};
    store.metas['$account|$licenceA'] = '{}';
    store.mimes['$account|$licenceA'] = {1: 'image/png'};
  }

  testWidgets('a completed purchase comes onto the phone by itself, verified and confirmed', (tester) async {
    teamMy(h.backend);
    owned(h.backend);
    await pumpSignedIn(tester, h);
    await settle(tester);
    // Nobody tapped "Get on your phone".
    expect(store.items.keys, ['$account|$licenceA']);
    expect(h.backend.to('/v1/owned-items/$licenceA/delivery-receipt'), hasLength(1));
    await go(tester, Routes.myOwned);
    expect(find.text(OwnedText.onDevice), findsOneWidget);
  });

  testWidgets('nothing is fetched for an item that may not be opened or was already delivered', (tester) async {
    teamMy(h.backend);
    owned(
      h.backend,
      items: [
        ownedItem(canOpen: false),
        ownedItem(licence: licenceB, title: 'Monsoon reel', type: 'VIDEO', delivery: 'DELIVERED'),
      ],
    );
    await pumpSignedIn(tester, h);
    await settle(tester);
    expect(store.items, isEmpty);
    expect(h.backend.to('/v1/owned-items/$licenceA/open-session'), isEmpty);
  });

  testWidgets('Delete from this phone asks first, removes only the copy and never fetches it again', (tester) async {
    teamMy(h.backend);
    owned(h.backend, items: [ownedItem(delivery: 'DELIVERED')]);
    onDevice();
    await pumpSignedIn(tester, h);
    await go(tester, Routes.myOwnedItem(licenceA));
    await tester.tap(find.text(OwnedText.deleteFromPhone));
    await settle(tester);
    expect(find.text(OwnedText.deleteQuestion), findsOneWidget);
    // "Keep" changes nothing.
    await tester.tap(find.text('Keep'));
    await settle(tester);
    expect(store.items, isNotEmpty);

    await tester.tap(find.text(OwnedText.deleteFromPhone));
    await settle(tester);
    await tester.tap(find.text('Delete').last);
    await settle(tester);
    expect(store.items, isEmpty);
    expect(find.text(OwnedText.removedNote), findsOneWidget);
    // The certificate (the licence) stays available.
    expect(find.text(OwnedText.certificate), findsOneWidget);
    expect(jsonDecode(h.store.values['owned.removed.$account']!), [licenceA]);
    // Nothing was sent to the server, and nothing is fetched again.
    expect(h.backend.to('/v1/owned-items/$licenceA/open-session'), isEmpty);
    await go(tester, Routes.myOwned);
    expect(find.text(OwnedText.removedFromPhone), findsOneWidget);
  });

  testWidgets('an item the buyer deleted is not fetched again, even while still owed', (tester) async {
    teamMy(h.backend);
    owned(h.backend);
    h.store.values['owned.removed.$account'] = jsonEncode([licenceA]);
    await pumpSignedIn(tester, h);
    await settle(tester);
    expect(store.items, isEmpty);
    expect(h.backend.to('/v1/owned-items/$licenceA/open-session'), isEmpty);
  });
}
