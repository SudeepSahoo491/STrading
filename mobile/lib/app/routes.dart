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

  // BUY sub-pages (screen spec §4.2, §4.3), inside the Buy tab's back stack.
  static const String listingSegment = 'listing/:listingId';
  static const String reviewsSegment = 'product/:productId/reviews';

  /// The product detail; [confirm] opens the Buy confirmation sheet once it loads.
  static String listing(String listingId, {bool confirm = false}) =>
      '$buy/listing/${Uri.encodeComponent(listingId)}${confirm ? '?confirm=1' : ''}';

  static String reviews(String productId) => '$buy/product/${Uri.encodeComponent(productId)}/reviews';

  // SELL sub-pages (screen spec §6). The wizard and the destination form are full-screen
  // flows above the shell; the lists and the listing detail stay in the Sell tab.
  static const String sellNew = '$sell/new';
  static const String sellListings = '$sell/listings';
  static const String sellProducts = '$sell/products';
  static const String sellDestinations = '$sell/destinations';
  static const String sellAddDestination = '$sell/destinations/new';

  static String sellListing(String listingId) => '$sellListings/${Uri.encodeComponent(listingId)}';

  /// Continue a product (draft, in moderation or approved) from My products.
  static String sellProduct(String productId) => '$sell/product/${Uri.encodeComponent(productId)}';

  /// The listing part of the wizard for an approved product (steps 8–11).
  static String sellCreateListing(String productId) => '${sellProduct(productId)}/list';

  static final List<RegExp> _featurePaths = [
    RegExp(r'^/buy/listing/[^/]+$'),
    RegExp(r'^/buy/product/[^/]+/reviews$'),
    RegExp(r'^/sell/(new|listings|products|destinations|destinations/new)$'),
    RegExp(r'^/sell/listings/[^/]+$'),
    RegExp(r'^/sell/product/[^/]+(/list)?$'),
  ];

  // Authentication (UI_SPEC §2; screen spec §1). The session state decides which of
  // these is shown; the user never navigates to them directly.
  static const String splash = '/splash';
  static const String signIn = '/sign-in';
  static const String terms = '/terms';
  static const String restricted = '/restricted';
  static const String sessionUnavailable = '/session-unavailable';
  static const String integrity = '/integrity';

  static const List<String> auth = [splash, signIn, terms, restricted, sessionUnavailable, integrity];

  /// A location the router serves; anything else falls back to Home.
  static bool isKnown(String path) =>
      tabs.contains(path) || path == messageBox || auth.contains(path) || _featurePaths.any((p) => p.hasMatch(path));
}
