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

  /// The listing part of the wizard for an owned item the licence lets the holder resell.
  static String sellResale(String licenceId) => '$sell/resale/${Uri.encodeComponent(licenceId)}';

  // TEAM sub-pages (screen spec §7).
  static const String teamCommissions = '$team/commissions';

  // MY sub-pages (screen spec §8), inside the My tab's back stack.
  static const String myBehaviour = '$my/behaviour';
  static const String myMilestones = '$my/milestones';
  static const String myBalanceRecord = '$my/balance-record';
  static const String myPurchases = '$my/purchases';
  static const String myRefunds = '$my/refunds';

  static String myRefund(String refundId) => '$myRefunds/${Uri.encodeComponent(refundId)}';

  // One order, from any tab: full-screen flows above the shell (screen spec §5, §6.6).
  static const String orders = '/orders';

  static String order(String orderId) => '$orders/${Uri.encodeComponent(orderId)}';

  static String orderEvidence(String orderId) => '${order(orderId)}/evidence';

  static String orderAdditionalEvidence(String orderId, String caseId) =>
      '${order(orderId)}/additional/${Uri.encodeComponent(caseId)}';

  /// The text of one document from the terms gate (screen spec §1.7, D-109).
  static String termsReader(String documentType) => '/terms/${Uri.encodeComponent(documentType)}';
  static const String mySales = '$my/sales';
  static const String myRewards = '$my/rewards';
  static const String myCommissions = '$my/commissions';
  static const String mySessions = '$my/sessions';
  static const String myPrivacy = '$my/privacy';
  static const String myAccount = '$my/account';
  static const String myTerms = '$my/terms';
  static const String myPrivacyPolicy = '$my/privacy-policy';
  static const String myOwned = '$my/owned';

  static String myOwnedItem(String licenceId) => '$myOwned/${Uri.encodeComponent(licenceId)}';

  // Customer Care (screen spec §8.14; C-9). The ticket list stays in the My tab; the new
  // ticket form and the thread are full-screen flows with their own composer.
  static const String mySupport = '$my/support';
  static const String mySupportNew = '$mySupport/new';

  /// A new ticket about one order; the server records the link.
  static String mySupportNewFor(String orderId) => '$mySupportNew?order=${Uri.encodeComponent(orderId)}';

  static String mySupportTicket(String ticketId) => '$mySupport/ticket/${Uri.encodeComponent(ticketId)}';

  static final List<RegExp> _featurePaths = [
    RegExp(r'^/buy/listing/[^/]+$'),
    RegExp(r'^/buy/product/[^/]+/reviews$'),
    RegExp(r'^/sell/(new|listings|products|destinations|destinations/new)$'),
    RegExp(r'^/sell/listings/[^/]+$'),
    RegExp(r'^/sell/product/[^/]+(/list)?$'),
    RegExp(r'^/sell/resale/[^/]+$'),
    RegExp(r'^/team/commissions$'),
    RegExp(
      r'^/my/(behaviour|milestones|balance-record|purchases|sales|rewards|commissions|sessions|privacy|account|terms|'
      r'privacy-policy|owned|support|support/new)$',
    ),
    RegExp(r'^/my/owned/[^/]+$'),
    RegExp(r'^/my/refunds(/[^/]+)?$'),
    RegExp(r'^/orders/[^/]+(/evidence|/additional/[^/]+)?$'),
    RegExp(r'^/terms/[^/]+$'),
    RegExp(r'^/my/support/ticket/[^/]+$'),
  ];

  // Authentication (UI_SPEC §2; screen spec §1). The session state decides which of
  // these is shown; the user never navigates to them directly.
  static const String splash = '/splash';
  static const String signIn = '/sign-in';
  static const String terms = '/terms';
  static const String restricted = '/restricted';
  static const String sessionUnavailable = '/session-unavailable';
  static const String integrity = '/integrity';

  /// D-099: the restricted offline library when the server cannot be reached at start.
  static const String offlineLibrary = '/offline-library';

  static const List<String> auth = [splash, signIn, terms, restricted, sessionUnavailable, integrity, offlineLibrary];

  /// A location the router serves; anything else falls back to Home.
  static bool isKnown(String path) =>
      tabs.contains(path) || path == messageBox || auth.contains(path) || _featurePaths.any((p) => p.hasMatch(path));
}
