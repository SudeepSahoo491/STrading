/// Where the session state sends the user (UI_SPEC §2 entry flow). The tabs are
/// reachable only for a session the backend confirmed; every other state has exactly
/// one screen.
library;

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../app/router.dart';
import '../../../app/routes.dart';
import 'session_controller.dart';

/// The redirect for [location] in [state], or null to stay.
String? authRedirect(SessionState state, String location) {
  String? only(String route) => location == route ? null : route;
  return switch (state) {
    SessionChecking() => only(Routes.splash),
    SignedOut() => only(Routes.signIn),
    SessionUnavailable() => only(Routes.sessionUnavailable),
    OfflineLibrarySession() => only(Routes.offlineLibrary),
    IntegrityBlocked() => only(Routes.integrity),
    SignedInSession(:final account, :final restrictionSeen) =>
      account.termsRequired.isNotEmpty
          ? (location.startsWith('${Routes.terms}/') ? null : only(Routes.terms))
          : account.isRestricted && !restrictionSeen
          ? only(Routes.restricted)
          : (Routes.auth.contains(location) ? Routes.home : null),
  };
}

/// Feeds the router from [sessionControllerProvider].
class SessionRouteGuard implements RouteGuard {
  SessionRouteGuard(this._ref) {
    _subscription = _ref.listenManual<SessionState>(sessionControllerProvider, (_, _) => _notifier.notify());
  }

  final WidgetRef _ref;
  final _RefreshNotifier _notifier = _RefreshNotifier();
  late final ProviderSubscription<SessionState> _subscription;

  @override
  Listenable get refresh => _notifier;

  @override
  String? redirect(String location) => authRedirect(_ref.read(sessionControllerProvider), location);

  void dispose() {
    _subscription.close();
    _notifier.dispose();
  }
}

class _RefreshNotifier extends ChangeNotifier {
  void notify() => notifyListeners();
}
