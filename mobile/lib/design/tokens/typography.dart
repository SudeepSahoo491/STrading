/// Inter type scale (C-2; design system §5). Amounts use tabular figures so digits
/// align in lists; IDs also use slashed zero. Sizes are logical pixels scaled by the
/// system text size (dynamic type is never disabled).
library;

import 'package:flutter/material.dart';

abstract final class AppFonts {
  static const String family = 'Inter';
  static const List<String> fallback = ['Roboto', 'sans-serif'];
}

const List<FontFeature> _tabular = [FontFeature.tabularFigures()];
const List<FontFeature> _id = [FontFeature.tabularFigures(), FontFeature.slashedZero()];

TextStyle _style(double size, double height, FontWeight weight, double trackingPercent, {List<FontFeature>? features}) {
  return TextStyle(
    fontFamily: AppFonts.family,
    fontFamilyFallback: AppFonts.fallback,
    fontSize: size,
    height: height / size,
    fontWeight: weight,
    letterSpacing: size * trackingPercent / 100,
    fontFeatures: features,
    leadingDistribution: TextLeadingDistribution.even,
  );
}

/// The 18 approved type tokens. Colours come from the theme, not from here.
abstract final class AppType {
  static final TextStyle display = _style(32, 40, FontWeight.w700, -1.5);
  static final TextStyle headlineL = _style(28, 36, FontWeight.w600, -1);
  static final TextStyle headlineM = _style(24, 32, FontWeight.w600, -0.8);
  static final TextStyle titleL = _style(20, 28, FontWeight.w600, -0.5);
  static final TextStyle titleM = _style(17, 24, FontWeight.w600, -0.2);
  static final TextStyle titleS = _style(15, 20, FontWeight.w600, 0);
  static final TextStyle bodyL = _style(16, 24, FontWeight.w400, 0);
  static final TextStyle bodyM = _style(14, 20, FontWeight.w400, 0.1);
  static final TextStyle bodyS = _style(13, 18, FontWeight.w400, 0.1);
  static final TextStyle labelL = _style(15, 20, FontWeight.w600, 0.1);
  static final TextStyle labelM = _style(13, 16, FontWeight.w500, 0.2);
  static final TextStyle labelS = _style(11, 14, FontWeight.w600, 0.4);
  static final TextStyle caption = _style(12, 16, FontWeight.w400, 0.2);

  /// Only the amount someone actually pays (payment instruction, remaining payment).
  static final TextStyle amountXL = _style(32, 38, FontWeight.w700, -1, features: _tabular);
  static final TextStyle amountL = _style(24, 30, FontWeight.w600, -0.5, features: _tabular);
  static final TextStyle amountM = _style(17, 22, FontWeight.w600, 0, features: _tabular);
  static final TextStyle amountS = _style(14, 20, FontWeight.w500, 0, features: _tabular);

  /// Order IDs, UTR, referral codes, account numbers.
  static final TextStyle monoId = _style(14, 20, FontWeight.w500, 0.5, features: _id);

  static List<TextStyle> get all => [
    display,
    headlineL,
    headlineM,
    titleL,
    titleM,
    titleS,
    bodyL,
    bodyM,
    bodyS,
    labelL,
    labelM,
    labelS,
    caption,
    amountXL,
    amountL,
    amountM,
    amountS,
    monoId,
  ];
}
