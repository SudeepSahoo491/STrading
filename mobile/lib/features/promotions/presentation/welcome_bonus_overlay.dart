/// The welcome bonus claim screen (owner D-124): shown over the whole app shell, Home
/// visible but blurred behind it, while the server reports a claimable bonus.
///
/// * "Congratulations" with a trophy cup on each upper side, "Your bonus", the server's
///   amount and a glossy "Claim" button with a lightning sheen.
/// * Nothing behind it can be used until the claim succeeds: taps, Back and assistive
///   technology stay on the card. The screen says nothing about that.
/// * The claim carries an `Idempotency-Key` (reused on a retry). The screen closes only
///   after the server confirms; a failure keeps it open with a short message.
/// * Offline the server cannot be asked, so nothing is shown; it appears on reconnect.
library;

import 'dart:async';
import 'dart:math' as math;
import 'dart:ui' show ImageFilter;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../core/network/api_failure.dart';
import '../../../core/network/connectivity.dart';
import '../../../core/network/idempotency.dart';
import '../../../design/design.dart';
import '../application/bonus_providers.dart';

abstract final class WelcomeBonusText {
  static const String congratulations = 'Congratulations!';
  static const String yourBonus = 'Your bonus';
  static const String use = 'Use it when you list a product.';
  static const String claim = 'Claim';
  static const String failed = "Couldn't claim right now. Please try again.";
  static String claimed(String amount) => 'Bonus claimed: $amount';
}

// The gold of the cups, the amount and the Claim button.
const Color _goldLight = Color(0xFFFFE69A);
const Color _gold = Color(0xFFFFC53D);
const Color _goldDeep = Color(0xFFE08A00);
const Color _cardTop = Color(0xFF0B5A52);
const Color _cardBottom = Color(0xFF14110F);

/// Covers [child] with the claim screen while the server reports a claimable bonus.
class WelcomeBonusGate extends ConsumerWidget {
  const WelcomeBonusGate({required this.child, super.key});

  final Widget child;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final offline = ref.watch(connectivityProvider) == ConnectivityStatus.offline;
    final status = ref.watch(welcomeBonusProvider).value;
    final bonus = status?.bonus;
    final show = !offline && status != null && status.claimable && bonus != null;
    return PopScope(
      canPop: !show,
      child: Stack(
        fit: StackFit.expand,
        children: [
          // Home stays painted, but nothing behind the card can be reached.
          ExcludeSemantics(
            excluding: show,
            child: AbsorbPointer(absorbing: show, child: child),
          ),
          if (show) WelcomeBonusOverlay(amount: bonus.amount.display),
        ],
      ),
    );
  }
}

class WelcomeBonusOverlay extends ConsumerStatefulWidget {
  const WelcomeBonusOverlay({required this.amount, super.key});

  /// The server's display string, for example "₹912".
  final String amount;

  @override
  ConsumerState<WelcomeBonusOverlay> createState() => _WelcomeBonusOverlayState();
}

class _WelcomeBonusOverlayState extends ConsumerState<WelcomeBonusOverlay> with TickerProviderStateMixin {
  final ActionKey _key = ActionKey();
  bool _claiming = false;
  String? _error;
  late final AnimationController _enter = AnimationController(vsync: this, duration: const Duration(milliseconds: 520));
  late final AnimationController _shine = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 2600),
  );

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (MediaQuery.maybeDisableAnimationsOf(context) ?? false) {
        _enter.value = 1;
      } else {
        _enter.forward();
        _shine.repeat();
      }
    });
  }

  @override
  void dispose() {
    _enter.dispose();
    _shine.dispose();
    super.dispose();
  }

  Future<void> _claim() async {
    if (_claiming) return;
    unawaited(HapticFeedback.mediumImpact());
    setState(() {
      _claiming = true;
      _error = null;
    });
    try {
      final claimed = await ref.read(bonusRepositoryProvider).claim(action: _key.next());
      _key.settle();
      if (!mounted) return;
      final messenger = ScaffoldMessenger.maybeOf(context);
      ref.read(welcomeBonusProvider.notifier).claimed();
      messenger?.showSnackBar(SnackBar(content: Text(WelcomeBonusText.claimed(claimed.amount.display))));
    } on ApiFailure catch (failure) {
      _key.settle(failure);
      if (!mounted) return;
      setState(() {
        _claiming = false;
        _error = WelcomeBonusText.failed;
      });
      // Already claimed elsewhere, or nothing to claim any more: ask the server again.
      if (failure.kind == ApiFailureKind.notFound || failure.kind == ApiFailureKind.conflict) {
        await ref.read(welcomeBonusProvider.notifier).refresh();
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final curve = CurvedAnimation(parent: _enter, curve: Curves.easeOutBack);
    return Positioned.fill(
      child: Stack(
        fit: StackFit.expand,
        children: [
          // The blurred, dimmed app behind the card.
          FadeTransition(
            opacity: _enter,
            child: BackdropFilter(
              filter: ImageFilter.blur(sigmaX: 9, sigmaY: 9),
              child: const ColoredBox(color: Color(0x8C0B0B0B)),
            ),
          ),
          SafeArea(
            child: Center(
              child: SingleChildScrollView(
                padding: const EdgeInsets.symmetric(horizontal: Space.s6, vertical: Space.s8),
                child: AnimatedBuilder(
                  animation: curve,
                  builder: (context, child) => Opacity(
                    opacity: _enter.value.clamp(0.0, 1.0),
                    child: Transform.scale(scale: 0.86 + 0.14 * curve.value, child: child),
                  ),
                  child: _card(context),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _card(BuildContext context) {
    return ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 360),
      child: Stack(
        clipBehavior: Clip.none,
        alignment: Alignment.topCenter,
        children: [
          Container(
            margin: const EdgeInsets.only(top: 44),
            padding: const EdgeInsets.fromLTRB(Space.s6, 64, Space.s6, Space.s6),
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(Radii.xl),
              gradient: const LinearGradient(
                begin: Alignment.topCenter,
                end: Alignment.bottomCenter,
                colors: [_cardTop, _cardBottom],
              ),
              border: Border.all(color: _gold.withValues(alpha: 0.55), width: 1.2),
              boxShadow: [
                BoxShadow(color: _gold.withValues(alpha: 0.28), blurRadius: 36, spreadRadius: 1),
                const BoxShadow(color: Color(0x66000000), blurRadius: 24, offset: Offset(0, 14)),
              ],
            ),
            child: Semantics(
              container: true,
              liveRegion: true,
              label: '${WelcomeBonusText.congratulations} ${WelcomeBonusText.yourBonus}, ${widget.amount}.',
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  ExcludeSemantics(
                    child: Column(
                      children: [
                        _GoldText(
                          WelcomeBonusText.congratulations,
                          style: AppType.headlineM.copyWith(fontWeight: FontWeight.w800, letterSpacing: -0.4),
                        ),
                        const SizedBox(height: Space.s1),
                        Text(
                          WelcomeBonusText.yourBonus.toUpperCase(),
                          style: AppType.labelM.copyWith(color: const Color(0xFFE8E2D2), letterSpacing: 2.4),
                        ),
                        const SizedBox(height: Space.s5),
                        _AmountPlate(amount: widget.amount),
                        const SizedBox(height: Space.s3),
                        Text(
                          WelcomeBonusText.use,
                          textAlign: TextAlign.center,
                          style: AppType.bodyS.copyWith(color: const Color(0xFFCFC8B8)),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: Space.s6),
                  _ClaimButton(shine: _shine, loading: _claiming, onPressed: _claim),
                  if (_error != null) ...[
                    const SizedBox(height: Space.s3),
                    Semantics(
                      liveRegion: true,
                      child: Text(
                        _error!,
                        textAlign: TextAlign.center,
                        style: AppType.bodyS.copyWith(color: const Color(0xFFFFB3C1)),
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ),
          // Two cups, one on each upper side, and a star burst between them.
          Positioned(top: 0, left: 6, child: _Cup(shine: _shine, tilt: -0.22)),
          Positioned(top: 0, right: 6, child: _Cup(shine: _shine, tilt: 0.22)),
          const Positioned(top: 18, child: _Sparkles()),
        ],
      ),
    );
  }
}

/// Text filled with the gold gradient.
class _GoldText extends StatelessWidget {
  const _GoldText(this.text, {required this.style});

  final String text;
  final TextStyle style;

  @override
  Widget build(BuildContext context) => ShaderMask(
    blendMode: BlendMode.srcIn,
    shaderCallback: (bounds) => const LinearGradient(
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
      colors: [_goldLight, _gold, _goldDeep],
    ).createShader(bounds),
    child: Text(
      text,
      textAlign: TextAlign.center,
      style: style.copyWith(color: Colors.white),
    ),
  );
}

class _AmountPlate extends StatelessWidget {
  const _AmountPlate({required this.amount});

  final String amount;

  @override
  Widget build(BuildContext context) => Container(
    width: double.infinity,
    padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s4),
    decoration: BoxDecoration(
      borderRadius: BorderRadius.circular(Radii.lg),
      color: Colors.white.withValues(alpha: 0.06),
      border: Border.all(color: _gold.withValues(alpha: 0.35)),
    ),
    child: FittedBox(
      fit: BoxFit.scaleDown,
      child: _GoldText(
        amount,
        style: AppType.amountXL.copyWith(fontSize: 46, height: 1.1, fontWeight: FontWeight.w800),
      ),
    ),
  );
}

/// A gold trophy cup, gently rocking, with a glint from the shared sheen.
class _Cup extends StatelessWidget {
  const _Cup({required this.shine, required this.tilt});

  final Animation<double> shine;
  final double tilt;

  @override
  Widget build(BuildContext context) => AnimatedBuilder(
    animation: shine,
    builder: (context, child) {
      final rock = math.sin(shine.value * 2 * math.pi) * 0.05;
      return Transform.rotate(angle: tilt + (tilt > 0 ? rock : -rock), child: child);
    },
    child: Container(
      width: 84,
      height: 84,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        gradient: RadialGradient(colors: [_gold.withValues(alpha: 0.35), Colors.transparent]),
      ),
      alignment: Alignment.center,
      child: ShaderMask(
        blendMode: BlendMode.srcIn,
        shaderCallback: (bounds) => const LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [_goldLight, _gold, _goldDeep],
        ).createShader(bounds),
        child: const Icon(Symbols.emoji_events_rounded, size: 64, fill: 1, color: Colors.white),
      ),
    ),
  );
}

class _Sparkles extends StatelessWidget {
  const _Sparkles();

  @override
  Widget build(BuildContext context) => const ExcludeSemantics(
    child: Row(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.end,
      children: [
        Icon(Symbols.auto_awesome_rounded, size: 18, fill: 1, color: _goldLight),
        SizedBox(width: 6),
        Icon(Symbols.auto_awesome_rounded, size: 30, fill: 1, color: _gold),
        SizedBox(width: 6),
        Icon(Symbols.auto_awesome_rounded, size: 16, fill: 1, color: _goldLight),
      ],
    ),
  );
}

/// The glossy gold "Claim" button: a gradient pill with a light top gloss, a soft glow and
/// a lightning sheen sweeping across it.
class _ClaimButton extends StatelessWidget {
  const _ClaimButton({required this.shine, required this.loading, required this.onPressed});

  final Animation<double> shine;
  final bool loading;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    final radius = BorderRadius.circular(Radii.full);
    return Semantics(
      button: true,
      enabled: !loading,
      label: WelcomeBonusText.claim,
      excludeSemantics: true,
      onTap: loading ? null : onPressed,
      child: SizedBox(
        width: double.infinity,
        height: 58,
        child: DecoratedBox(
          decoration: BoxDecoration(
            borderRadius: radius,
            gradient: const LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.bottomCenter,
              colors: [_goldLight, _gold, _goldDeep],
              stops: [0, 0.45, 1],
            ),
            boxShadow: [
              BoxShadow(color: _gold.withValues(alpha: 0.55), blurRadius: 22, spreadRadius: 1),
              const BoxShadow(color: Color(0x55000000), blurRadius: 10, offset: Offset(0, 6)),
            ],
          ),
          child: ClipRRect(
            borderRadius: radius,
            child: Material(
              type: MaterialType.transparency,
              child: InkWell(
                onTap: loading ? null : onPressed,
                splashColor: Colors.white24,
                child: Stack(
                  fit: StackFit.expand,
                  children: [
                    // The gloss on the upper half.
                    const Align(
                      alignment: Alignment.topCenter,
                      child: FractionallySizedBox(
                        heightFactor: 0.5,
                        widthFactor: 1,
                        child: DecoratedBox(
                          decoration: BoxDecoration(
                            gradient: LinearGradient(
                              begin: Alignment.topCenter,
                              end: Alignment.bottomCenter,
                              colors: [Color(0x99FFFFFF), Color(0x00FFFFFF)],
                            ),
                          ),
                        ),
                      ),
                    ),
                    // The lightning sheen.
                    AnimatedBuilder(
                      animation: shine,
                      builder: (context, _) {
                        final t = Curves.easeInOut.transform((shine.value * 1.6).clamp(0.0, 1.0));
                        return FractionalTranslation(
                          translation: Offset(-1.2 + 2.4 * t, 0),
                          child: Transform(
                            transform: Matrix4.skewX(-0.45),
                            alignment: Alignment.center,
                            child: const FractionallySizedBox(
                              widthFactor: 0.32,
                              child: DecoratedBox(
                                decoration: BoxDecoration(
                                  gradient: LinearGradient(
                                    colors: [Color(0x00FFFFFF), Color(0xCCFFFFFF), Color(0x00FFFFFF)],
                                  ),
                                ),
                              ),
                            ),
                          ),
                        );
                      },
                    ),
                    Center(
                      child: loading
                          ? const SizedBox.square(
                              dimension: 24,
                              child: CircularProgressIndicator(strokeWidth: 2.6, color: Color(0xFF2A1A00)),
                            )
                          : Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                const Icon(Symbols.bolt_rounded, fill: 1, size: 24, color: Color(0xFF2A1A00)),
                                const SizedBox(width: Space.s2),
                                Text(
                                  WelcomeBonusText.claim,
                                  style: AppType.titleL.copyWith(
                                    color: const Color(0xFF2A1A00),
                                    fontWeight: FontWeight.w800,
                                    letterSpacing: 0.6,
                                  ),
                                ),
                              ],
                            ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
