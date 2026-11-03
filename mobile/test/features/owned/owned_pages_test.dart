import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:pdfrx/pdfrx.dart';
import 'package:strading/app/routes.dart';
import 'package:strading/core/media/protected_store.dart';
import 'package:strading/core/providers.dart';
import 'package:strading/core/security/token_store.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/auth/application/session_controller.dart';
import 'package:strading/features/owned/presentation/owned_pages.dart';
import 'package:strading/features/owned/presentation/viewers.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';
import '../team_my/team_my_fakes.dart';
import 'owned_fakes.dart';

void main() {
  late AuthHarness h;
  late FakeProtectedStore store;
  late FakePlayerFactory players;

  setUp(() {
    store = FakeProtectedStore();
    players = FakePlayerFactory();
    h = AuthHarness(
      overrides: [
        protectedMediaStoreProvider.overrideWithValue(store),
        protectedPlayerFactoryProvider.overrideWithValue(players),
      ],
    );
  });
  tearDown(() => h.dispose());

  Future<void> go(WidgetTester tester, String location) async {
    GoRouter.of(tester.element(find.byType(StNavBar))).go(location);
    await settle(tester);
  }

  Future<void> deliverFromDetail(WidgetTester tester) async {
    await go(tester, Routes.myOwnedItem(licenceA));
    await tester.tap(find.text(OwnedText.getOnDevice));
    await settle(tester);
  }

  group('Library', () {
    testWidgets('lists only the server-backed items, with their licence and device state', (tester) async {
      teamMy(h.backend);
      owned(
        h.backend,
        items: [
          ownedItem(),
          ownedItem(licence: licenceB, title: 'Monsoon reel', type: 'VIDEO'),
        ],
      );
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myOwned);
      expect(find.byType(OwnedThingsPage), findsOneWidget);
      expect(find.text('Sunset over the ghats'), findsOneWidget);
      expect(find.text('Monsoon reel'), findsOneWidget);
      expect(find.text(OwnedText.notOnDevice), findsNWidgets(2));
      // The sealed offline record holds only what the server listed.
      final record = jsonDecode(store.libraries[account]!) as List<Object?>;
      expect(record, hasLength(2));
    });

    testWidgets('a copy the server no longer lists as active is removed from the device', (tester) async {
      teamMy(h.backend);
      owned(h.backend, items: [ownedItem(status: 'REVOKED', canOpen: false)]);
      store.items['$account|$licenceA'] = {1: Uint8List.fromList(pngBytes)};
      store.metas['$account|$licenceA'] = '{}';
      store.mimes['$account|$licenceA'] = {1: 'image/png'};
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myOwned);
      expect(store.items, isEmpty);
      expect(store.calls, contains('delete'));
      expect(find.text('Revoked'), findsOneWidget);
    });

    testWidgets('the MY entry stays visible offline', (tester) async {
      teamMy(h.backend);
      owned(h.backend);
      await pumpSignedIn(tester, h);
      h.backend.offline = true;
      await tapLabel(tester, 'My, tab 5 of 5');
      await tester.drag(find.byType(Scrollable).first, const Offset(0, 400));
      await settle(tester);
      expect(find.text('Owned Things'), findsOneWidget);
    });
  });

  group('Delivery', () {
    testWidgets('a verified delivery is stored encrypted, then confirmed with the server hashes', (tester) async {
      teamMy(h.backend);
      owned(h.backend);
      await pumpSignedIn(tester, h);
      await deliverFromDetail(tester);
      expect(store.items.keys, ['$account|$licenceA']);
      expect(store.items['$account|$licenceA']![1], pngBytes);
      final receipts = h.backend.to('/v1/owned-items/$licenceA/delivery-receipt');
      expect(receipts, hasLength(1));
      expect(jsonDecode(receipts.single.body), {
        'session_id': sessionA,
        'files': [
          {'index': 1, 'sha256': sha256Hex(pngBytes)},
        ],
      });
      // Bytes came in ranged reads through the app's own client (token attached).
      final reads = h.backend.to('/v1/content-sessions/$sessionA/files/1');
      expect(reads.first.headers['Range'], startsWith('bytes=0-'));
      expect(reads.first.headers['Authorization'], startsWith('Bearer '));
      expect(store.calls.indexOf('commit'), lessThan(store.calls.length));
      expect(find.text('Ready on this device'), findsOneWidget);
    });

    testWidgets('corrupt bytes are rejected: nothing is kept and nothing is confirmed', (tester) async {
      teamMy(h.backend);
      final corrupt = List<int>.of(pngBytes)..[10] ^= 0xff;
      owned(h.backend, servedBytes: corrupt);
      await pumpSignedIn(tester, h);
      await deliverFromDetail(tester);
      expect(store.items, isEmpty);
      expect(store.calls, contains('abort'));
      expect(h.backend.to('/v1/owned-items/$licenceA/delivery-receipt'), isEmpty);
      expect(find.text(OwnedText.mismatch), findsOneWidget);
      // Retryable: the button is still there.
      expect(find.text(OwnedText.getOnDevice), findsOneWidget);
    });

    testWidgets('an interrupted delivery keeps nothing and can be retried', (tester) async {
      teamMy(h.backend);
      owned(h.backend);
      h.backend.reset('/v1/content-sessions/$sessionA/files/1', (_) => err(503, 'SERVICE_UNAVAILABLE'));
      await pumpSignedIn(tester, h);
      await deliverFromDetail(tester);
      expect(store.items, isEmpty);
      expect(h.backend.to('/v1/owned-items/$licenceA/delivery-receipt'), isEmpty);
      expect(find.text(OwnedText.failed), findsOneWidget);
    });

    testWidgets('not enough storage is said plainly and nothing is downloaded', (tester) async {
      teamMy(h.backend);
      owned(h.backend);
      store.noSpace = true;
      await pumpSignedIn(tester, h);
      await deliverFromDetail(tester);
      expect(find.text(OwnedText.noSpace), findsOneWidget);
      expect(h.backend.to('/v1/content-sessions/$sessionA/files/1'), isEmpty);
    });

    testWidgets('an item already delivered elsewhere is not offered again', (tester) async {
      teamMy(h.backend);
      owned(h.backend, items: [ownedItem(delivery: 'DELIVERED')]);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myOwnedItem(licenceA));
      expect(find.text(OwnedText.getOnDevice), findsNothing);
      expect(find.text(OwnedText.deliveredElsewhere), findsOneWidget);
    });

    testWidgets('a revoked or suspended licence offers neither delivery nor opening', (tester) async {
      teamMy(h.backend);
      owned(h.backend, items: [ownedItem(access: 'SUSPENDED', canOpen: false)]);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myOwnedItem(licenceA));
      expect(find.text(OwnedText.getOnDevice), findsNothing);
      expect(find.text(OwnedText.open), findsNothing);
      expect(find.text(OwnedText.suspended), findsOneWidget);
    });
  });

  group('Opening and offline', () {
    testWidgets('a delivered photo opens from the device, also offline, under FLAG_SECURE', (tester) async {
      teamMy(h.backend);
      owned(h.backend);
      await pumpSignedIn(tester, h);
      await deliverFromDetail(tester);
      h.backend.offline = true;
      await tester.tap(find.text(OwnedText.open));
      await settle(tester);
      expect(find.byType(PhotoViewerPage), findsOneWidget);
      expect(find.byType(ViewerScaffold), findsOneWidget);
      expect(store.calls, contains('readAll'));
      expect(h.container.read(platformSecurityProvider).secureHolders, 1);
      await tester.tap(find.bySemanticsLabel('Close'));
      await settle(tester);
      expect(h.container.read(platformSecurityProvider).secureHolders, 0);
    });

    testWidgets('video plays from the protected store and pauses when the app is backgrounded', (tester) async {
      teamMy(h.backend);
      owned(h.backend, items: [ownedItem(type: 'VIDEO')]);
      h.backend.reset('/v1/owned-items/$licenceA/open-session', (_) => ok(contentSession(pngBytes, mime: 'video/mp4')));
      await pumpSignedIn(tester, h);
      await deliverFromDetail(tester);
      await tester.tap(find.text(OwnedText.open));
      await settle(tester);
      expect(find.byType(MediaPlayerPage), findsOneWidget);
      expect(players.created.single, '$account|$licenceA|1|true');
      await tester.tap(find.bySemanticsLabel('Play'));
      await tester.pump();
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      await tester.pump();
      expect(players.last!.calls, containsAllInOrder(['play', 'pause']));
      await tester.tap(find.bySemanticsLabel('Forward 10 seconds'));
      await tester.pump();
      expect(players.last!.calls.last, 'seek 10');
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    });

    testWidgets('the certificate opens online only and is never stored', (tester) async {
      teamMy(h.backend);
      owned(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myOwnedItem(licenceA));
      h.backend.offline = true;
      await tester.drag(find.byType(Scrollable).first, const Offset(0, 300));
      await settle(tester);
      // Let the refresh's read retries run out.
      await tester.pump(const Duration(seconds: 10));
      await settle(tester);
      final button = tester.widget<StButton>(find.widgetWithText(StButton, OwnedText.certificate));
      expect(button.onPressed, isNull);
      expect(find.text(OwnedText.certificateOffline), findsWidgets);
      expect(store.calls.where((c) => c == 'begin' || c == 'commit'), isEmpty);
    });

    testWidgets('Sell this item appears only when the server says the item can be resold', (tester) async {
      for (final resale in [false, true]) {
        final harness = AuthHarness(overrides: [protectedMediaStoreProvider.overrideWithValue(FakeProtectedStore())]);
        teamMy(harness.backend);
        owned(harness.backend, resale: resale);
        await pumpSignedIn(tester, harness);
        GoRouter.of(tester.element(find.byType(StNavBar))).go(Routes.myOwnedItem(licenceA));
        await settle(tester);
        expect(find.text(resale ? OwnedText.resaleAllowed : OwnedText.resaleNotAllowed), findsOneWidget);
        expect(
          find.descendant(of: find.byType(OwnedItemPage), matching: find.text(OwnedText.sellThisItem)),
          resale ? findsOneWidget : findsNothing,
        );
        await tester.pumpWidget(const SizedBox());
        harness.dispose();
      }
    });

    testWidgets('a licence the server closes, or one already listed, offers no Sell button', (tester) async {
      Future<void> open(Map<String, Object?> licence) async {
        final harness = AuthHarness(overrides: [protectedMediaStoreProvider.overrideWithValue(FakeProtectedStore())]);
        teamMy(harness.backend);
        owned(harness.backend, resale: true);
        harness.backend.reset('/v1/licenses/$licenceA', (_) => ok(licence));
        await pumpSignedIn(tester, harness);
        GoRouter.of(tester.element(find.byType(StNavBar))).go(Routes.myOwnedItem(licenceA));
        await settle(tester);
        expect(find.text(OwnedText.sellThisItem), findsNothing);
        await tester.pumpWidget(const SizedBox());
        harness.dispose();
      }

      await open(licenceDetail(resale: true, eligible: false));
      await open(licenceDetail(resale: true, listing: 'LST-AAAAAAAAAAAA'));
    });
  });

  group('Offline library at start (D-099)', () {
    testWidgets('no network at start opens the last account\'s device library, not sign-in', (tester) async {
      teamMy(h.backend);
      owned(h.backend);
      await pumpSignedIn(tester, h);
      await deliverFromDetail(tester);
      // Restart with the server unreachable: the stored session and the snapshot remain.
      h.backend.offline = true;
      await h.container.read(sessionControllerProvider.notifier).restore();
      await settle(tester);
      expect(find.byType(OfflineLibraryPage), findsOneWidget);
      expect(find.text('Sunset over the ghats'), findsOneWidget);
      expect(find.text(OwnedText.onDevice), findsOneWidget);
      expect(h.store.values['session.refresh_token'], isNotNull, reason: 'temporary loss never signs out');
      await tester.tap(find.text('Sunset over the ghats'));
      await settle(tester);
      expect(find.byType(PhotoViewerPage), findsOneWidget);
    });

    testWidgets('leaving and re-entering the offline library never updates state during a build', (tester) async {
      teamMy(h.backend);
      owned(h.backend);
      await pumpSignedIn(tester, h);
      await go(tester, Routes.myOwned);
      h.backend.offline = true;
      await h.container.read(sessionControllerProvider.notifier).restore();
      await settle(tester);
      expect(find.byType(OfflineLibraryPage), findsOneWidget);
      // Still unreachable: the session check runs again and returns to the offline library.
      await tester.tap(find.text('Try again'));
      await settle(tester);
      expect(find.byType(OfflineLibraryPage), findsOneWidget);
      // Reachable again: signed in, then Owned Things opens from the server.
      h.backend.offline = false;
      await tester.tap(find.text('Try again'));
      await settle(tester);
      await go(tester, Routes.myOwned);
      expect(find.byType(OwnedThingsPage), findsOneWidget);
      expect(find.text('Sunset over the ghats'), findsOneWidget);
    });

    testWidgets('Owned Things opens cleanly after the app started in the offline library', (tester) async {
      teamMy(h.backend);
      owned(h.backend);
      await pumpSignedIn(tester, h);
      // As at a start without the server: the library is first built on the offline page.
      h.backend.offline = true;
      await h.container.read(sessionControllerProvider.notifier).restore();
      await settle(tester);
      expect(find.byType(OfflineLibraryPage), findsOneWidget);
      h.backend.offline = false;
      await tester.tap(find.text('Try again'));
      await settle(tester);
      await go(tester, Routes.myOwned);
      expect(find.byType(OwnedThingsPage), findsOneWidget);
      // The server's list, not the device record of the offline library.
      expect(find.text('Sunset over the ghats'), findsOneWidget);
      expect(find.text(OwnedText.offlineBanner), findsNothing);
      expect(h.backend.to('/v1/owned-items'), hasLength(1));
    });

    testWidgets('with no snapshot, an unreachable server is still "session unavailable"', (tester) async {
      teamMy(h.backend);
      await h.storeSession();
      h.backend.offline = true;
      await pumpSignedIn(tester, h);
      expect(find.byType(OfflineLibraryPage), findsNothing);
      expect(find.text('Sunset over the ghats'), findsNothing);
    });
  });

  group('Session end', () {
    test('sign-out cleanup purges the protected store and the account snapshot', () async {
      final memory = MemoryStore();
      final fake = FakeProtectedStore()..items['$account|$licenceA'] = {1: Uint8List(1)};
      final container = ProviderContainer(
        overrides: [secureStoreProvider.overrideWithValue(memory), protectedMediaStoreProvider.overrideWithValue(fake)],
      );
      addTearDown(container.dispose);
      memory.values
        ..['session.access_token'] = 'a'
        ..['session.refresh_token'] = 'r'
        ..['session.account'] = '{}';
      await container.read(sessionCleanupProvider).run();
      expect(fake.purges, 1);
      expect(fake.items, isEmpty);
      expect(memory.values, isEmpty);
      expect(container.read(tokenStoreProvider), isA<TokenStore>());
    });
  });

  group('PDF links', () {
    test('a web link in a document never leaves the app', () async {
      final controller = PdfViewerController();
      // An unattached controller would throw if anything tried to navigate.
      await PdfViewerPage.handleLink(controller, PdfLink(const [], url: Uri.parse('https://example.test')));
    });

    test('viewer kinds come from the server-recorded type', () {
      expect(viewerKindOf('image/png'), ViewerKind.photo);
      expect(viewerKindOf('image/svg+xml'), ViewerKind.svg);
      expect(viewerKindOf('application/pdf'), ViewerKind.pdf);
      expect(viewerKindOf('video/x-matroska'), ViewerKind.video);
      expect(viewerKindOf('audio/mpeg'), ViewerKind.audio);
      expect(viewerKindOf('application/zip'), ViewerKind.unsupported);
    });
  });

  test('a protected store failure carries a fixed kind only', () {
    expect(
      const ProtectedStoreFailure(ProtectedStoreFailureKind.tampered).toString(),
      'ProtectedStoreFailure(tampered)',
    );
  });
}
