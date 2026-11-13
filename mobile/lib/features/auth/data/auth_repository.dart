/// The sign-in endpoints (API_CONTRACT `/v1/auth/*`, `/v1/me`; D-005, D-042, D-043).
///
/// `start`, `verify`, `register` and `refresh` are public and carry the integrity
/// token; `logout` and `me` use the session's access token. None of them takes an
/// `Idempotency-Key` (they move no money, entitlement or evidence). No request here
/// is retried automatically: a refresh rotates the token, so a blind retry could
/// present an already-rotated token and end the session (reuse detection).
library;

import '../../../core/network/api_client.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/network/api_paths.dart';
import '../../../core/network/idempotency.dart';
import '../../../core/network/json_fields.dart';
import '../../../core/security/secure_store.dart';
import '../../../core/security/token_store.dart';
import 'auth_models.dart';

/// `client` in verify and register: a random installation ID (not a device ID), the
/// platform and the app version.
class ClientInfo {
  const ClientInfo({required this.installationId, required this.appVersion});

  final String installationId;
  final String appVersion;

  Map<String, Object?> toJson() => {
    'installation_id': installationId,
    'platform': 'ANDROID',
    'app_version': appVersion,
  };
}

/// A random UUID kept in secure storage for the life of the installation. It is not
/// a secret and not tied to the hardware; session cleanup keeps it.
class InstallationId {
  InstallationId(this._store);

  static const String _key = 'device.installation_id';

  final SecureKeyValueStore _store;

  Future<String> read() async {
    final existing = await _store.read(_key);
    if (existing != null && isValidIdempotencyKey(existing)) return existing;
    final created = newIdempotencyKey();
    await _store.write(_key, created);
    return created;
  }
}

class AuthRepository {
  AuthRepository(this._api);

  final ApiClient _api;

  /// Returns the single-use login nonce (10 minutes, bound to the phone). The answer is
  /// identical for new and existing phones.
  Future<String> start(String phoneE164) async {
    final response = await _api.send(
      'POST',
      ApiPaths.authStart,
      body: {'phone': phoneE164},
      authenticated: false,
      integrity: true,
    );
    final nonce = response.object['nonce'];
    if (nonce is! String || nonce.isEmpty) throw _protocol();
    return nonce;
  }

  Future<VerifyOutcome> verify({
    required String firebaseIdToken,
    required String nonce,
    required ClientInfo client,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.authVerify,
      body: {'firebase_id_token': firebaseIdToken, 'nonce': nonce, 'client': client.toJson()},
      authenticated: false,
      integrity: true,
    );
    return VerifyOutcome.fromJson(response.data);
  }

  /// Creates the account (D-043). No referral confirmation is sent: the app has no
  /// referral context until App Links exist (D-6, Q-065).
  Future<SignedIn> register({
    required String signupTicket,
    required String username,
    required ClientInfo client,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.authRegister,
      body: {'signup_ticket': signupTicket, 'username': username, 'client': client.toJson()},
      authenticated: false,
      integrity: true,
    );
    return SignedIn.fromJson(response.data);
  }

  Future<SessionTokens> refresh(String refreshToken) async {
    final response = await _api.send(
      'POST',
      ApiPaths.authRefresh,
      body: {'refresh_token': refreshToken},
      authenticated: false,
      integrity: true,
    );
    return parseTokens(response.data);
  }

  Future<void> logout() => _api.send('POST', ApiPaths.authLogout);

  Future<Account> me() async => Account.fromJson((await _api.get(ApiPaths.me)).data);

  /// Records acceptance of the current version; the server answers the updated account.
  Future<Account> acceptDocument({required String documentType, required String version}) async {
    final response = await _api.send(
      'POST',
      ApiPaths.consents,
      body: {'document_type': documentType, 'version': version},
    );
    return Account.fromJson(response.data);
  }

  /// One legal text with its version (D-109).
  Future<LegalDocument> legalDocument(String documentType) async =>
      LegalDocument.fromJson((await _api.get(ApiPaths.legalDocument(documentType))).data);

  /// Step-up (PDF §48; state spec §2 STEP-UP REQUIRED): proves a fresh phone OTP on this
  /// session before a sensitive action (payment destinations, listings at ₹5,000 or
  /// more). Returns when the step-up stays valid; the action is then retried.
  Future<DateTime> stepUp(String firebaseIdToken) async {
    final response = await _api.send(
      'POST',
      ApiPaths.authStepUp,
      body: {'firebase_id_token': firebaseIdToken},
      integrity: true,
    );
    return response.object.time('step_up_valid_until');
  }

  ApiFailure _protocol() => const ApiFailure(kind: ApiFailureKind.protocol, message: 'Unexpected response.');
}
