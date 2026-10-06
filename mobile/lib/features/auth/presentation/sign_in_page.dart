/// Phone entry, code and username (screen spec §1.2–§1.4; UI_SPEC §2), in Cyprus Clay:
/// flat headline, inset fields, one elevated primary action in the sticky bar.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../design/design.dart';
import '../application/auth_providers.dart';
import '../application/session_controller.dart';
import '../application/sign_in_controller.dart';
import '../domain/phone_number.dart';
import '../domain/username.dart';
import 'auth_widgets.dart';

class SignInPage extends ConsumerStatefulWidget {
  const SignInPage({super.key});

  @override
  ConsumerState<SignInPage> createState() => _SignInPageState();
}

class _SignInPageState extends ConsumerState<SignInPage> {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final session = ref.read(sessionControllerProvider);
      if (session is SignedOut) {
        switch (session.notice) {
          case SignedOutNotice.sessionEnded:
            showStSnackbar(context, 'Please sign in again');
          case SignedOutNotice.signedOut:
            showStSnackbar(context, 'You signed out');
          case SignedOutNotice.none:
            break;
        }
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final step = ref.watch(signInControllerProvider.select((s) => s.step));
    final controller = ref.read(signInControllerProvider.notifier);
    final page = switch (step) {
      SignInStep.phone => const _PhoneStep(key: ValueKey('phone')),
      SignInStep.code => const _CodeStep(key: ValueKey('code')),
      SignInStep.username => const _UsernameStep(key: ValueKey('username')),
    };
    return PopScope(
      canPop: step == SignInStep.phone,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) controller.changeNumber();
      },
      child: AnimatedSwitcher(duration: AppMotion.of(context, AppMotion.page), child: page),
    );
  }
}

class _PhoneStep extends ConsumerStatefulWidget {
  const _PhoneStep({super.key});

  @override
  ConsumerState<_PhoneStep> createState() => _PhoneStepState();
}

class _PhoneStepState extends ConsumerState<_PhoneStep> {
  late final TextEditingController _phone = TextEditingController(
    text: ref.read(signInControllerProvider).nationalDigits,
  );

  @override
  void dispose() {
    _phone.dispose();
    super.dispose();
  }

  void _submit() => ref.read(signInControllerProvider.notifier).submitPhone(_phone.text);

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(signInControllerProvider);
    final colors = AppColors.of(context);
    final now = ref.watch(clockProvider);
    final limitedUntil = state.rateLimitedUntil;
    return SecondTicker(
      active: limitedUntil != null,
      builder: (context) {
        final limited = limitedUntil != null && now().isBefore(limitedUntil);
        final error = limited ? SignInText.tooManyIn(limitedUntil.difference(now())) : state.error;
        final fieldError = error == SignInText.invalidPhone ? error : null;
        final actionError = fieldError == null ? error : null;
        return AuthScaffold(
          content: [
            const SizedBox(height: Space.s4),
            const Align(alignment: Alignment.centerLeft, child: StWordmark()),
            const SizedBox(height: Space.s6),
            Semantics(
              header: true,
              child: Text('Sign in with your phone', style: AppType.display.copyWith(color: colors.textPrimary)),
            ),
            const SizedBox(height: Space.s2),
            Text(
              "We'll send a 6-digit code to this number.",
              style: AppType.bodyM.copyWith(color: colors.textSecondary),
            ),
            const SizedBox(height: Space.s6),
            if (state.notice != null) ...[
              StBanner(family: StatusFamily.info, message: state.notice!, icon: Symbols.info_rounded),
              const SizedBox(height: Space.s4),
            ],
            StTextField(
              label: 'Mobile number',
              controller: _phone,
              prefixText: PhoneNumber.countryCode,
              keyboardType: TextInputType.phone,
              inputFormatters: const [PhoneInputFormatter()],
              autofillHints: const [AutofillHints.telephoneNumberNational],
              textInputAction: TextInputAction.done,
              onSubmitted: (_) => _submit(),
              enabled: !state.busy,
              errorText: fieldError,
            ),
          ],
          actions: [
            StButton(label: 'Send OTP', expand: true, loading: state.busy, onPressed: limited ? null : _submit),
            if (actionError != null) InlineError(actionError),
          ],
        );
      },
    );
  }
}

class _CodeStep extends ConsumerStatefulWidget {
  const _CodeStep({super.key});

  @override
  ConsumerState<_CodeStep> createState() => _CodeStepState();
}

class _CodeStepState extends ConsumerState<_CodeStep> {
  String _code = '';
  int _codesSent = 0;

  void _verify() => ref.read(signInControllerProvider.notifier).submitCode(_code);

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(signInControllerProvider);
    final controller = ref.read(signInControllerProvider.notifier);
    final colors = AppColors.of(context);
    final now = ref.watch(clockProvider);
    final limitedUntil = state.rateLimitedUntil;
    final resendAt = state.resendAvailableAt;
    // A new code was sent: the field starts empty (the old digits are useless).
    if (state.codesSent != _codesSent) {
      _codesSent = state.codesSent;
      _code = '';
    }
    return SecondTicker(
      active: limitedUntil != null || resendAt != null,
      builder: (context) {
        final limited = limitedUntil != null && now().isBefore(limitedUntil);
        final error = limited ? SignInText.tooManyIn(limitedUntil.difference(now())) : state.error;
        final codeError = !limited && error != null && error != SignInText.offline && error != SignInText.generic
            ? error
            : null;
        final actionError = codeError == null ? error : null;
        final waiting = resendAt != null && now().isBefore(resendAt);
        final seconds = waiting ? resendAt.difference(now()).inSeconds + 1 : 0;
        return AuthScaffold(
          top: Align(
            alignment: Alignment.centerLeft,
            child: Padding(
              padding: const EdgeInsets.all(Space.s1),
              child: StFloatingIconButton(
                icon: Symbols.arrow_back_rounded,
                semanticLabel: 'Back',
                onPressed: state.busy ? null : controller.changeNumber,
              ),
            ),
          ),
          content: [
            Semantics(
              header: true,
              child: Text('Enter the code', style: AppType.headlineM.copyWith(color: colors.textPrimary)),
            ),
            const SizedBox(height: Space.s2),
            Wrap(
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Text('Sent to ${state.maskedPhone}', style: AppType.bodyM.copyWith(color: colors.textSecondary)),
                StButton.text(label: 'Change number', onPressed: state.busy ? null : controller.changeNumber),
              ],
            ),
            const SizedBox(height: Space.s5),
            StOtpField(
              key: ValueKey('code-${state.codesSent}'),
              autofocus: true,
              enabled: !state.busy,
              errorText: codeError,
              onChanged: (value) => setState(() => _code = value),
              onCompleted: (value) {
                _code = value;
                _verify();
              },
            ),
            const SizedBox(height: Space.s4),
            if (waiting)
              Text(
                'Resend code in 0:${seconds.toString().padLeft(2, '0')}',
                style: AppType.bodyS.copyWith(color: colors.textTertiary),
              )
            else
              Align(
                alignment: Alignment.centerLeft,
                child: StButton.text(
                  label: 'Resend code',
                  onPressed: state.busy || limited ? null : controller.resendCode,
                ),
              ),
          ],
          actions: [
            StButton(
              label: 'Verify',
              expand: true,
              loading: state.busy,
              onPressed: limited || _code.length != 6 ? null : _verify,
            ),
            if (actionError != null) InlineError(actionError),
          ],
        );
      },
    );
  }
}

class _UsernameStep extends ConsumerStatefulWidget {
  const _UsernameStep({super.key});

  @override
  ConsumerState<_UsernameStep> createState() => _UsernameStepState();
}

class _UsernameStepState extends ConsumerState<_UsernameStep> {
  final TextEditingController _name = TextEditingController();
  bool _formatError = false;

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  void _submit() => ref.read(signInControllerProvider.notifier).submitUsername(_name.text);

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(signInControllerProvider);
    final colors = AppColors.of(context);
    final now = ref.watch(clockProvider);
    final limitedUntil = state.rateLimitedUntil;
    return SecondTicker(
      active: limitedUntil != null,
      builder: (context) {
        final limited = limitedUntil != null && now().isBefore(limitedUntil);
        final serverError = limited ? SignInText.tooManyIn(limitedUntil.difference(now())) : state.error;
        final fieldError = _formatError
            ? SignInText.invalidUsername
            : (serverError == SignInText.usernameUnavailable || serverError == SignInText.invalidUsername
                  ? serverError
                  : null);
        final actionError = fieldError == null ? serverError : null;
        return AuthScaffold(
          content: [
            const SizedBox(height: Space.s4),
            Semantics(
              header: true,
              child: Text('Choose your username', style: AppType.headlineM.copyWith(color: colors.textPrimary)),
            ),
            const SizedBox(height: Space.s6),
            StTextField(
              label: 'Username',
              controller: _name,
              helper: Username.hint,
              autofocus: true,
              enabled: !state.busy,
              errorText: fieldError,
              keyboardType: TextInputType.text,
              textInputAction: TextInputAction.done,
              inputFormatters: [LengthLimitingTextInputFormatter(30)],
              onChanged: (value) => setState(() => _formatError = value.isNotEmpty && !Username.isValid(value)),
              onSubmitted: (_) => _submit(),
            ),
          ],
          actions: [
            StButton(
              label: 'Continue',
              expand: true,
              loading: state.busy,
              onPressed: limited || _formatError ? null : _submit,
            ),
            if (actionError != null) InlineError(actionError),
          ],
        );
      },
    );
  }
}
