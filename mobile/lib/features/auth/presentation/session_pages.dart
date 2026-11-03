/// Splash and the session-level screens (screen spec §1.1, §1.6, §1.10; state spec §2,
/// §3). None of them grants anything: each shows what the backend reported.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/network/api_failure.dart';
import '../../../design/design.dart';
import '../application/auth_providers.dart';
import '../application/session_controller.dart';
import '../application/sign_in_controller.dart';
import '../data/auth_models.dart';
import 'auth_widgets.dart';
import 'legal_pages.dart';

/// The light opening screen while the stored session is checked: the official logo at once,
/// a soft shadow rising under it, a slim progress bar only after a second and a plain note if
/// the check is slow. There is no artificial delay: the session state decides when it ends.
class SplashPage extends StatefulWidget {
  const SplashPage({super.key});

  @override
  State<SplashPage> createState() => _SplashPageState();
}

class _SplashPageState extends State<SplashPage> with SingleTickerProviderStateMixin {
  late final AnimationController _rise = AnimationController(vsync: this, duration: const Duration(milliseconds: 700));
  Timer? _progressTimer;
  Timer? _noteTimer;
  bool _showProgress = false;
  bool _showNote = false;

  @override
  void initState() {
    super.initState();
    _progressTimer = Timer(const Duration(seconds: 1), () {
      if (mounted) setState(() => _showProgress = true);
    });
    _noteTimer = Timer(const Duration(seconds: 6), () {
      if (mounted) setState(() => _showNote = true);
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (MediaQuery.disableAnimationsOf(context)) {
      _rise.value = 1;
    } else if (!_rise.isAnimating && _rise.value == 0) {
      unawaited(_rise.forward());
    }
  }

  @override
  void dispose() {
    _progressTimer?.cancel();
    _noteTimer?.cancel();
    _rise.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Scaffold(
      backgroundColor: colors.background,
      body: Semantics(
        label: 'STrading, checking your session',
        container: true,
        // One announcement; the logo and the note are not read a second time.
        excludeSemantics: true,
        child: Stack(
          children: [
            Center(
              child: AnimatedBuilder(
                animation: _rise,
                builder: (context, _) => StBrandLogo(lift: Curves.easeOutCubic.transform(_rise.value)),
              ),
            ),
            Align(
              alignment: const Alignment(0, 0.42),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  SizedBox(
                    width: 96,
                    height: 3,
                    child: _showProgress
                        ? ClipRRect(
                            borderRadius: BorderRadius.circular(2),
                            child: LinearProgressIndicator(
                              color: colors.primary,
                              backgroundColor: colors.primary.withValues(alpha: 0.12),
                            ),
                          )
                        : null,
                  ),
                  const SizedBox(height: Space.s3),
                  AnimatedOpacity(
                    opacity: _showNote ? 1 : 0,
                    duration: const Duration(milliseconds: 240),
                    child: Text('Taking longer than usual', style: AppType.bodyS.copyWith(color: colors.textSecondary)),
                  ),
                ],
              ),
            ),
          ],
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

/// The terms gate (screen spec §1.6, D-109). Every document is read to the end, then "Accept &
/// Continue" records the versions shown. There is no way past it without accepting (owner).
class TermsGatePage extends ConsumerStatefulWidget {
  const TermsGatePage({super.key});

  @override
  ConsumerState<TermsGatePage> createState() => _TermsGatePageState();
}

class _TermsGatePageState extends ConsumerState<TermsGatePage> {
  bool _busy = false;
  String? _error;

  Future<void> _accept(List<RequiredDocument> documents) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    final error = await acceptDocuments(ref, documents);
    if (mounted) {
      setState(() {
        _busy = false;
        _error = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(sessionControllerProvider);
    final documents = state is SignedInSession ? state.account.termsRequired : const <RequiredDocument>[];
    final read = ref.watch(readDocumentsProvider);
    final allRead = documents.isNotEmpty && documents.every((d) => read.contains('${d.documentType}:${d.version}'));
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
          'Read each document to the end, then accept to buy or sell.',
          style: AppType.bodyM.copyWith(color: colors.textSecondary),
        ),
        const SizedBox(height: Space.s5),
        StCard(
          padding: EdgeInsets.zero,
          child: Column(
            children: [
              for (var i = 0; i < documents.length; i++) ...[
                if (i > 0) const Divider(indent: Space.s4, endIndent: Space.s4),
                _DocumentRow(
                  document: documents[i],
                  read: read.contains('${documents[i].documentType}:${documents[i].version}'),
                  onOpen: _busy ? null : () => context.push(Routes.termsReader(documents[i].documentType)),
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: Space.s4),
        const BehaviourRulesCard(),
        if (_error != null) ...[
          const SizedBox(height: Space.s4),
          StBanner(family: StatusFamily.error, icon: Symbols.error_rounded, message: _error!),
        ],
      ],
      actions: [
        StButton(
          label: 'Accept & Continue',
          expand: true,
          loading: _busy,
          onPressed: allRead && !_busy ? () => _accept(documents) : null,
        ),
      ],
    );
  }
}

class _DocumentRow extends StatelessWidget {
  const _DocumentRow({required this.document, required this.read, required this.onOpen});

  final RequiredDocument document;
  final bool read;
  final VoidCallback? onOpen;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      container: true,
      button: true,
      label: '${document.displayName}, version ${document.version}, ${read ? 'read' : 'not read'}',
      onTap: onOpen,
      excludeSemantics: true,
      child: InkWell(
        onTap: onOpen,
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
                read
                    ? const StStatusPill(family: StatusFamily.verified, label: 'Read', icon: Symbols.check_rounded)
                    : const StStatusPill(
                        family: StatusFamily.neutral,
                        label: 'Read now',
                        icon: Symbols.article_rounded,
                      ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
