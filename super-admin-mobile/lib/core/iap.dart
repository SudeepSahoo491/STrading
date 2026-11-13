/// The Google ID token that IAP requires in front of the admin API (D-127 item 4).
///
/// IAP admits a native app's request when it carries, in `Proxy-Authorization`, a Google ID token
/// issued for the web OAuth client that IAP uses (the token's audience) to one of the owner's
/// Google accounts. Android's Credential Manager issues it to the registered Android OAuth client
/// (package and signing certificate), so **no client secret exists in the app**.
///
/// The token is kept in memory only, renewed silently a few minutes before it expires, and the
/// account picker appears only when silent renewal is not possible. IAP is an extra layer: the
/// four D-082 factors, the device key and the 12-hour session are unchanged, and the backend binds
/// the session and the Google factor to the account IAP admitted.
library;

import 'dart:convert';

import 'package:google_sign_in/google_sign_in.dart';

class IapSignInRequired implements Exception {
  const IapSignInRequired();
}

/// Google account access, behind an interface so tests never need Google Play services.
abstract interface class GoogleAccounts {
  /// A fresh ID token without user interaction, or `null` if Google needs the user.
  Future<String?> silentIdToken();

  /// The account picker; always a fresh, interactive sign-in.
  Future<String> interactiveIdToken();
}

class CredentialManagerAccounts implements GoogleAccounts {
  CredentialManagerAccounts._();

  /// [webClientId] is the IAP audience; Android's registered OAuth client is matched by package
  /// and certificate automatically.
  static Future<CredentialManagerAccounts> start(String webClientId) async {
    await GoogleSignIn.instance.initialize(serverClientId: webClientId);
    return CredentialManagerAccounts._();
  }

  @override
  Future<String?> silentIdToken() async {
    try {
      final account = await GoogleSignIn.instance.attemptLightweightAuthentication();
      return account?.authentication.idToken;
    } on GoogleSignInException {
      return null;
    }
  }

  @override
  Future<String> interactiveIdToken() async {
    try {
      final token = (await GoogleSignIn.instance.authenticate()).authentication.idToken;
      if (token == null || token.isEmpty) throw const IapSignInRequired();
      return token;
    } on GoogleSignInException {
      throw const IapSignInRequired();
    }
  }
}

class IapTokens {
  IapTokens(this._accounts, {DateTime Function()? clock}) : _clock = clock ?? DateTime.now;

  /// Renew this long before the token expires, so a request never travels with a stale one.
  static const Duration renewBefore = Duration(minutes: 5);

  final GoogleAccounts _accounts;
  final DateTime Function() _clock;
  String? _token;
  DateTime? _expiresAt;

  /// The token for the next request: the cached one while it is valid, otherwise a renewed one.
  Future<String> current() async {
    final token = _token;
    final expiresAt = _expiresAt;
    if (token != null && expiresAt != null && _clock().add(renewBefore).isBefore(expiresAt)) {
      return token;
    }
    return refresh();
  }

  /// A new token: silently if Google allows it, otherwise through the account picker.
  Future<String> refresh() async {
    final silent = await _accounts.silentIdToken();
    return accept(silent ?? await _accounts.interactiveIdToken());
  }

  /// A fresh interactive sign-in (the D-082 Google factor); IAP then uses the same account.
  Future<String> interactive() async => accept(await _accounts.interactiveIdToken());

  /// Keeps [token] if it is a well-formed, unexpired JWT; otherwise sign-in is required.
  String accept(String token) {
    final expiresAt = expiryOf(token);
    if (expiresAt == null || !_clock().isBefore(expiresAt)) {
      forget();
      throw const IapSignInRequired();
    }
    _token = token;
    _expiresAt = expiresAt;
    return token;
  }

  void forget() {
    _token = null;
    _expiresAt = null;
  }

  /// The `exp` claim. Only for caching: IAP and the backend verify the signature, never the app.
  static DateTime? expiryOf(String token) {
    final parts = token.split('.');
    if (parts.length != 3) return null;
    try {
      final payload = jsonDecode(utf8.decode(base64Url.decode(base64Url.normalize(parts[1]))));
      final exp = payload is Map<String, dynamic> ? payload['exp'] : null;
      return exp is int ? DateTime.fromMillisecondsSinceEpoch(exp * 1000, isUtc: true) : null;
    } on FormatException {
      return null;
    }
  }
}
