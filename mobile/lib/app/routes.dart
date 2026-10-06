/// Route locations (UI_SPEC §3; D-088). Five tab roots plus the Message Box, which
/// opens full screen from any tab, and the authentication screens. Feature routes are
/// added by their phases.
library;

abstract final class Routes {
  static const String home = '/home';
  static const String buy = '/buy';
  static const String sell = '/sell';
  static const String team = '/team';
  static const String my = '/my';
  static const String messageBox = '/messages';

  static const List<String> tabs = [home, buy, sell, team, my];

  // Authentication (UI_SPEC §2; screen spec §1). The session state decides which of
  // these is shown; the user never navigates to them directly.
  static const String splash = '/splash';
  static const String signIn = '/sign-in';
  static const String terms = '/terms';
  static const String restricted = '/restricted';
  static const String sessionUnavailable = '/session-unavailable';
  static const String integrity = '/integrity';

  static const List<String> auth = [splash, signIn, terms, restricted, sessionUnavailable, integrity];
}
