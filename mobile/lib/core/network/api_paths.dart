/// Consumer API paths the app may call. Every entry must exist in the committed
/// contract `backend/openapi/api-v1.json` (checked by test/contract), and no admin
/// path may ever appear: the admin API is a separate service the consumer app never
/// reaches (PDF §61; D-013).
///
/// Paths are added by the feature phase that first uses them. Templated paths keep the
/// contract's `{name}` form; the builders below fill them only with a well-formed
/// public ID, so no other text can reach the path.
library;

abstract final class ApiPaths {
  static const String authStart = '/v1/auth/start';
  static const String authVerify = '/v1/auth/verify';
  static const String authRegister = '/v1/auth/register';
  static const String authRefresh = '/v1/auth/refresh';
  static const String authLogout = '/v1/auth/logout';
  static const String me = '/v1/me';

  // HOME (UI_SPEC §4; screen spec §3).
  static const String rewardsSummary = '/v1/rewards/summary';
  static const String orders = '/v1/orders';
  static const String myListings = '/v1/listings/my';

  // BUY (UI_SPEC §5; screen spec §4).
  static const String listings = '/v1/listings';
  static const String listingDetail = '/v1/listings/{listing_id}';
  static const String productReviews = '/v1/products/{product_id}/reviews';
  static const String productReport = '/v1/products/{product_id}/report';

  static const List<String> all = [
    authStart,
    authVerify,
    authRegister,
    authRefresh,
    authLogout,
    me,
    rewardsSummary,
    orders,
    myListings,
    listings,
    listingDetail,
    productReviews,
    productReport,
  ];

  /// The backend's public ID format (`LST-…`, `PRD-…`), as in `OrderCreateIn`.
  static final RegExp publicId = RegExp(r'^[A-Za-z]{3,4}-[0-9A-Za-z]{12}$');

  static String listing(String listingId) => _fill(listingDetail, 'listing_id', listingId);

  static String reviews(String productId) => _fill(productReviews, 'product_id', productId);

  static String report(String productId) => _fill(productReport, 'product_id', productId);

  static String _fill(String template, String name, String id) {
    if (!publicId.hasMatch(id)) throw ArgumentError.value(id, name, 'is not a public ID');
    return template.replaceFirst('{$name}', id);
  }

  /// True for a path the consumer client is allowed to call.
  static bool isConsumerPath(String path) =>
      path.startsWith('/v1/') && !path.startsWith('/v1/admin') && !path.contains('..');
}
