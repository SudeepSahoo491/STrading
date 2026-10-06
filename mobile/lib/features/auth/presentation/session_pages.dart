/// Splash and the session-level screens (screen spec §1.1, §1.6, §1.10; state spec §2,
/// §3). None of them grants anything: each shows what the backend reported.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../core/network/api_failure.dart';
import '../../../design/design.dart';
import '../application/auth_providers.dart';
import '../application/session_controller.dart';
import '../application/sign_in_controller.dart';
import '../data/auth_models.dart';
import 'auth_widgets.dart';

/// Cyprus with the Sand wordmark while the stored session is checked; a small
/// progress indicator appears only if the check takes longer than a second.
class SplashPage extends StatefulWidget {
  const SplashPage({super.key});

  @override
  State<SplashPage> createState() => _SplashPageState();
}

class _SplashPageState extends State<SplashPage> {
  Timer? _timer;
  bool _slow = false;

  @override
  void initState() {
    super.initState();
    _timer = Timer(const Duration(seconds: 1), () {
      if (mounted) setState(() => _slow = true);
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Scaffold(
      backgroundColor: colors.primary,
      body: Semantics(
        label: 'STrading, checking your session',
        container: true,
        // One announcement; the wordmark's own label is not read a second time.
        excludeSemantics: true,
        child: Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const StWordmark(size: 32, onPrimary: true),
              const SizedBox(height: Space.s6),
              SizedBox.square(
                dimension: Sizes.iconSm,
                child: _slow ? CircularProgressIndicator(strokeWidth: 2, color: colors.onPrimary) : null,
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// The stored session could not be checked: offline, rate limited or unavailable.
/// The app is not signed in; the tokens are kept so "Try again" can resume.
class SessionUnavailablePage extends ConsumerWidget {
  const SessionUnavailablePage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(sessionControllerProvider);
    final failure = state is SessionUnavailable ? state.failure : null;
    final controller = ref.read(sessionControllerProvider.notifier);
    final now = ref.watch(clockProvider);
    return Scaffold(
      body: switch (failure?.kind) {
        ApiFailureKind.network || ApiFailureKind.timeout => StFullScreenState(
          motif: SpotMotif.offline,
          title: "You're offline",
          message: 'Connect to the internet to continue.',
          action: StButton(label: 'Try again', expand: true, onPressed: controller.restore),
        ),
        ApiFailureKind.rateLimited => _RateLimited(failure: failure!, now: now, onRetry: controller.restore),
        _ => StFullScreenState(
          motif: SpotMotif.error,
          title: 'Something went wrong',
          message: "We couldn't reach STrading. Try again.",
          action: StButton(label: 'Try again', expand: true, onPressed: controller.restore),
        ),
      },
    );
  }
}

class _RateLimited extends StatefulWidget {
  const _RateLimited({required this.failure, required this.now, required this.onRetry});

  final ApiFailure failure;
  final DateTime Function() now;
  final VoidCallback onRetry;

  @override
  State<_RateLimited> createState() => _RateLimitedState();
}

class _RateLimitedState extends State<_RateLimited> {
  late final DateTime _until = widget.now().add(widget.failure.retryAfter ?? const Duration(minutes: 1));

  @override
  Widget build(BuildContext context) {
    return SecondTicker(
      active: true,
      builder: (context) {
        final remaining = _until.difference(widget.now());
        final waiting = remaining > Duration.zero;
        return StFullScreenState(
          motif: SpotMotif.error,
          title: 'Too many attempts',
          message: waiting ? SignInText.tooManyIn(remaining) : 'You can try again now.',
          action: StButton(label: 'Try again', expand: true, onPressed: waiting ? null : widget.onRetry),
        );
      },
    );
  }
}

/// INTEGRITY_CHECK_FAILED (UI_SPEC §2; state spec §2).
class IntegrityFailurePage extends ConsumerWidget {
  const IntegrityFailurePage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Scaffold(
      body: StFullScreenState(
        motif: SpotMotif.protected,
        title: "This device can't be verified",
        message:
            "STrading couldn't confirm this device, so sign-in is paused. Try again later. "
            'If it keeps happening, contact Customer Care.',
        action: StButton(
          label: 'Try again',
          expand: true,
          onPressed: ref.read(sessionControllerProvider.notifier).leaveIntegrityFailure,
        ),
      ),
    );
  }
}

/// The account status interstitial, once per session (state spec §3). The words
/// "banned" and "permanent" are never used (D-076).
class RestrictedAccountPage extends ConsumerWidget {
  const RestrictedAccountPage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(sessionControllerProvider);
    final status = state is SignedInSession ? state.account.status : '';
    final colors = AppColors.of(context);
    final (label, family) = switch (status) {
      'FROZEN' => ('Frozen', StatusFamily.frozen),
      'BLOCKED' => ('Blocked', StatusFamily.restricted),
      'SUSPENDED' => ('Suspended', StatusFamily.restricted),
      _ => ('Restricted', StatusFamily.restricted),
    };
    return Scaffold(
      body: ClayScope(
        child: StFullScreenState(
          motif: SpotMotif.restricted,
          title: 'Your account is restricted',
          message: 'Buying, selling and other financial actions are paused for now.',
          extra: Column(
            children: [
              StStatusPill(family: family, label: label, icon: Symbols.lock_rounded),
              const SizedBox(height: Space.s4),
              Text(
                'You can still sign in, see your history, rewards and commission, and contact Customer Care.',
                textAlign: TextAlign.center,
                style: AppType.bodyM.copyWith(color: colors.textSecondary),
              ),
            ],
          ),
          action: StButton(
            label: 'Continue',
            expand: true,
            onPressed: ref.read(sessionControllerProvider.notifier).acknowledgeRestriction,
          ),
        ),
      ),
    );
  }
}

/// The terms gate (screen spec §1.6). The document text has no API yet (D-1), so no
/// document can be read or accepted here and nothing is ever marked accepted by the
/// app; "Not now" continues with marketplace features blocked by the server (§0A).
class TermsGatePage extends ConsumerWidget {
  const TermsGatePage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(sessionControllerProvider);
    final documents = state is SignedInSession ? state.account.termsRequired : const <RequiredDocument>[];
    final colors = AppColors.of(context);
    return AuthScaffold(
      content: [
        const SizedBox(height: Space.s4),
        Semantics(
          header: true,
          child: Text('Before you continue', style: AppType.headlineM.copyWith(color: colors.textPrimary)),
        ),
        const SizedBox(height: Space.s2),
        Text(
          'These documents need your acceptance before you can buy or sell.',
          style: AppType.bodyM.copyWith(color: colors.textSecondary),
        ),
        const SizedBox(height: Space.s5),
        StCard(
          padding: EdgeInsets.zero,
          child: Column(
            children: [
              for (var i = 0; i < documents.length; i++) ...[
                if (i > 0) const Divider(indent: Space.s4, endIndent: Space.s4),
                _DocumentRow(document: documents[i]),
              ],
            ],
          ),
        ),
        const SizedBox(height: Space.s4),
        const StBanner(
          family: StatusFamily.info,
          icon: Symbols.info_rounded,
          message: "The documents can't be opened in the app yet, so they can't be accepted here.",
        ),
      ],
      actions: [
        const StButton(label: 'Accept and continue', expand: true, onPressed: null),
        StButton.text(label: 'Not now', onPressed: ref.read(sessionControllerProvider.notifier).deferTerms),
      ],
    );
  }
}

class _DocumentRow extends StatelessWidget {
  const _DocumentRow({required this.document});

  final RequiredDocument document;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      container: true,
      label: '${document.displayName}, version ${document.version}, not accepted',
      excludeSemantics: true,
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 56),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s2),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(document.displayName, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                    Text('Version ${document.version}', style: AppType.bodyS.copyWith(color: colors.textSecondary)),
                  ],
                ),
              ),
              const SizedBox(width: Space.s2),
              const StStatusPill(family: StatusFamily.neutral, label: 'Not accepted', icon: Symbols.schedule_rounded),
            ],
          ),
        ),
      ),
    );
  }
}

/// "Sign out" (UI_SPEC §9 Log Out): the server revokes the session, then the device is
/// cleared even if the server cannot be reached.
class SignOutButton extends ConsumerStatefulWidget {
  const SignOutButton({super.key});

  @override
  ConsumerState<SignOutButton> createState() => _SignOutButtonState();
}

class _SignOutButtonState extends ConsumerState<SignOutButton> {
  bool _busy = false;

  Future<void> _signOut() async {
    setState(() => _busy = true);
    await ref.read(sessionControllerProvider.notifier).signOut();
    if (mounted) setState(() => _busy = false);
  }

  @override
  Widget build(BuildContext context) =>
      StButton.secondary(label: 'Sign out', icon: Symbols.logout_rounded, loading: _busy, onPressed: _signOut);
}
