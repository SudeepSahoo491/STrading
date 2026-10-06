/// Route locations (UI_SPEC §3; D-088). Five tab roots plus the Message Box, which
/// opens full screen from any tab. Feature routes are added by their phases.
library;

abstract final class Routes {
  static const String home = '/home';
  static const String buy = '/buy';
  static const String sell = '/sell';
  static const String team = '/team';
  static const String my = '/my';
  static const String messageBox = '/messages';

  static const List<String> tabs = [home, buy, sell, team, my];
}
