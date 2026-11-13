/// Step-up (state spec §2 STEP-UP REQUIRED; screen spec §6.9): when a sensitive action
/// answers `STEP_UP_REQUIRED`, the StepUpSheet asks "Confirm it's you", sends a fresh
/// phone code to the account's number, proves it with `POST /v1/auth/step-up`, and the
/// original action is retried once with the same idempotency key.
///
/// The app knows only the last four digits of the account's number, so the user types
/// the number; the backend decides whether it is the account's phone. The number and
/// the code are never stored or logged.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_failure.dart';
import '../../../design/design.dart';
import '../../shared/account_scope.dart';
import '../../shared/status_display.dart';
import '../application/auth_providers.dart';
import '../application/sign_in_controller.dart';
import '../data/phone_verifier.dart';
import '../domain/phone_number.dart';
import 'auth_widgets.dart';

/// The user closed the sheet without confirming; the action did not run again.
class StepUpCancelled implements Exception {
  const StepUpCancelled();
}

abstract final class StepUpText {
  static const String title = "Confirm it's you";
  static const String notConfirmed = "We couldn't confirm it's you. Check the number and request a new code.";
  static const String integrity = "This device can't be verified.";

  static String intro(String last4) =>
      "For your security, confirm this account's mobile number. We'll send a code to the number ending $last4.";

  static String wrongNumber(String last4) => 'Enter the number ending $last4.';
}

/// Shows the sheet; true when the backend accepted the fresh code.
Future<bool> showStepUpSheet(BuildContext context) async =>
    await showStBottomSheet<bool>(context, title: StepUpText.title, builder: (_) => const StepUpContent()) ?? false;

/// Runs [attempt]; after `STEP_UP_REQUIRED` it shows the sheet and runs [attempt] once
/// more. [attempt] must reuse its idempotency key (the failed request consumed none).
/// Throws [StepUpCancelled] when the user closes the sheet.
Future<T> runWithStepUp<T>(BuildContext context, Future<T> Function() attempt) async {
  try {
    return await attempt();
  } on ApiFailure catch (failure) {
    if (failure.kind != ApiFailureKind.stepUpRequired || !context.mounted) rethrow;
    final confirmed = await showStepUpSheet(context);
    if (!confirmed) throw const StepUpCancelled();
    return attempt();
  }
}

enum _Stage { phone, code }

class StepUpContent extends ConsumerStatefulWidget {
  const StepUpContent({super.key});

  @override
  ConsumerState<StepUpContent> createState() => _StepUpContentState();
}

class _StepUpContentState extends ConsumerState<StepUpContent> {
  final TextEditingController _phone = TextEditingController();
  _Stage _stage = _Stage.phone;
  bool _busy = false;
  String? _error;
  String _national = '';
  PhoneVerification? _verification;
  int _codeAttempt = 0;

  @override
  void dispose() {
    _phone.dispose();
    super.dispose();
  }

  String get _last4 => ref.read(signedInAccountProvider)?.phoneLast4 ?? '';

  String _verificationText(PhoneVerificationFailureKind kind) => switch (kind) {
    PhoneVerificationFailureKind.invalidPhone => SignInText.invalidPhone,
    PhoneVerificationFailureKind.invalidCode => SignInText.wrongCode,
    PhoneVerificationFailureKind.codeExpired => SignInText.expiredCode,
    PhoneVerificationFailureKind.tooManyRequests => SignInText.tooManyLater,
    PhoneVerificationFailureKind.network => SignInText.offline,
    PhoneVerificationFailureKind.unavailable => SignInText.unavailable,
    PhoneVerificationFailureKind.failed => SignInText.generic,
  };

  Future<void> _send() async {
    final digits = PhoneNumber.nationalDigits(_phone.text);
    if (digits == null) {
      setState(() => _error = SignInText.invalidPhone);
      return;
    }
    if (!digits.endsWith(_last4)) {
      setState(() => _error = StepUpText.wrongNumber(_last4));
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final verification = await ref
          .read(phoneVerifierProvider)
          .sendCode(PhoneNumber.toE164(digits), resendOf: _verification);
      if (!mounted) return;
      setState(() {
        _verification = verification;
        _national = digits;
        _stage = _Stage.code;
        _codeAttempt++;
        _busy = false;
      });
    } on PhoneVerificationFailure catch (failure) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = _verificationText(failure.kind);
      });
    }
  }

  Future<void> _confirm(String code) async {
    final verification = _verification;
    if (verification == null || _busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final idToken = await verification.confirm(code);
      await ref.read(authRepositoryProvider).stepUp(idToken);
      if (mounted) Navigator.of(context).pop(true);
    } on PhoneVerificationFailure catch (failure) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = _verificationText(failure.kind);
      });
    } on ApiFailure catch (failure) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = switch (failure.kind) {
          ApiFailureKind.stepUpRequired => StepUpText.notConfirmed,
          ApiFailureKind.integrityFailed => StepUpText.integrity,
          _ => FailureText.of(failure),
        };
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return ClayScope(
      child: Flexible(
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_stage == _Stage.phone) ...[
                Text(StepUpText.intro(_last4), style: AppType.bodyM.copyWith(color: colors.textSecondary)),
                const SizedBox(height: Space.s4),
                StTextField(
                  label: 'Mobile number',
                  controller: _phone,
                  prefixText: PhoneNumber.countryCode,
                  keyboardType: TextInputType.phone,
                  inputFormatters: const [PhoneInputFormatter()],
                  enabled: !_busy,
                  errorText: _error,
                  sensitive: true,
                  onSubmitted: (_) => unawaited(_send()),
                ),
                const SizedBox(height: Space.s5),
                StButton(label: 'Send code', expand: true, loading: _busy, onPressed: _busy ? null : _send),
              ] else ...[
                Text(
                  'Enter the 6-digit code sent to ${PhoneNumber.masked(_national)}.',
                  style: AppType.bodyM.copyWith(color: colors.textSecondary),
                ),
                const SizedBox(height: Space.s4),
                StOtpField(
                  key: ValueKey(_codeAttempt),
                  autofocus: true,
                  enabled: !_busy,
                  onCompleted: (code) => unawaited(_confirm(code)),
                ),
                if (_error != null) ...[const SizedBox(height: Space.s3), InlineError(_error!)],
                const SizedBox(height: Space.s4),
                StButton.text(label: 'Send a new code', onPressed: _busy ? null : _send),
              ],
              const SizedBox(height: Space.s2),
              StButton.text(label: 'Cancel', onPressed: () => Navigator.of(context).pop(false)),
            ],
          ),
        ),
      ),
    );
  }
}
