/// Spacing, radius and size tokens (design system §7, §16). Every dimension is a
/// multiple of the 4 dp base; nothing else is allowed.
library;

import 'package:flutter/widgets.dart';

abstract final class Space {
  static const double base = 4;
  static const double s1 = 4;
  static const double s2 = 8;
  static const double s3 = 12;
  static const double s4 = 16;
  static const double s5 = 20;
  static const double s6 = 24;
  static const double s8 = 32;
  static const double s10 = 40;
  static const double s12 = 48;
  static const double s16 = 64;

  static const List<double> scale = [s1, s2, s3, s4, s5, s6, s8, s10, s12, s16];

  /// Page margin: 16 dp on compact widths, 24 dp from 600 dp.
  static double pageMargin(double width) => width >= 600 ? s6 : s4;
}

abstract final class Radii {
  static const double xs = 6;
  static const double sm = 10;
  static const double md = 16;
  static const double lg = 22;
  static const double xl = 28;
  static const double full = 999;

  static const List<double> scale = [xs, sm, md, lg, xl, full];

  static const BorderRadius button = BorderRadius.all(Radius.circular(md));
  static const BorderRadius input = BorderRadius.all(Radius.circular(md));
  static const BorderRadius card = BorderRadius.all(Radius.circular(lg));
  static const BorderRadius sheet = BorderRadius.vertical(top: Radius.circular(xl));
  static const BorderRadius pill = BorderRadius.all(Radius.circular(full));
}

abstract final class Sizes {
  static const double touch = 48;
  static const double icon = 24;
  static const double iconSm = 20;
  static const double iconXs = 16;
  static const double iconTile = 40;
  static const double button = 48;
  static const double buttonLarge = 52;
  static const double field = 56;
  static const double chip = 36;
  static const double pill = 24;
  static const double navBar = 72;
  static const double topBarRoot = 64;
  static const double topBar = 56;
  static const double floatingIcon = 40;
  static const double illustration = 120;
}

/// Width classes for the adaptive rules (design system §14).
enum WidthClass { compact, medium, expanded }

WidthClass widthClassOf(double width) {
  if (width >= 840) return WidthClass.expanded;
  if (width >= 600) return WidthClass.medium;
  return WidthClass.compact;
}
