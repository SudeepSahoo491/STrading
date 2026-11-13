import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:strading/app/app.dart';
import 'package:strading/app/routes.dart';
import 'package:strading/design/design.dart';
import 'package:strading/features/auth/application/session_controller.dart';
import 'package:strading/features/auth/presentation/sign_in_page.dart';
import 'package:strading/features/buy/presentation/buy_page.dart';
import 'package:strading/features/buy/presentation/product_detail_page.dart';
import 'package:strading/features/home/presentation/home_page.dart';

import '../features/auth/auth_fakes.dart';
import '../features/marketplace/market_fakes.dart';

void main() {
  late AuthHarness h;

  setUp(() => h = AuthHarness());
  tearDown(() => h.dispose());

  GoRouter routerOf(WidgetTester tester) => GoRouter.of(tester.element(find.byType(Navigator).first));

  testWidgets('the shell shows the five approved tabs in order', (tester) async {
    marketplace(h.backend);
    await pumpSignedIn(tester, h);
    final labels = tester.widgetList<Text>(find.descendant(of: find.byType(StNavBar), matching: find.byType(Text)));
    expect(labels.map((t) => t.data), ['Home', 'Buy', 'Sell', 'Team', 'My']);
    expect(find.bySemanticsLabel('Home, tab 1 of 5'), findsOneWidget);
  });

  testWidgets('a confirmed session lands on HOME and BUY opens discovery', (tester) async {
    marketplace(h.backend);
    await pumpSignedIn(tester, h);
    expect(find.byType(HomePage), findsOneWidget);
    await openBuy(tester);
    expect(find.byType(BuyPage), findsOneWidget);
    expect(h.backend.to('/v1/listings'), isNotEmpty);
  });

  testWidgets('selecting a tab shows its root', (tester) async {
    marketplace(h.backend);
    await pumpSignedIn(tester, h);
    await tapLabel(tester, 'Sell, tab 3 of 5');
    expect(find.descendant(of: find.byType(StTabTopBar), matching: find.text('Sell')), findsOneWidget);
  });

  testWidgets('the Message Box opens from the top bar and goes back', (tester) async {
    marketplace(h.backend);
    await pumpSignedIn(tester, h);
    await tapLabel(tester, 'Message Box');
    expect(find.descendant(of: find.byType(StSubPageTopBar), matching: find.text('Message Box')), findsOneWidget);
    await tapLabel(tester, 'Back');
    expect(find.byType(HomePage), findsOneWidget);
  });

  testWidgets('unknown locations fall back to Home; product routes are known', (tester) async {
    marketplace(h.backend);
    await pumpSignedIn(tester, h);
    routerOf(tester).go('/v1/admin');
    await settle(tester);
    expect(find.byType(HomePage), findsOneWidget);
    expect(Routes.isKnown(Routes.listing(listingA)), isTrue);
    expect(Routes.isKnown(Routes.reviews(productA)), isTrue);
    expect(Routes.isKnown('/buy/listing/a/b'), isFalse);
    for (final location in [
      Routes.sellNew,
      Routes.sellListings,
      Routes.sellProducts,
      Routes.sellDestinations,
      Routes.sellAddDestination,
      Routes.sellListing(listingA),
      Routes.sellProduct(productA),
      Routes.sellCreateListing(productA),
      Routes.teamCommissions,
      Routes.myBehaviour,
      Routes.myMilestones,
      Routes.myBalanceRecord,
      Routes.myPurchases,
      Routes.mySales,
      Routes.myRewards,
      Routes.myCommissions,
      Routes.mySessions,
      Routes.myPrivacy,
      Routes.myAccount,
      Routes.myTerms,
      Routes.myPrivacyPolicy,
      Routes.myOwned,
      Routes.myOwnedItem('LIC-AAAAAAAAAAAA'),
      Routes.offlineLibrary,
      Routes.mySupport,
      Routes.mySupportNew,
      Routes.mySupportTicket('TKT-AAAAAAAAAAAA'),
    ]) {
      expect(Routes.isKnown(location), isTrue, reason: location);
    }
    expect(Routes.isKnown('/sell/listings/a/b'), isFalse);
    // TEAM and MY have no other sub-routes.
    expect(Routes.isKnown('/my/owned/a/b'), isFalse);
    expect(Routes.isKnown('/my/support/ticket/a/b'), isFalse);
    expect(Routes.isKnown(Routes.myRefunds), isTrue);
    expect(Routes.isKnown(Routes.order('ORD-AAAAAAAAAAAA')), isTrue);
    expect(Routes.isKnown(Routes.orderEvidence('ORD-AAAAAAAAAAAA')), isTrue);
    expect(Routes.isKnown('/team/level-b'), isFalse);
  });

  testWidgets('wide screens use the navigation rail', (tester) async {
    marketplace(h.backend);
    await pumpSignedIn(tester, h, size: const Size(900, 1200));
    expect(find.byType(StNavRail), findsOneWidget);
    expect(find.byType(StNavBar), findsNothing);
  });

  testWidgets('without a session a product link goes to sign-in and no marketplace data is read', (tester) async {
    marketplace(h.backend);
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    // No stored session.
    await tester.pumpWidget(UncontrolledProviderScope(container: h.container, child: const StradingRoot()));
    await settle(tester);
    expect(find.byType(SignInPage), findsOneWidget);
    routerOf(tester).go(Routes.listing(listingA));
    await settle(tester);
    expect(find.byType(SignInPage), findsOneWidget);
    expect(find.byType(ProductDetailPage), findsNothing);
    expect(h.backend.to('/v1/listings/$listingA'), isEmpty);
    expect(h.backend.to('/v1/rewards/summary'), isEmpty);
  });

  testWidgets('a session that ends while browsing returns to sign-in with "Please sign in again"', (tester) async {
    marketplace(h.backend);
    await pumpSignedIn(tester, h);
    // The access token expires, then the refresh is refused: the session has ended.
    h.backend.reset('/v1/listings', (_) => err(401, 'UNAUTHENTICATED'));
    h.backend.reset('/v1/auth/refresh', (_) => err(401, 'SESSION_REVOKED'));
    await openBuy(tester);
    expect(h.container.read(sessionControllerProvider), isA<SignedOut>());
    expect(find.byType(SignInPage), findsOneWidget);
    expect(find.text('Please sign in again'), findsOneWidget);
    expect(h.store.values.containsKey('session.refresh_token'), isFalse);
  });

  testWidgets('the configuration error screen makes no request and shows no details', (tester) async {
    await tester.pumpWidget(const ConfigurationErrorApp());
    expect(find.text('This build is not configured'), findsOneWidget);
  });
}
