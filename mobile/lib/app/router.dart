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

import '../features/auth/presentation/legal_pages.dart';
import '../features/auth/presentation/session_pages.dart';
import '../features/auth/presentation/sign_in_page.dart';
import '../features/buy/presentation/buy_page.dart';
import '../features/buy/presentation/product_detail_page.dart';
import '../features/buy/presentation/reviews_page.dart';
import '../features/home/data/home_models.dart';
import '../features/home/presentation/home_page.dart';
import '../features/maintenance/maintenance.dart';
import '../features/messages/presentation/message_box_page.dart';
import '../features/my/presentation/account_pages.dart';
import '../features/my/presentation/balance_record_page.dart';
import '../features/my/presentation/behaviour_page.dart';
import '../features/my/presentation/history_pages.dart';
import '../features/my/presentation/milestones.dart';
import '../features/my/presentation/my_page.dart';
import '../features/orders/presentation/evidence_pages.dart';
import '../features/orders/presentation/order_page.dart';
import '../features/orders/presentation/refund_pages.dart';
import '../features/owned/presentation/owned_pages.dart';
import '../features/sell/presentation/add_destination_page.dart';
import '../features/sell/presentation/destinations_page.dart';
import '../features/sell/presentation/listing_wizard_page.dart';
import '../features/sell/presentation/my_listings_page.dart';
import '../features/sell/presentation/my_products_page.dart';
import '../features/sell/presentation/product_wizard_page.dart';
import '../features/sell/presentation/sell_hub_page.dart';
import '../features/support/presentation/customer_care_pages.dart';
import '../features/team/presentation/commission_history_page.dart';
import '../features/team/presentation/team_page.dart';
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
        builder: (context, state, navigationShell) => MaintenanceGate(
          location: state.uri.path,
          child: AppShell(navigationShell: navigationShell),
        ),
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
              GoRoute(
                path: 'resale/:licenceId',
                parentNavigatorKey: root,
                builder: (context, state) => ListingWizardPage.resale(licenceId: state.pathParameters['licenceId']!),
              ),
              GoRoute(path: 'destinations', builder: (context, state) => const DestinationsPage()),
              GoRoute(
                path: 'destinations/new',
                parentNavigatorKey: root,
                builder: (context, state) => const AddDestinationPage(),
              ),
            ],
          ),
          branch(
            Routes.team,
            const TeamPage(),
            routes: [
              GoRoute(
                path: 'commissions',
                builder: (context, state) => const CommissionHistoryPage(fallback: Routes.team),
              ),
            ],
          ),
          branch(
            Routes.my,
            const MyPage(),
            routes: [
              GoRoute(
                path: 'owned',
                builder: (context, state) => const OwnedThingsPage(),
                routes: [
                  GoRoute(
                    path: ':licenceId',
                    builder: (context, state) => OwnedItemPage(licenceId: state.pathParameters['licenceId']!),
                  ),
                ],
              ),
              GoRoute(path: 'support', builder: (context, state) => const CustomerCarePage()),
              // Siblings, not children: each full-screen flow is pushed on its own.
              GoRoute(
                path: 'support/new',
                parentNavigatorKey: root,
                builder: (context, state) => NewTicketPage(relatedOrderId: state.uri.queryParameters['order']),
              ),
              GoRoute(
                path: 'support/ticket/:ticketId',
                parentNavigatorKey: root,
                builder: (context, state) => TicketThreadPage(ticketId: state.pathParameters['ticketId']!),
              ),
              GoRoute(path: 'behaviour', builder: (context, state) => const BehaviourPage()),
              GoRoute(path: 'milestones', builder: (context, state) => const MilestonesPage()),
              GoRoute(path: 'balance-record', builder: (context, state) => const BalanceRecordPage()),
              GoRoute(
                path: 'purchases',
                builder: (context, state) => const OrderHistoryPage(role: OrderRole.buyer),
              ),
              GoRoute(
                path: 'sales',
                builder: (context, state) => const OrderHistoryPage(role: OrderRole.seller),
              ),
              GoRoute(
                path: 'refunds',
                builder: (context, state) => const RefundsPage(),
                routes: [
                  GoRoute(
                    path: ':refundId',
                    builder: (context, state) => RefundPage(refundId: state.pathParameters['refundId']!),
                  ),
                ],
              ),
              GoRoute(path: 'rewards', builder: (context, state) => const RewardHistoryPage()),
              GoRoute(
                path: 'commissions',
                builder: (context, state) => const CommissionHistoryPage(fallback: Routes.my),
              ),
              GoRoute(path: 'sessions', builder: (context, state) => const SessionsPage()),
              GoRoute(path: 'privacy', builder: (context, state) => const PrivacyPage()),
              GoRoute(path: 'account', builder: (context, state) => const AccountSettingsPage()),
              GoRoute(
                path: 'terms',
                builder: (context, state) => const LegalDocumentPage(documentType: 'TERMS', title: 'Terms'),
              ),
              GoRoute(
                path: 'privacy-policy',
                builder: (context, state) => const LegalDocumentPage(documentType: 'PRIVACY', title: 'Privacy Policy'),
              ),
            ],
          ),
        ],
      ),
      GoRoute(path: Routes.messageBox, builder: (context, state) => const MessageBoxPage()),
      GoRoute(
        path: '${Routes.orders}/:orderId',
        builder: (context, state) => OrderPage(orderId: state.pathParameters['orderId']!),
        routes: [
          GoRoute(
            path: 'evidence',
            builder: (context, state) => OrderEvidencePage(orderId: state.pathParameters['orderId']!),
          ),
          GoRoute(
            path: 'additional/:caseId',
            builder: (context, state) => AdditionalEvidencePage(
              orderId: state.pathParameters['orderId']!,
              caseId: state.pathParameters['caseId']!,
            ),
          ),
        ],
      ),
      GoRoute(
        path: '${Routes.terms}/:documentType',
        builder: (context, state) => TermsReaderPage(documentType: state.pathParameters['documentType']!),
      ),
      GoRoute(path: Routes.splash, builder: (context, state) => const SplashPage()),
      GoRoute(path: Routes.signIn, builder: (context, state) => const SignInPage()),
      GoRoute(path: Routes.terms, builder: (context, state) => const TermsGatePage()),
      GoRoute(path: Routes.restricted, builder: (context, state) => const RestrictedAccountPage()),
      GoRoute(path: Routes.sessionUnavailable, builder: (context, state) => const SessionUnavailablePage()),
      GoRoute(path: Routes.integrity, builder: (context, state) => const IntegrityFailurePage()),
      GoRoute(path: Routes.offlineLibrary, builder: (context, state) => const OfflineLibraryPage()),
    ],
  );
}
