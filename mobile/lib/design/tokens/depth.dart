/// Clay depth tokens (design system §6). Light comes from the top; shadows are warm
/// (rgb 60 50 30) so they blend with Sand. Outer-shadow opacity stays at or below
/// 12 % and blur at or below 24 dp; the only coloured shadow is the subtle Cyprus
/// tint under Cyprus fills.
library;

import 'package:flutter/painting.dart';

import 'colors.dart';

/// The five approved depth levels.
enum ClayLevel {
  /// L0: rows, records, pills, banners, timelines, capacity boundaries.
  flat,

  /// L1: cards, stat cards, secondary buttons, the nav bar, floating icon buttons.
  subtle,

  /// L1-inset: inputs, OTP boxes, upload wells, segment tracks.
  inset,

  /// L2: the primary action, the active nav pill, selected controls, hero cards.
  elevated,

  /// L3: sheets, dialogs, menus, snackbars (not clay).
  overlay,
}

abstract final class ClayShadows {
  static const double maxBlur = 24;
  static const double maxNeutralOpacity = 0.12;

  static const Color _warm = Color(0xFF3C321E);

  static Color _warmAt(double opacity) => _warm.withValues(alpha: opacity);

  static final List<BoxShadow> subtle = [
    BoxShadow(color: _warmAt(0.05), offset: const Offset(0, 2), blurRadius: 4),
    BoxShadow(color: _warmAt(0.06), offset: const Offset(0, 6), blurRadius: 14),
  ];

  static final List<BoxShadow> elevated = [
    BoxShadow(color: _warmAt(0.07), offset: const Offset(0, 3), blurRadius: 6),
    BoxShadow(color: _warmAt(0.10), offset: const Offset(0, 12), blurRadius: 24),
  ];

  /// The one permitted coloured shadow: under Cyprus fills.
  static final List<BoxShadow> elevatedOnPrimary = [
    BoxShadow(color: Palette.cyprus.withValues(alpha: 0.18), offset: const Offset(0, 3), blurRadius: 6),
    BoxShadow(color: Palette.cyprus.withValues(alpha: 0.22), offset: const Offset(0, 10), blurRadius: 20),
  ];

  static final List<BoxShadow> overlay = [
    BoxShadow(color: Palette.darkGray.withValues(alpha: 0.12), offset: const Offset(0, -4), blurRadius: 24),
  ];

  /// Pressed: the outer shadow collapses as the surface sinks 1 dp.
  static final List<BoxShadow> pressed = [BoxShadow(color: _warmAt(0.08), offset: const Offset(0, 1), blurRadius: 2)];

  static List<BoxShadow> forLevel(ClayLevel level, {bool onPrimary = false}) {
    switch (level) {
      case ClayLevel.flat:
      case ClayLevel.inset:
        return const [];
      case ClayLevel.subtle:
        return subtle;
      case ClayLevel.elevated:
        return onPrimary ? elevatedOnPrimary : elevated;
      case ClayLevel.overlay:
        return overlay;
    }
  }
}

/// The inner top highlight and bottom shade that make clay feel tactile. Flutter has
/// no inset box shadow, so it is drawn as a thin gradient over the surface
/// (design system §6.5).
Gradient clayHighlight({required bool onPrimary, bool strong = false}) {
  final top = onPrimary ? const Color(0x2EFFFFFF) : Color(strong ? 0xCCFFFFFF : 0xBFFFFFFF);
  final bottom = onPrimary ? const Color(0x40000000) : Color(strong ? 0x0F171717 : 0x0A171717);
  return LinearGradient(
    begin: Alignment.topCenter,
    end: Alignment.bottomCenter,
    colors: [top, const Color(0x00FFFFFF), const Color(0x00FFFFFF), bottom],
    stops: const [0, 0.05, 0.94, 1],
  );
}

/// The recessed look of an inset well.
const Gradient insetShade = LinearGradient(
  begin: Alignment.topCenter,
  end: Alignment.bottomCenter,
  colors: [Color(0x143C321E), Color(0x003C321E)],
  stops: [0, 0.12],
);
