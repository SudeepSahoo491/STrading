/// The routing foundation (go_router, D-090). Each tab keeps its own back stack
/// (StatefulShellRoute); the Message Box sits above the shell. Unknown locations
/// fall back to Home. Deep links are added with the deep-link phase (D-6, Q-065).
library;

import 'package:go_router/go_router.dart';

import 'placeholder_page.dart';
import 'routes.dart';
import 'shell.dart';

GoRouter createRouter({String initialLocation = Routes.home}) {
  StatefulShellBranch branch(String path, String title) => StatefulShellBranch(
    routes: [
      GoRoute(
        path: path,
        pageBuilder: (context, state) => NoTransitionPage(child: TabPlaceholderPage(title: title)),
      ),
    ],
  );

  return GoRouter(
    initialLocation: initialLocation,
    redirect: (context, state) {
      final location = state.uri.path;
      final known = Routes.tabs.contains(location) || location == Routes.messageBox;
      return known ? null : Routes.home;
    },
    routes: [
      StatefulShellRoute.indexedStack(
        builder: (context, state, navigationShell) => AppShell(navigationShell: navigationShell),
        branches: [
          branch(Routes.home, 'Home'),
          branch(Routes.buy, 'Buy'),
          branch(Routes.sell, 'Sell'),
          branch(Routes.team, 'Team'),
          branch(Routes.my, 'My'),
        ],
      ),
      GoRoute(path: Routes.messageBox, builder: (context, state) => const MessageBoxPlaceholderPage()),
    ],
  );
}
