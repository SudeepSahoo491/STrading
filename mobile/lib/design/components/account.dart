/// TEAM and MY components (design system §10.2, §17; state spec §3, §10): the avatar
/// tile, the behaviour meter, the referral milestone box and the star rating input.
///
/// Every number they show is the server's display string; the meter and the milestone
/// progress only draw the server's own values (points, completed and required counts)
/// and never decide a state. Milestone credits are capacity credits: a flat dashed
/// boundary with the ceiling glyph, never a balance and never tactile (design system §4).
library;

import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../clay/clay_surface.dart';
import '../tokens/colors.dart';
import '../tokens/depth.dart';
import '../tokens/spacing.dart';
import '../tokens/typography.dart';
import 'buttons.dart';
import 'glyphs.dart';
import 'payment.dart';

/// A 48 dp identity tile with the username's first letter (no photo exists in V1).
class StAvatarTile extends StatelessWidget {
  const StAvatarTile({required this.username, super.key});

  final String username;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final initial = username.isEmpty ? '?' : username.characters.first.toUpperCase();
    return ExcludeSemantics(
      child: Container(
        width: Sizes.touch,
        height: Sizes.touch,
        decoration: BoxDecoration(color: colors.primaryContainer, borderRadius: BorderRadius.circular(Radii.md)),
        alignment: Alignment.center,
        child: Text(initial, style: AppType.titleL.copyWith(color: colors.primary)),
      ),
    );
  }
}

/// Behaviour points (state spec §3; owner D-124): ten glossy segments filled to the
/// server's points, the 4.0 floor marked with "4.0" under its tick, and the server's
/// display ("8.0 / 10").
///
/// The colour follows the points ([MeterColors]): green when healthy, turning light orange
/// around 6.0 and glossy red at the 4.0 floor (always red while the server reports
/// `restricted`). A change animates: the fill slides to the new value while the colour
/// shifts with it, and a recovery (+0.1 or more) lights the newly filled part with a short
/// green glow, so every restored step is visible. Reduced motion shows the new state at once.
/// The meter draws only the server's values and never decides a state.
class StBehaviourMeter extends StatefulWidget {
  const StBehaviourMeter({required this.display, required this.points, required this.restricted, super.key});

  /// The server's display, for example "8.0 / 10".
  final String display;

  /// The server's points, used only to draw the segments; null hides them.
  final double? points;
  final bool restricted;

  static const double floor = 4;
  static const int segments = 10;
  static const String floorLabel = '4.0';
  static const Duration fillDuration = Duration(milliseconds: 900);
  static const Duration glowDuration = Duration(milliseconds: 1400);

  @override
  State<StBehaviourMeter> createState() => _StBehaviourMeterState();
}

class _StBehaviourMeterState extends State<StBehaviourMeter> with SingleTickerProviderStateMixin {
  late final AnimationController _glow;
  double? _glowFrom;
  double? _glowTo;

  @override
  void initState() {
    super.initState();
    // Created here, never lazily: a lazy controller would first be built inside dispose().
    _glow = AnimationController(vsync: this, duration: StBehaviourMeter.glowDuration);
  }

  @override
  void didUpdateWidget(StBehaviourMeter oldWidget) {
    super.didUpdateWidget(oldWidget);
    final before = oldWidget.points;
    final after = widget.points;
    if (before != null && after != null && after > before && !_reducedMotion) {
      _glowFrom = before;
      _glowTo = after;
      _glow.forward(from: 0);
    }
  }

  bool get _reducedMotion => MediaQuery.maybeDisableAnimationsOf(context) ?? false;

  @override
  void dispose() {
    _glow.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final value = widget.points;
    return Semantics(
      container: true,
      label: 'Behaviour points, ${widget.display}${widget.restricted ? ', restricted' : ''}',
      excludeSemantics: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.baseline,
            textBaseline: TextBaseline.alphabetic,
            children: [
              Expanded(
                child: Text('Behaviour points', style: AppType.labelM.copyWith(color: colors.textSecondary)),
              ),
              Text(widget.display, style: AppType.amountM.copyWith(color: colors.textPrimary)),
            ],
          ),
          if (value != null) ...[
            const SizedBox(height: Space.s2),
            TweenAnimationBuilder<double>(
              tween: Tween(end: value.clamp(0.0, StBehaviourMeter.segments.toDouble())),
              duration: _reducedMotion ? Duration.zero : StBehaviourMeter.fillDuration,
              curve: Curves.easeOutCubic,
              builder: (context, shown, _) => _MeterBar(
                points: shown,
                fill: widget.restricted ? Palette.meterRed : MeterColors.forPoints(shown),
                glow: _glow,
                glowFrom: _glowFrom,
                glowTo: _glowTo,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

/// The segmented bar, its floor tick with "4.0" beneath, and the recovery glow.
class _MeterBar extends StatelessWidget {
  const _MeterBar({
    required this.points,
    required this.fill,
    required this.glow,
    required this.glowFrom,
    required this.glowTo,
  });

  final double points;
  final Color fill;
  final Animation<double> glow;
  final double? glowFrom;
  final double? glowTo;

  static const double _gap = 3;
  static const double _height = 10;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return LayoutBuilder(
      builder: (context, constraints) {
        const segments = StBehaviourMeter.segments;
        final width = (constraints.maxWidth - _gap * (segments - 1)) / segments;
        // The x position of a points value on the segmented bar.
        double x(double v) {
          final clamped = v.clamp(0.0, segments.toDouble());
          final whole = clamped.floor().clamp(0, segments - 1);
          return whole * (width + _gap) + (clamped - whole).clamp(0.0, 1.0) * width;
        }

        final tick = (width + _gap) * StBehaviourMeter.floor - _gap / 2;
        final atFloor = points <= StBehaviourMeter.floor + 0.05;
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            Stack(
              clipBehavior: Clip.none,
              children: [
                Row(
                  children: [
                    for (var i = 0; i < segments; i++) ...[
                      if (i > 0) const SizedBox(width: _gap),
                      _Segment(
                        width: width,
                        height: _height,
                        fraction: (points - i).clamp(0.0, 1.0),
                        fill: fill,
                        glowing: atFloor,
                      ),
                    ],
                  ],
                ),
                if (glowFrom != null && glowTo != null)
                  AnimatedBuilder(
                    animation: glow,
                    builder: (context, _) {
                      final t = glow.value;
                      if (t <= 0 || t >= 1) return const SizedBox.shrink();
                      final left = x(glowFrom!);
                      final right = x(glowTo!).clamp(left + 4, constraints.maxWidth);
                      return Positioned(
                        left: left,
                        width: right - left,
                        top: -2,
                        height: _height + 4,
                        child: IgnorePointer(
                          child: Opacity(
                            opacity: math.sin(math.pi * t),
                            child: DecoratedBox(
                              decoration: BoxDecoration(
                                borderRadius: BorderRadius.circular(6),
                                gradient: LinearGradient(
                                  colors: [
                                    Palette.meterGreen.withValues(alpha: 0.15),
                                    Palette.tiffany.withValues(alpha: 0.85),
                                    Palette.meterGreen.withValues(alpha: 0.15),
                                  ],
                                  stops: [0, (0.2 + 0.6 * t).clamp(0.0, 1.0), 1],
                                ),
                                boxShadow: [
                                  BoxShadow(color: Palette.meterGreen.withValues(alpha: 0.45), blurRadius: 10),
                                ],
                              ),
                            ),
                          ),
                        ),
                      );
                    },
                  ),
                // The floor marker: a 2 dp tick after the fourth segment.
                Positioned(
                  left: tick - 1,
                  top: -3,
                  bottom: -3,
                  child: Container(width: 2, color: colors.textPrimary),
                ),
              ],
            ),
            const SizedBox(height: 3),
            // "4.0" centred under the tick (owner D-124: the value only, no word).
            SizedBox(
              height: 16,
              width: constraints.maxWidth,
              child: Stack(
                clipBehavior: Clip.none,
                children: [
                  Positioned(
                    left: tick - 16,
                    width: 32,
                    child: Text(
                      StBehaviourMeter.floorLabel,
                      textAlign: TextAlign.center,
                      style: AppType.caption.copyWith(color: colors.textTertiary),
                    ),
                  ),
                ],
              ),
            ),
          ],
        );
      },
    );
  }
}

/// One glossy segment: the track, and the fill with a light top highlight and a darker
/// base; at the floor the red fill also glows softly.
class _Segment extends StatelessWidget {
  const _Segment({
    required this.width,
    required this.height,
    required this.fraction,
    required this.fill,
    required this.glowing,
  });

  final double width;
  final double height;
  final double fraction;
  final Color fill;
  final bool glowing;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final radius = BorderRadius.circular(height / 2);
    return Container(
      width: width,
      height: height,
      decoration: BoxDecoration(
        color: colors.surfaceInset,
        borderRadius: radius,
        boxShadow: glowing && fraction > 0
            ? [BoxShadow(color: fill.withValues(alpha: 0.45), blurRadius: 8, spreadRadius: 0.5)]
            : null,
      ),
      clipBehavior: Clip.antiAlias,
      alignment: Alignment.centerLeft,
      child: FractionallySizedBox(
        widthFactor: fraction,
        heightFactor: 1,
        child: DecoratedBox(
          decoration: BoxDecoration(
            borderRadius: radius,
            gradient: LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.bottomCenter,
              colors: [Color.lerp(fill, Colors.white, 0.5)!, fill, Color.lerp(fill, Colors.black, 0.18)!],
              stops: const [0, 0.5, 1],
            ),
          ),
        ),
      ),
    );
  }
}

/// The server's milestone state (state spec §10).
enum MilestoneState { locked, claimable, claimed }

/// One referral milestone box (UI_SPEC §9; screen spec §8.3): the server's progress
/// ("32 / 50 referrals with a completed purchase"), the capacity credit on a flat dashed
/// boundary, and the tonal "Claim" (claimable) or "Claimed" with a check. A subtle-clay
/// card; the credit itself is never tactile.
class StMilestoneBox extends StatelessWidget {
  const StMilestoneBox({
    required this.required,
    required this.completed,
    required this.reward,
    required this.state,
    this.onClaim,
    this.claiming = false,
    this.error,
    super.key,
  });

  /// The server's counts.
  final int required;
  final int completed;

  /// The server's display string for the credit.
  final String reward;
  final MilestoneState state;
  final VoidCallback? onClaim;
  final bool claiming;
  final String? error;

  String get progressText => '$completed / $required referrals with a completed purchase';

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final heading = '$required referrals';
    final stateText = switch (state) {
      MilestoneState.locked => progressText,
      MilestoneState.claimable => 'Ready to claim',
      MilestoneState.claimed => 'Claimed',
    };
    return ClaySurface(
      level: ClayLevel.subtle,
      borderRadius: Radii.card,
      padding: const EdgeInsets.all(Space.s4),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: [
          Semantics(
            container: true,
            label: '$heading, $reward listing capacity credit, $stateText',
            excludeSemantics: true,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(heading, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                const SizedBox(height: Space.s2),
                _CapacityCredit(display: reward),
                const SizedBox(height: Space.s3),
                if (state == MilestoneState.locked) ...[
                  StLinearProgress(value: required <= 0 ? 0 : completed / required),
                  const SizedBox(height: Space.s1),
                  Text(progressText, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
                ],
              ],
            ),
          ),
          if (state == MilestoneState.claimable)
            Align(
              alignment: Alignment.centerLeft,
              child: StButton.tonal(
                label: 'Claim',
                semanticLabel: 'Claim $reward for $heading',
                loading: claiming,
                flat: true,
                onPressed: onClaim,
              ),
            ),
          if (state == MilestoneState.claimed)
            Row(
              children: [
                Icon(
                  Symbols.check_circle_rounded,
                  size: Sizes.iconXs,
                  color: colors.status(StatusFamily.verified).foreground,
                ),
                const SizedBox(width: Space.s1),
                Text('Claimed', style: AppType.labelM.copyWith(color: colors.textPrimary)),
              ],
            ),
          if (error != null) ...[
            const SizedBox(height: Space.s2),
            Semantics(
              container: true,
              liveRegion: true,
              child: Text(error!, style: AppType.bodyS.copyWith(color: colors.errorText)),
            ),
          ],
          // The per-box credit line was removed (owner D-124); the server's note stays once.
        ],
      ),
    );
  }
}

/// A capacity credit amount: flat, dashed, ceiling glyph with a flag (design system §4).
class _CapacityCredit extends StatelessWidget {
  const _CapacityCredit({required this.display});

  final String display;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return CustomPaint(
      painter: DashedOutlinePainter(color: colors.borderStrong, radius: Radii.sm),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: Space.s3, vertical: Space.s2),
        child: Row(
          children: [
            CeilingGlyph(color: colors.limitInk),
            const SizedBox(width: 2),
            Icon(Symbols.flag_rounded, size: 14, color: colors.limitInk),
            const SizedBox(width: Space.s2),
            Expanded(
              child: Text(display, style: AppType.amountM.copyWith(color: colors.limitInk)),
            ),
          ],
        ),
      ),
    );
  }
}

/// A flat dashed outline (capacity and capacity credits are boundaries, never surfaces).
class DashedOutlinePainter extends CustomPainter {
  DashedOutlinePainter({required this.color, required this.radius});

  final Color color;
  final double radius;

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.5;
    final path = Path()..addRRect(RRect.fromRectAndRadius(Offset.zero & size, Radius.circular(radius)));
    for (final metric in path.computeMetrics()) {
      var distance = 0.0;
      while (distance < metric.length) {
        canvas.drawPath(metric.extractPath(distance, distance + 5), paint);
        distance += 9;
      }
    }
  }

  @override
  bool shouldRepaint(DashedOutlinePainter oldDelegate) => oldDelegate.color != color || oldDelegate.radius != radius;
}

/// The star rating input (screen spec §8.16): five 48 dp stars, each one target, the
/// chosen one marked selected for TalkBack. Not colour alone: stars fill.
class StStarRatingInput extends StatelessWidget {
  const StStarRatingInput({required this.rating, required this.onChanged, super.key});

  /// 0 while nothing is chosen.
  final int rating;
  final ValueChanged<int>? onChanged;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      container: true,
      label: 'Rating',
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          for (var i = 1; i <= 5; i++)
            Semantics(
              container: true,
              button: true,
              selected: i == rating,
              enabled: onChanged != null,
              label: i == 1 ? '1 star' : '$i stars',
              onTap: onChanged == null ? null : () => onChanged!(i),
              excludeSemantics: true,
              child: SizedBox.square(
                dimension: Sizes.touch,
                child: IconButton(
                  onPressed: onChanged == null ? null : () => onChanged!(i),
                  icon: Icon(
                    Symbols.star_rounded,
                    size: 32,
                    fill: i <= rating ? 1 : 0,
                    color: onChanged == null ? colors.textDisabled : colors.textPrimary,
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}
