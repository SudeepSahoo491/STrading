import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:strading/design/design.dart';

/// Wraps [child] in the Cyprus Clay theme, a scaffold and one [ClayScope].
Widget themed(Widget child, {double textScale = 1, bool disableAnimations = false}) {
  return MaterialApp(
    theme: StradingTheme.light(),
    builder: (context, app) => MediaQuery(
      data: MediaQuery.of(
        context,
      ).copyWith(textScaler: TextScaler.linear(textScale), disableAnimations: disableAnimations),
      child: app!,
    ),
    home: Scaffold(
      body: ClayScope(
        child: SingleChildScrollView(
          child: Padding(padding: const EdgeInsets.all(16), child: child),
        ),
      ),
    ),
  );
}

/// WCAG 2.x relative luminance contrast ratio.
double contrastRatio(Color a, Color b) {
  double channel(double c) => c <= 0.03928 ? c / 12.92 : math.pow((c + 0.055) / 1.055, 2.4).toDouble();
  double luminance(Color c) => 0.2126 * channel(c.r) + 0.7152 * channel(c.g) + 0.0722 * channel(c.b);
  final la = luminance(a);
  final lb = luminance(b);
  final hi = math.max(la, lb);
  final lo = math.min(la, lb);
  return (hi + 0.05) / (lo + 0.05);
}
