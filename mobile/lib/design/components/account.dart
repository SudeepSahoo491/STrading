/// TEAM and MY components (design system §10.2, §17; state spec §3, §10): the avatar
/// tile, the behaviour meter, the referral milestone box and the star rating input.
///
/// Every number they show is the server's display string; the meter and the milestone
/// progress only draw the server's own values (points, completed and required counts)
/// and never decide a state. Milestone credits are capacity credits: a flat dashed
/// boundary with the ceiling glyph, never a balance and never tactile (design system §4).
library;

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

/// Behaviour points (state spec §3): ten segments filled to the server's points, the
/// 4.0 floor marked, and the server's display ("8.0 / 10"). Cyprus fill; the restricted
/// colour only when the server reports `restricted`. No other colour thresholds.
class StBehaviourMeter extends StatelessWidget {
  const StBehaviourMeter({required this.display, required this.points, required this.restricted, super.key});

  /// The server's display, for example "8.0 / 10".
  final String display;

  /// The server's points, used only to draw the segments; null hides them.
  final double? points;
  final bool restricted;

  static const double floor = 4;
  static const int segments = 10;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final fill = restricted ? colors.status(StatusFamily.restricted).foreground : colors.primary;
    final value = points;
    return Semantics(
      container: true,
      label: 'Behaviour points, $display${restricted ? ', restricted' : ''}',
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
              Text(display, style: AppType.amountM.copyWith(color: colors.textPrimary)),
            ],
          ),
          if (value != null) ...[
            const SizedBox(height: Space.s2),
            LayoutBuilder(
              builder: (context, constraints) {
                const gap = 3.0;
                final width = (constraints.maxWidth - gap * (segments - 1)) / segments;
                return Stack(
                  clipBehavior: Clip.none,
                  children: [
                    Row(
                      children: [
                        for (var i = 0; i < segments; i++) ...[
                          if (i > 0) const SizedBox(width: gap),
                          _Segment(width: width, fraction: (value - i).clamp(0.0, 1.0), fill: fill),
                        ],
                      ],
                    ),
                    // The floor marker: a 2 dp tick after the fourth segment.
                    Positioned(
                      left: (width + gap) * floor - gap / 2 - 1,
                      top: -3,
                      bottom: -3,
                      child: Container(width: 2, color: colors.textPrimary),
                    ),
                  ],
                );
              },
            ),
            const SizedBox(height: Space.s1),
            Text('Floor 4.0', style: AppType.caption.copyWith(color: colors.textTertiary)),
          ],
        ],
      ),
    );
  }
}

class _Segment extends StatelessWidget {
  const _Segment({required this.width, required this.fraction, required this.fill});

  final double width;
  final double fraction;
  final Color fill;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Container(
      width: width,
      height: 8,
      decoration: BoxDecoration(color: colors.surfaceInset, borderRadius: BorderRadius.circular(4)),
      clipBehavior: Clip.antiAlias,
      alignment: Alignment.centerLeft,
      child: FractionallySizedBox(
        widthFactor: fraction,
        heightFactor: 1,
        child: ColoredBox(color: fill),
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

  static const String label = 'Listing capacity credit: not cash, not withdrawable, not usable at checkout.';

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
          const SizedBox(height: Space.s2),
          // Its own node, read after the box (found on the device: the three labels merged
          // into one node spanning all boxes, D-098).
          Semantics(
            container: true,
            child: Text(label, style: AppType.caption.copyWith(color: colors.textTertiary)),
          ),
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
