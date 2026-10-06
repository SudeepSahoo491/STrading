/// Phone verification (D-005: Firebase proves the phone; the backend owns the session).
///
/// The app asks a [PhoneVerifier] to send a code, then exchanges the code for a
/// short-lived Firebase ID token that `POST /v1/auth/verify` checks. The Firebase
/// session itself is never kept. Local, test and dev use the Firebase Auth emulator
/// (owner, D-092); staging and production have no provider until the real Firebase
/// project exists (P12), so sign-in there fails closed.
library;

/// Why a verification step failed, mapped to a calm message by the screen.
enum PhoneVerificationFailureKind {
  invalidPhone,
  invalidCode,
  codeExpired,
  tooManyRequests,
  network,

  /// No provider in this build (staging/production before P12).
  unavailable,
  failed,
}

class PhoneVerificationFailure implements Exception {
  const PhoneVerificationFailure(this.kind);

  final PhoneVerificationFailureKind kind;

  @override
  String toString() => 'PhoneVerificationFailure(${kind.name})';
}

/// One code sent to one phone.
abstract interface class PhoneVerification {
  /// Exchanges the code for a Firebase ID token.
  Future<String> confirm(String code);
}

abstract interface class PhoneVerifier {
  /// Sends a code to [phoneE164]. Pass the previous verification to resend.
  Future<PhoneVerification> sendCode(String phoneE164, {PhoneVerification? resendOf});
}

/// Staging and production until the Firebase project exists (P12): nothing is sent.
class UnavailablePhoneVerifier implements PhoneVerifier {
  const UnavailablePhoneVerifier();

  @override
  Future<PhoneVerification> sendCode(String phoneE164, {PhoneVerification? resendOf}) async =>
      throw const PhoneVerificationFailure(PhoneVerificationFailureKind.unavailable);
}
