import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/design/design.dart';

void main() {
  group('palette (D-088, frozen)', () {
    test('owner colours are exactly the approved hex values', () {
      final expected = <Color, int>{
        Palette.cyprus: 0xFF004741,
        Palette.sand: 0xFFF0EDE4,
        Palette.sandLight: 0xFFF8F6F0,
        Palette.sandDeep: 0xFFE5E1D5,
        Palette.darkGray: 0xFF171717,
        Palette.charcoalViolet: 0xFF3C1A47,
        Palette.creditTint: 0xFFECE3EF,
        Palette.tiffany: 0xFF21F1A8,
        Palette.verifiedTint: 0xFFC8F7E5,
        Palette.turmeric: 0xFFFFBE0B,
        Palette.turmericDeep: 0xFF7A5200,
        Palette.truePink: 0xFFFD1843,
        Palette.truePinkDeep: 0xFFB80D33,
        Palette.truePinkTint: 0xFFFFE1E7,
        Palette.info: 0xFF2B5C8A,
        Palette.frozen: 0xFF3E5873,
      };
      expected.forEach((color, argb) => expect(color.toARGB32(), argb));
    });

    test('semantic tokens map to the approved tiers', () {
      const c = AppColors.light;
      expect(c.primary, Palette.cyprus);
      expect(c.background, Palette.sand);
      expect(c.surface, Palette.sandLight);
      expect(c.surfaceInset, Palette.sandDeep);
      expect(c.textPrimary, Palette.darkGray);
      expect(c.money, Palette.darkGray);
      expect(c.credit, Palette.charcoalViolet);
      expect(c.creditContainer, Palette.creditTint);
      expect(c.accent, Palette.tiffany);
      expect(c.errorText, Palette.truePinkDeep);
      expect(c.errorOutline, Palette.truePink);
      expect(c.warningText, Palette.turmericDeep);
      expect(c.status(StatusFamily.verified).container, Palette.verifiedTint);
      expect(c.status(StatusFamily.verified).onContainer, Palette.cyprus);
      expect(c.status(StatusFamily.restricted).container, Palette.truePinkTint);
      expect(c.status(StatusFamily.info).foreground, Palette.info);
      expect(c.status(StatusFamily.frozen).foreground, Palette.frozen);
      expect(c.statusFamilies.keys.toSet(), StatusFamily.values.toSet());
    });

    test('True Pink is never a brand role in the theme', () {
      final scheme = StradingTheme.light().colorScheme;
      final brandRoles = [scheme.primary, scheme.secondary, scheme.surface, scheme.onSurface, scheme.primaryContainer];
      expect(brandRoles, isNot(contains(Palette.truePink)));
      expect(scheme.primary, Palette.cyprus);
      expect(scheme.error, Palette.truePinkDeep, reason: 'error text uses the accessible variant (C-17)');
      expect(StradingTheme.light().scaffoldBackgroundColor, Palette.sand);
    });

    test('the theme is light only (C-3) and carries the token extension', () {
      final theme = StradingTheme.light();
      expect(theme.brightness, Brightness.light);
      expect(theme.extension<AppColors>(), same(AppColors.light));
    });
  });

  group('typography (C-2)', () {
    test('every style uses Inter', () {
      for (final style in AppType.all) {
        expect(style.fontFamily, 'Inter');
      }
    });

    test('approved sizes, line heights and weights', () {
      void check(TextStyle s, double size, double line, FontWeight weight) {
        expect(s.fontSize, size);
        expect((s.height! * size).roundToDouble(), line);
        expect(s.fontWeight, weight);
      }

      check(AppType.display, 32, 40, FontWeight.w700);
      check(AppType.headlineM, 24, 32, FontWeight.w600);
      check(AppType.titleL, 20, 28, FontWeight.w600);
      check(AppType.bodyL, 16, 24, FontWeight.w400);
      check(AppType.bodyM, 14, 20, FontWeight.w400);
      check(AppType.labelL, 15, 20, FontWeight.w600);
      check(AppType.caption, 12, 16, FontWeight.w400);
      check(AppType.amountXL, 32, 38, FontWeight.w700);
      check(AppType.amountL, 24, 30, FontWeight.w600);
      check(AppType.amountM, 17, 22, FontWeight.w600);
    });

    test('amounts and IDs use tabular figures; IDs use slashed zero', () {
      for (final style in [AppType.amountXL, AppType.amountL, AppType.amountM, AppType.amountS, AppType.monoId]) {
        expect(style.fontFeatures, contains(const FontFeature.tabularFigures()));
      }
      expect(AppType.monoId.fontFeatures, contains(const FontFeature.slashedZero()));
      expect(AppType.bodyM.fontFeatures, isNull);
    });

    test('the bundled Inter fonts and licence exist', () {
      for (final weight in ['Regular', 'Medium', 'SemiBold', 'Bold']) {
        expect(File('assets/fonts/inter/Inter-$weight.ttf').existsSync(), isTrue);
      }
      expect(File('assets/licenses/Inter-OFL.txt').readAsStringSync(), contains('SIL Open Font License'));
    });
  });

  group('spacing, radius, motion', () {
    test('every spacing step is a multiple of 4 dp', () {
      for (final step in Space.scale) {
        expect(step % Space.base, 0);
      }
      expect(Space.pageMargin(360), 16);
      expect(Space.pageMargin(700), 24);
    });

    test('radius scale is 6 / 10 / 16 / 22 / 28 / full', () {
      expect(Radii.scale, [6, 10, 16, 22, 28, 999]);
    });

    test('touch targets are at least 48 dp', () {
      expect(Sizes.touch, greaterThanOrEqualTo(48));
      expect(Sizes.button, greaterThanOrEqualTo(48));
    });

    test('motion durations are the frozen values', () {
      expect(AppMotion.pressIn, const Duration(milliseconds: 90));
      expect(AppMotion.pressOut, const Duration(milliseconds: 160));
      expect(AppMotion.fast, const Duration(milliseconds: 120));
      expect(AppMotion.page, const Duration(milliseconds: 300));
    });

    test('width classes follow the adaptive rules', () {
      expect(widthClassOf(390), WidthClass.compact);
      expect(widthClassOf(700), WidthClass.medium);
      expect(widthClassOf(900), WidthClass.expanded);
    });
  });

  group('clay shadows are controlled', () {
    test('neutral shadows stay at or below 12 % opacity and 24 dp blur', () {
      final neutral = [...ClayShadows.subtle, ...ClayShadows.elevated, ...ClayShadows.overlay, ...ClayShadows.pressed];
      for (final shadow in neutral) {
        expect(shadow.color.a, lessThanOrEqualTo(ClayShadows.maxNeutralOpacity + 0.001));
        expect(shadow.blurRadius, lessThanOrEqualTo(ClayShadows.maxBlur));
      }
    });

    test('the only coloured shadow is the Cyprus tint under Cyprus fills', () {
      for (final shadow in ClayShadows.elevatedOnPrimary) {
        expect(shadow.color.withValues(alpha: 1).toARGB32(), Palette.cyprus.toARGB32());
        expect(shadow.blurRadius, lessThanOrEqualTo(ClayShadows.maxBlur));
      }
      expect(ClayShadows.forLevel(ClayLevel.flat), isEmpty);
      expect(ClayShadows.forLevel(ClayLevel.inset), isEmpty);
    });
  });

  group('the clay highlight stays a thin band', () {
    test('cards up to 200 dp keep the proportional bands', () {
      expect(ClayBands.stopsFor(160), [0, 0.05, 0.94, 1]);
      expect(ClayBands.stopsFor(200), [0, 0.05, 0.94, 1]);
      expect(ClayBands.stopsFor(240)[1], 0.05);
    });

    test('a tall surface never gets a band deeper than 12 dp', () {
      final stops = ClayBands.stopsFor(4000);
      expect(stops[1] * 4000, closeTo(ClayBands.maxBand, 1e-9));
      expect((1 - stops[2]) * 4000, closeTo(ClayBands.maxBand, 1e-9));
    });

    test('the highlight keeps its bands while a press fades it', () {
      final highlight = clayHighlight(onPrimary: false);
      expect(highlight, isA<ClayBands>());
      expect(highlight.scale(0.5), isA<ClayBands>());
    });
  });
}
