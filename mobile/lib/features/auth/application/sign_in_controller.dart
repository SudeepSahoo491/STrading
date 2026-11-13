/// The sign-in flow: phone → code → (new phone) username (UI_SPEC §2; screen spec
/// §1.2–§1.4). The flow ends only when the backend has issued a session; every
/// failure maps to a calm, user-safe message and never to a signed-in state.
///
/// The login nonce, the code session and the sign-up ticket stay inside this
/// controller; they are never logged, persisted or shown.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_failure.dart';
import '../data/auth_models.dart';
import '../data/phone_verifier.dart';
import '../domain/phone_number.dart';
import '../domain/username.dart';
import 'auth_providers.dart';
import 'session_controller.dart';

enum SignInStep { phone, code, username }

/// User-facing texts (UI_SPEC §2; state spec §2, §12).
abstract final class SignInText {
  static const String invalidPhone = 'Enter a valid 10-digit mobile number.';
  static const String offline = "You're offline. Check your connection and try again.";
  static const String generic = 'Something went wrong. Try again.';
  static const String unavailable = "Sign-in isn't available in this version of the app.";
  static const String tooManyLater = 'Too many attempts, try again later.';
  static const String wrongCode = 'That code is incorrect. Check it and try again.';
  static const String expiredCode = 'This code has expired. Request a new code.';
  static const String codeNotAccepted = "We couldn't sign you in with this code. Request a new code.";
  static const String invalidUsername = 'Use 3–30 letters, numbers or _, starting with a letter.';
  static const String usernameUnavailable = 'This username is not available';
  static const String ticketExpired = 'Your code expired. Start again';

  /// "Too many attempts, try again in N min" (UI_SPEC §2), rounded up to a minute.
  static String tooManyIn(Duration remaining) {
    final minutes = (remaining.inSeconds / 60).ceil().clamp(1, 1 << 20);
    return 'Too many attempts, try again in $minutes min';
  }
}

class SignInState {
  const SignInState({
    this.step = SignInStep.phone,
    this.busy = false,
    this.nationalDigits = '',
    this.error,
    this.rateLimitedUntil,
    this.resendAvailableAt,
    this.notice,
    this.codesSent = 0,
  });

  final SignInStep step;
  final bool busy;
  final String nationalDigits;

  /// The inline error under the current step's field or action.
  final String? error;

  /// RATE_LIMITED with `retry_after_seconds`: the action stays disabled until then.
  final DateTime? rateLimitedUntil;
  final DateTime? resendAvailableAt;

  /// A one-off message on the phone step (for example "Your code expired. Start again").
  final String? notice;

  /// Counts the codes sent; the code field starts empty for each new code.
  final int codesSent;

  String get maskedPhone => PhoneNumber.masked(nationalDigits);

  SignInState copyWith({
    SignInStep? step,
    bool? busy,
    String? nationalDigits,
    String? Function()? error,
    DateTime? Function()? rateLimitedUntil,
    DateTime? Function()? resendAvailableAt,
    String? Function()? notice,
    int? codesSent,
  }) => SignInState(
    step: step ?? this.step,
    busy: busy ?? this.busy,
    nationalDigits: nationalDigits ?? this.nationalDigits,
    error: error != null ? error() : this.error,
    rateLimitedUntil: rateLimitedUntil != null ? rateLimitedUntil() : this.rateLimitedUntil,
    resendAvailableAt: resendAvailableAt != null ? resendAvailableAt() : this.resendAvailableAt,
    notice: notice != null ? notice() : this.notice,
    codesSent: codesSent ?? this.codesSent,
  );
}

class SignInController extends Notifier<SignInState> {
  /// The wait before "Resend code" (an engineering default, D-092).
  static const Duration resendDelay = Duration(seconds: 30);

  String? _nonce;
  PhoneVerification? _verification;
  String? _signupTicket;

  DateTime _now() => ref.read(clockProvider)();

  @override
  SignInState build() => const SignInState();

  bool isRateLimited() {
    final until = state.rateLimitedUntil;
    return until != null && _now().isBefore(until);
  }

  /// "Send OTP": `POST /v1/auth/start` (integrity, rate limits), then the code.
  Future<void> submitPhone(String input) async {
    if (state.busy || isRateLimited()) return;
    final digits = PhoneNumber.nationalDigits(input);
    if (digits == null) {
      state = state.copyWith(error: () => SignInText.invalidPhone, notice: () => null);
      return;
    }
    state = state.copyWith(busy: true, nationalDigits: digits, error: () => null, notice: () => null);
    final sent = await _sendCode(digits);
    if (sent) {
      state = state.copyWith(
        step: SignInStep.code,
        busy: false,
        resendAvailableAt: () => _now().add(resendDelay),
        codesSent: state.codesSent + 1,
      );
    } else {
      state = state.copyWith(busy: false);
    }
  }

  /// "Resend code": a fresh nonce and a new code.
  Future<void> resendCode() async {
    final available = state.resendAvailableAt;
    if (state.busy || isRateLimited() || (available != null && _now().isBefore(available))) return;
    state = state.copyWith(busy: true, error: () => null);
    final sent = await _sendCode(state.nationalDigits, resend: true);
    state = state.copyWith(
      busy: false,
      resendAvailableAt: sent ? () => _now().add(resendDelay) : null,
      codesSent: sent ? state.codesSent + 1 : null,
    );
  }

  /// "Change number": back to the phone step; nothing is kept.
  void changeNumber() {
    _clearSecrets();
    state = SignInState(nationalDigits: state.nationalDigits, rateLimitedUntil: state.rateLimitedUntil);
  }

  /// "Verify": Firebase checks the code, then `POST /v1/auth/verify`.
  Future<void> submitCode(String code) async {
    if (state.busy || isRateLimited()) return;
    final verification = _verification;
    final nonce = _nonce;
    if (verification == null || nonce == null) {
      changeNumber();
      return;
    }
    if (code.length != 6) {
      state = state.copyWith(error: () => SignInText.wrongCode);
      return;
    }
    state = state.copyWith(busy: true, error: () => null);
    try {
      final idToken = await verification.confirm(code);
      final client = await ref.read(clientInfoProvider.future);
      final outcome = await ref
          .read(authRepositoryProvider)
          .verify(firebaseIdToken: idToken, nonce: nonce, client: client);
      _nonce = null;
      switch (outcome) {
        case SignedIn():
          await _finish(outcome);
        case RegistrationRequired(:final signupTicket):
          _verification = null;
          _signupTicket = signupTicket;
          state = state.copyWith(step: SignInStep.username, busy: false);
      }
    } on PhoneVerificationFailure catch (failure) {
      state = state.copyWith(
        busy: false,
        error: () => switch (failure.kind) {
          PhoneVerificationFailureKind.invalidCode => SignInText.wrongCode,
          PhoneVerificationFailureKind.codeExpired => SignInText.expiredCode,
          PhoneVerificationFailureKind.tooManyRequests => SignInText.tooManyLater,
          PhoneVerificationFailureKind.network => SignInText.offline,
          PhoneVerificationFailureKind.unavailable => SignInText.unavailable,
          _ => SignInText.generic,
        },
      );
    } on ApiFailure catch (failure) {
      _handleApiFailure(failure, unauthenticated: SignInText.codeNotAccepted);
    }
  }

  /// "Continue" on the username step: `POST /v1/auth/register` (D-043).
  Future<void> submitUsername(String value) async {
    if (state.busy || isRateLimited()) return;
    final ticket = _signupTicket;
    if (ticket == null) {
      _restart(SignInText.ticketExpired);
      return;
    }
    final username = value.trim();
    if (!Username.isValid(username)) {
      state = state.copyWith(error: () => SignInText.invalidUsername);
      return;
    }
    state = state.copyWith(busy: true, error: () => null);
    try {
      final client = await ref.read(clientInfoProvider.future);
      final result = await ref
          .read(authRepositoryProvider)
          .register(signupTicket: ticket, username: username, client: client);
      await _finish(result);
    } on ApiFailure catch (failure) {
      switch (failure.code) {
        case 'USERNAME_UNAVAILABLE':
          state = state.copyWith(busy: false, error: () => SignInText.usernameUnavailable);
        case 'SIGNUP_TICKET_INVALID':
          _restart(SignInText.ticketExpired);
        default:
          if (failure.kind == ApiFailureKind.validation) {
            state = state.copyWith(busy: false, error: () => SignInText.invalidUsername);
          } else {
            _handleApiFailure(failure, unauthenticated: SignInText.ticketExpired, restartOnUnauthenticated: true);
          }
      }
    }
  }

  /// The flow is done; a later sign-in starts clean.
  void reset() {
    _clearSecrets();
    state = const SignInState();
  }

  Future<bool> _sendCode(String digits, {bool resend = false}) async {
    final e164 = PhoneNumber.toE164(digits);
    try {
      _nonce = await ref.read(authRepositoryProvider).start(e164);
      _verification = await ref.read(phoneVerifierProvider).sendCode(e164, resendOf: resend ? _verification : null);
      return true;
    } on PhoneVerificationFailure catch (failure) {
      state = state.copyWith(
        error: () => switch (failure.kind) {
          PhoneVerificationFailureKind.invalidPhone => SignInText.invalidPhone,
          PhoneVerificationFailureKind.tooManyRequests => SignInText.tooManyLater,
          PhoneVerificationFailureKind.network => SignInText.offline,
          PhoneVerificationFailureKind.unavailable => SignInText.unavailable,
          _ => SignInText.generic,
        },
      );
    } on ApiFailure catch (failure) {
      if (failure.kind == ApiFailureKind.validation) {
        state = state.copyWith(error: () => SignInText.invalidPhone);
      } else {
        _handleApiFailure(failure, unauthenticated: SignInText.generic, keepBusy: true);
      }
    }
    return false;
  }

  Future<void> _finish(SignedIn result) async {
    _clearSecrets();
    await ref.read(sessionControllerProvider.notifier).signedIn(result);
    state = const SignInState();
  }

  void _handleApiFailure(
    ApiFailure failure, {
    required String unauthenticated,
    bool restartOnUnauthenticated = false,
    bool keepBusy = false,
  }) {
    final busy = keepBusy ? state.busy : false;
    switch (failure.kind) {
      case ApiFailureKind.integrityFailed:
        _clearSecrets();
        state = const SignInState();
        ref.read(sessionControllerProvider.notifier).integrityFailed();
      case ApiFailureKind.rateLimited:
        final wait = failure.retryAfter;
        state = state.copyWith(
          busy: busy,
          rateLimitedUntil: () => wait == null ? null : _now().add(wait),
          error: () => wait == null ? SignInText.tooManyLater : SignInText.tooManyIn(wait),
        );
      case ApiFailureKind.network || ApiFailureKind.timeout:
        state = state.copyWith(busy: busy, error: () => SignInText.offline);
      case ApiFailureKind.unauthenticated:
        if (restartOnUnauthenticated) {
          _restart(unauthenticated);
        } else {
          state = state.copyWith(busy: busy, error: () => unauthenticated);
        }
      default:
        state = state.copyWith(busy: busy, error: () => SignInText.generic);
    }
  }

  void _restart(String notice) {
    _clearSecrets();
    state = SignInState(nationalDigits: state.nationalDigits, notice: notice, rateLimitedUntil: state.rateLimitedUntil);
  }

  void _clearSecrets() {
    _nonce = null;
    _verification = null;
    _signupTicket = null;
  }
}

final signInControllerProvider = NotifierProvider<SignInController, SignInState>(SignInController.new);
