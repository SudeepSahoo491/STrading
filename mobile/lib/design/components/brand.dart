/// The typographic wordmark (design system §2; a placeholder until the brand stage,
/// C-5): Inter Bold "ST" and Inter Medium "rading", tracking −1 %, Cyprus on Sand.
/// It appears above the headline on the phone-entry screen only.
library;

import 'package:flutter/material.dart';

import '../tokens/colors.dart';
import '../tokens/typography.dart';

/// The official logo (the owner's app_icon.png), the same size and place as the native launch
/// screen, so the hand-over from Android to Flutter does not jump.
class StBrandLogo extends StatelessWidget {
  const StBrandLogo({this.lift = 1, super.key});

  static const String asset = 'assets/brand/logo.png';
  static const double side = 150;

  /// 0 to 1: how far the soft clay shadow has risen.
  final double lift;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return DecoratedBox(
      decoration: BoxDecoration(
        borderRadius: const BorderRadius.all(Radius.circular(side * 0.22)),
        boxShadow: [
          BoxShadow(
            color: colors.textPrimary.withValues(alpha: 0.10 * lift),
            blurRadius: 32,
            offset: Offset(0, 12 * lift),
          ),
        ],
      ),
      child: Image.asset(
        asset,
        width: side,
        height: side,
        gaplessPlayback: true,
        excludeFromSemantics: true,
        errorBuilder: (_, _, _) => const Center(child: StWordmark(size: 32)),
      ),
    );
  }
}

class StWordmark extends StatelessWidget {
  const StWordmark({this.size = 24, this.onPrimary = false, super.key});

  final double size;

  /// Sand on Cyprus (the splash); otherwise Cyprus on Sand.
  final bool onPrimary;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final base = AppType.titleL.copyWith(
      fontSize: size,
      height: 1.2,
      letterSpacing: size * -0.01,
      color: onPrimary ? colors.onPrimary : colors.primary,
    );
    return Semantics(
      label: 'STrading',
      excludeSemantics: true,
      child: Text.rich(
        TextSpan(
          children: [
            TextSpan(
              text: 'ST',
              style: base.copyWith(fontWeight: FontWeight.w700),
            ),
            TextSpan(
              text: 'rading',
              style: base.copyWith(fontWeight: FontWeight.w500),
            ),
          ],
        ),
      ),
    );
  }
}
