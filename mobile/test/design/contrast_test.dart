import 'package:flutter/painting.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/design/design.dart';

import '../helpers.dart';

void main() {
  const c = AppColors.light;
  const text = 4.5;
  const graphic = 3.0;

  void pair(String name, Color fg, Color bg, double minimum) {
    test('$name >= $minimum:1', () {
      expect(contrastRatio(fg, bg), greaterThanOrEqualTo(minimum), reason: name);
    });
  }

  group('text pairs meet 4.5:1', () {
    for (final bg in [c.background, c.surface]) {
      pair('primary text', c.textPrimary, bg, text);
      pair('secondary text', c.textSecondary, bg, text);
      pair('tertiary text', c.textTertiary, bg, text);
      pair('platform credit', c.credit, bg, text);
      pair('error text', c.errorText, bg, text);
      pair('warning text', c.warningText, bg, text);
      pair('primary as text', c.primary, bg, text);
    }
    pair('secondary text on inset', c.textSecondary, c.surfaceInset, text);
    pair('tertiary text on inset', c.textTertiary, c.surfaceInset, text);
    pair('label on primary', c.onPrimary, c.primary, text);
    pair('label on pressed primary', c.onPrimary, c.primaryPressed, text);
    pair('primary on its container', c.primary, c.primaryContainer, text);
    pair('announcement title', c.textPrimary, c.primaryContainer, text);
    pair('announcement body', c.textSecondary, c.primaryContainer, text);
    pair('announcement time', c.textTertiary, c.primaryContainer, text);
    pair('alert title', c.textPrimary, c.surfaceInset, text);
    pair('credit on credit tint', c.credit, c.creditContainer, text);
    pair('badge numerals', c.badgeText, c.badgeBackground, text);
    pair('white on True Pink Deep', const Color(0xFFFFFFFF), c.errorText, text);
    pair('Dark Gray on Turmeric marker', c.textPrimary, c.warningMarker, text);
    pair('limit ink', c.limitInk, c.background, text);
    pair('viewer text', c.viewerText, c.viewerBackground, text);
    pair('viewer secondary text', c.viewerTextSecondary, c.viewerBackground, text);
    for (final family in StatusFamily.values) {
      final s = c.status(family);
      pair('${family.name} on container', s.onContainer, s.container, text);
      pair('${family.name} foreground on background', s.foreground, c.background, text);
    }
  });

  group('non-text pairs meet 3:1', () {
    pair('input outline on sand', c.borderStrong, c.background, graphic);
    pair('input outline on sand light', c.borderStrong, c.surface, graphic);
    pair('focus ring on sand', c.focusRing, c.background, graphic);
    pair('error outline on sand', c.errorOutline, c.background, graphic);
    pair('Tiffany on Cyprus', c.accent, c.primary, graphic);
    pair('Tiffany in the viewer', c.viewerAccent, c.viewerBackground, graphic);
  });

  group('combinations the design forbids really fail', () {
    test('Tiffany, Turmeric and True Pink are not text colours on Sand', () {
      expect(contrastRatio(Palette.tiffany, Palette.sand), lessThan(graphic));
      expect(contrastRatio(Palette.turmeric, Palette.sand), lessThan(graphic));
      expect(contrastRatio(Palette.truePink, Palette.sand), lessThan(text));
      expect(contrastRatio(const Color(0xFFFFFFFF), Palette.truePink), lessThan(text));
    });

    test('credit and money differ little in lightness, so credit needs a glyph (C-21)', () {
      expect(contrastRatio(Palette.charcoalViolet, Palette.darkGray), lessThan(1.5));
    });
  });
}
