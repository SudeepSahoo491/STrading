/// The routing foundation (go_router, D-090). Each tab keeps its own back stack
/// (StatefulShellRoute); the Message Box sits above the shell. Unknown locations
/// fall back to Home. Deep links are added with the deep-link phase (D-6, Q-065).
///
/// With a [RouteGuard] (the app always passes one), the session state decides the
/// location: splash while the stored session is checked, sign-in when signed out,
/// the terms gate and the account status interstitial after sign-in, and the tabs
/// only for a session the backend confirmed (see `authRedirect`).
library;

import 'package:flutter/widgets.dart';
import 'package:go_router/go_router.dart';

import '../features/auth/presentation/session_pages.dart';
import '../features/auth/presentation/sign_in_page.dart';
import '../features/buy/presentation/buy_page.dart';
import '../features/buy/presentation/product_detail_page.dart';
import '../features/buy/presentation/reviews_page.dart';
import '../features/home/presentation/home_page.dart';
import '../features/sell/presentation/add_destination_page.dart';
import '../features/sell/presentation/destinations_page.dart';
import '../features/sell/presentation/listing_wizard_page.dart';
import '../features/sell/presentation/my_listings_page.dart';
import '../features/sell/presentation/my_products_page.dart';
import '../features/sell/presentation/product_wizard_page.dart';
import '../features/sell/presentation/sell_hub_page.dart';
import 'placeholder_page.dart';
import 'routes.dart';
import 'shell.dart';

/// Decides redirects from the session state; [refresh] notifies when it changes.
abstract interface class RouteGuard {
  Listenable get refresh;

  String? redirect(String location);
}

GoRouter createRouter({String? initialLocation, RouteGuard? guard}) {
  // Full-screen flows (the listing wizard, the destination form) cover the shell.
  final root = GlobalKey<NavigatorState>(debugLabel: 'root');
  StatefulShellBranch branch(String path, Widget page, {List<RouteBase> routes = const []}) => StatefulShellBranch(
    routes: [
      GoRoute(
        path: path,
        pageBuilder: (context, state) => NoTransitionPage(child: page),
        routes: routes,
      ),
    ],
  );

  return GoRouter(
    navigatorKey: root,
    initialLocation: initialLocation ?? (guard == null ? Routes.home : Routes.splash),
    refreshListenable: guard?.refresh,
    redirect: (context, state) {
      final location = state.uri.path;
      final known = Routes.isKnown(location);
      if (guard != null) {
        final target = guard.redirect(known ? location : Routes.home);
        if (target != null && target != location) return target;
      }
      return known ? null : Routes.home;
    },
    routes: [
      StatefulShellRoute.indexedStack(
        builder: (context, state, navigationShell) => AppShell(navigationShell: navigationShell),
        branches: [
          branch(Routes.home, const HomePage()),
          branch(
            Routes.buy,
            const BuyPage(),
            routes: [
              GoRoute(
                path: Routes.listingSegment,
                builder: (context, state) => ProductDetailPage(
                  listingId: state.pathParameters['listingId']!,
                  openConfirmation: state.uri.queryParameters['confirm'] == '1',
                ),
              ),
              GoRoute(
                path: Routes.reviewsSegment,
                builder: (context, state) => ReviewsPage(productId: state.pathParameters['productId']!),
              ),
            ],
          ),
          branch(
            Routes.sell,
            const SellHubPage(),
            routes: [
              GoRoute(path: 'new', parentNavigatorKey: root, builder: (context, state) => const ProductWizardPage()),
              GoRoute(
                path: 'listings',
                builder: (context, state) => const MyListingsPage(),
                routes: [
                  GoRoute(
                    path: ':listingId',
                    builder: (context, state) => SellerListingPage(listingId: state.pathParameters['listingId']!),
                  ),
                ],
              ),
              GoRoute(path: 'products', builder: (context, state) => const MyProductsPage()),
              // Siblings, not children: each full-screen flow is pushed on its own.
              GoRoute(
                path: 'product/:productId',
                parentNavigatorKey: root,
                builder: (context, state) => ProductWizardPage(productId: state.pathParameters['productId']),
              ),
              GoRoute(
                path: 'product/:productId/list',
                parentNavigatorKey: root,
                builder: (context, state) => ListingWizardPage(productId: state.pathParameters['productId']!),
              ),
              GoRoute(path: 'destinations', builder: (context, state) => const DestinationsPage()),
              GoRoute(
                path: 'destinations/new',
                parentNavigatorKey: root,
                builder: (context, state) => const AddDestinationPage(),
              ),
            ],
          ),
          branch(Routes.team, const TabPlaceholderPage(title: 'Team')),
          branch(Routes.my, TabPlaceholderPage(title: 'My', content: guard == null ? null : const SignOutButton())),
        ],
      ),
      GoRoute(path: Routes.messageBox, builder: (context, state) => const MessageBoxPlaceholderPage()),
      GoRoute(path: Routes.splash, builder: (context, state) => const SplashPage()),
      GoRoute(path: Routes.signIn, builder: (context, state) => const SignInPage()),
      GoRoute(path: Routes.terms, builder: (context, state) => const TermsGatePage()),
      GoRoute(path: Routes.restricted, builder: (context, state) => const RestrictedAccountPage()),
      GoRoute(path: Routes.sessionUnavailable, builder: (context, state) => const SessionUnavailablePage()),
      GoRoute(path: Routes.integrity, builder: (context, state) => const IntegrityFailurePage()),
    ],
  );
}
