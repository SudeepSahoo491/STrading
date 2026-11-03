/// Motion tokens (design system §12). Motion is quick and quiet: no bounce, no
/// overshoot, no counting-up amounts. Reduced motion keeps every state change and
/// removes the animation.
library;

import 'package:flutter/widgets.dart';

abstract final class AppMotion {
  static const Duration pressIn = Duration(milliseconds: 90);
  static const Duration pressOut = Duration(milliseconds: 160);
  static const Duration fast = Duration(milliseconds: 120);
  static const Duration standard = Duration(milliseconds: 220);
  static const Duration page = Duration(milliseconds: 300);

  /// Skeletons appear only after this delay so fast responses never flash.
  static const Duration skeletonDelay = Duration(milliseconds: 300);

  static const Curve standardCurve = Cubic(0.2, 0, 0, 1);
  static const Curve decelerate = Cubic(0, 0, 0, 1);
  static const Curve accelerate = Cubic(0.3, 0, 1, 1);

  /// True when the system asks for reduced motion.
  static bool reduced(BuildContext context) => MediaQuery.maybeDisableAnimationsOf(context) ?? false;

  /// The duration to use: zero under reduced motion.
  static Duration of(BuildContext context, Duration duration) => reduced(context) ? Duration.zero : duration;
}
