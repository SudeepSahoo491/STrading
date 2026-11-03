/// Response shapes of the sign-in endpoints (API_CONTRACT `/v1/auth/*`, `/v1/me`).
/// Every value is the server's; the app never derives a status, capability or
/// requirement on its own. A malformed body is a protocol failure.
library;

import '../../../core/network/api_failure.dart';
import '../../../core/security/token_store.dart';

Never _malformed() => throw const ApiFailure(kind: ApiFailureKind.protocol, message: 'Unexpected response.');

String _string(Map<String, Object?> json, String key) {
  final value = json[key];
  return value is String && value.isNotEmpty ? value : _malformed();
}

Map<String, Object?> _object(Object? value) => value is Map<String, Object?> ? value : _malformed();

/// One document the account still has to accept (`terms_required[]`).
class RequiredDocument {
  const RequiredDocument({required this.documentType, required this.version});

  factory RequiredDocument.fromJson(Object? value) {
    final json = _object(value);
    return RequiredDocument(documentType: _string(json, 'document_type'), version: _string(json, 'version'));
  }

  /// `TERMS`, `PRIVACY`, `BEHAVIOUR_RULES`, `SELLER_TERMS` or `LICENCE_TERMS`.
  final String documentType;
  final String version;

  /// A display name for the document code.
  String get displayName => switch (documentType) {
    'TERMS' => 'Terms & Conditions',
    'PRIVACY' => 'Privacy Policy',
    'BEHAVIOUR_RULES' => 'Behaviour rules',
    'SELLER_TERMS' => 'Seller terms',
    'LICENCE_TERMS' => 'Licence terms',
    _ => 'Document',
  };
}

/// One legal text (`GET /v1/legal-documents/{type}`, D-109).
class LegalDocument {
  const LegalDocument({required this.documentType, required this.version, required this.title, required this.body});

  factory LegalDocument.fromJson(Object? value) {
    final json = _object(value);
    return LegalDocument(
      documentType: _string(json, 'document_type'),
      version: _string(json, 'version'),
      title: _string(json, 'title'),
      body: _string(json, 'body'),
    );
  }

  final String documentType;
  final String version;
  final String title;
  final String body;
}

/// The signed-in account (`user` in a sign-in answer, or `GET /v1/me`).
class Account {
  const Account({
    required this.publicId,
    required this.username,
    required this.phoneLast4,
    required this.status,
    required this.canBuy,
    required this.canSell,
    required this.canCreate,
    required this.termsRequired,
  });

  factory Account.fromJson(Object? value) {
    final json = _object(value);
    final capabilities = _object(json['capabilities']);
    final terms = json['terms_required'];
    if (terms is! List<Object?>) _malformed();
    bool flag(String key) => capabilities[key] == true;
    return Account(
      publicId: _string(json, 'public_id'),
      username: _string(json, 'username'),
      phoneLast4: _string(json, 'phone_last4'),
      status: _string(json, 'status'),
      canBuy: flag('can_buy'),
      canSell: flag('can_sell'),
      canCreate: flag('can_create'),
      termsRequired: [for (final item in terms) RequiredDocument.fromJson(item)],
    );
  }

  final String publicId;
  final String username;
  final String phoneLast4;

  /// ACTIVE, FROZEN, BLOCKED, SUSPENDED, DELETION_PENDING or DELETED.
  final String status;
  final bool canBuy;
  final bool canSell;
  final bool canCreate;
  final List<RequiredDocument> termsRequired;

  bool get isActive => status == 'ACTIVE';

  /// The server's shape, for the last-confirmed-account snapshot (D-099 offline library).
  Map<String, Object?> toJson() => {
    'public_id': publicId,
    'username': username,
    'phone_last4': phoneLast4,
    'status': status,
    'capabilities': {'can_buy': canBuy, 'can_sell': canSell, 'can_create': canCreate},
    'terms_required': [
      for (final d in termsRequired) {'document_type': d.documentType, 'version': d.version},
    ],
  };

  /// Statuses with the account status interstitial (state spec §3).
  bool get isRestricted => status == 'FROZEN' || status == 'BLOCKED' || status == 'SUSPENDED';
}

SessionTokens parseTokens(Object? value) {
  final json = _object(value);
  return SessionTokens(accessToken: _string(json, 'access_token'), refreshToken: _string(json, 'refresh_token'));
}

/// The answer of `POST /v1/auth/verify`.
sealed class VerifyOutcome {
  const VerifyOutcome();

  factory VerifyOutcome.fromJson(Object? value) {
    final json = _object(value);
    return switch (json['outcome']) {
      'SIGNED_IN' => SignedIn.fromJson(json),
      'REGISTRATION_REQUIRED' => RegistrationRequired(signupTicket: _string(json, 'signup_ticket')),
      _ => _malformed(),
    };
  }
}

/// An existing account signed in (also the answer of `POST /v1/auth/register`).
class SignedIn extends VerifyOutcome {
  const SignedIn({required this.tokens, required this.account});

  factory SignedIn.fromJson(Object? value) {
    final json = _object(value);
    return SignedIn(tokens: parseTokens(json['tokens']), account: Account.fromJson(json['user']));
  }

  final SessionTokens tokens;
  final Account account;
}

/// A new phone: no account exists yet; the single-use ticket continues to the
/// username step (D-043).
class RegistrationRequired extends VerifyOutcome {
  const RegistrationRequired({required this.signupTicket});

  final String signupTicket;

  @override
  String toString() => 'RegistrationRequired([redacted])';
}
