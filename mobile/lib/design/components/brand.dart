/// The typographic wordmark (design system §2; a placeholder until the brand stage,
/// C-5): Inter Bold "ST" and Inter Medium "rading", tracking −1 %, Cyprus on Sand.
/// It appears above the headline on the phone-entry screen only.
library;

import 'package:flutter/material.dart';

import '../tokens/colors.dart';
import '../tokens/typography.dart';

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
