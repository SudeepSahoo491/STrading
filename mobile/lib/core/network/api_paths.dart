/// Consumer API paths the app may call. Every entry must exist in the committed
/// contract `backend/openapi/api-v1.json` (checked by test/contract), and no admin
/// path may ever appear: the admin API is a separate service the consumer app never
/// reaches (PDF §61; D-013).
///
/// Paths are added by the feature phase that first uses them.
library;

abstract final class ApiPaths {
  static const String authStart = '/v1/auth/start';
  static const String authVerify = '/v1/auth/verify';
  static const String authRegister = '/v1/auth/register';
  static const String authRefresh = '/v1/auth/refresh';
  static const String authLogout = '/v1/auth/logout';
  static const String me = '/v1/me';

  static const List<String> all = [authStart, authVerify, authRegister, authRefresh, authLogout, me];

  /// True for a path the consumer client is allowed to call.
  static bool isConsumerPath(String path) =>
      path.startsWith('/v1/') && !path.startsWith('/v1/admin') && !path.contains('..');
}
