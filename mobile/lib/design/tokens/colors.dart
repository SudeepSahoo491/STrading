/// Cyprus Clay colour tokens (owner, D-088; docs/design/P11_UI_DESIGN_SYSTEM.md §3).
///
/// The raw palette is private to this file. Widgets use the semantic [AppColors]
/// extension (`AppColors.of(context)`), never hex values, so a colour keeps one
/// meaning everywhere and a future dark theme is a token mapping, not a redesign.
library;

import 'package:flutter/material.dart';

/// The owner's palette, exactly as approved. Tiers decide where a colour may appear.
abstract final class Palette {
  // BRAND
  static const Color cyprus = Color(0xFF004741);
  static const Color sand = Color(0xFFF0EDE4);
  static const Color sandLight = Color(0xFFF8F6F0);
  static const Color sandDeep = Color(0xFFE5E1D5);
  static const Color darkGray = Color(0xFF171717);

  // ACCENT
  static const Color charcoalViolet = Color(0xFF3C1A47);
  static const Color creditTint = Color(0xFFECE3EF);
  static const Color tiffany = Color(0xFF21F1A8);
  static const Color verifiedTint = Color(0xFFC8F7E5);

  // SEMANTIC (True Pink is semantic only, never a brand colour)
  static const Color turmeric = Color(0xFFFFBE0B);
  static const Color turmericDeep = Color(0xFF7A5200);
  static const Color truePink = Color(0xFFFD1843);
  static const Color truePinkDeep = Color(0xFFB80D33);
  static const Color truePinkTint = Color(0xFFFFE1E7);
  static const Color info = Color(0xFF2B5C8A);
  static const Color frozen = Color(0xFF3E5873);

  // Derived neutrals and containers (design system §3.3, §3.5); all contrast-checked.
  static const Color cyprusPressed = Color(0xFF00332F);
  static const Color cyprusContainer = Color(0xFFD3E6E1);
  static const Color textSecondary = Color(0xFF57534B);
  static const Color textTertiary = Color(0xFF67625A);
  static const Color textDisabled = Color(0xFFA39E92);
  static const Color borderStrong = Color(0xFF858072);
  static const Color limitInk = Color(0xFF4A463F);
  static const Color warningContainer = Color(0xFFFFF0C2);
  static const Color warningOnContainer = Color(0xFF4D3300);
  static const Color errorOnContainer = Color(0xFF6E0A20);
  static const Color infoContainer = Color(0xFFDFE8F1);
  static const Color infoOnContainer = Color(0xFF12324F);
  static const Color frozenContainer = Color(0xFFE1E6EC);
  static const Color frozenOnContainer = Color(0xFF1F3247);
  static const Color neutralContainer = Color(0xFFE4E0D6);
  static const Color creditOnContainer = Color(0xFF3C1A47);
  static const Color viewerSurface = Color(0xFF232323);
  static const Color viewerText = Color(0xFFEDEAE2);
  static const Color viewerTextSecondary = Color(0xFFA8A397);

  // Behaviour meter (owner D-124): green when healthy, light orange around 6, glossy red at 4.
  static const Color meterGreen = Color(0xFF11A36F);
  static const Color meterAmber = Color(0xFFFFB04D);
  static const Color meterOrange = Color(0xFFFF7426);
  static const Color meterRed = truePink;
}

/// The behaviour meter's colour for the server's points (owner D-124): green from 7.0, a
/// blend through light orange at 6.0 and deep orange at 5.0, and red at the 4.0 floor. It is
/// display only: the server alone decides points and restriction.
abstract final class MeterColors {
  static const List<(double, Color)> stops = [
    (4.0, Palette.meterRed),
    (5.0, Palette.meterOrange),
    (6.0, Palette.meterAmber),
    (7.0, Palette.meterGreen),
  ];

  static Color forPoints(double points) {
    if (points <= stops.first.$1) return stops.first.$2;
    for (var i = 1; i < stops.length; i++) {
      final (high, highColor) = stops[i];
      if (points <= high) {
        final (low, lowColor) = stops[i - 1];
        return Color.lerp(lowColor, highColor, (points - low) / (high - low))!;
      }
    }
    return stops.last.$2;
  }
}

/// One status family: a foreground for text and icons, a container and the text
/// colour used on that container (design system §3.5).
@immutable
class StatusColors {
  const StatusColors({required this.foreground, required this.container, required this.onContainer});

  final Color foreground;
  final Color container;
  final Color onContainer;
}

/// The families every status pill, banner and timeline node maps to (§3.5, §3.6).
enum StatusFamily { verified, info, warning, error, restricted, frozen, neutral }

/// Semantic colour tokens for the light theme (C-3: light for V1, dark-ready tokens).
@immutable
class AppColors extends ThemeExtension<AppColors> {
  const AppColors({
    required this.background,
    required this.surface,
    required this.surfaceInset,
    required this.hairline,
    required this.borderStrong,
    required this.textPrimary,
    required this.textSecondary,
    required this.textTertiary,
    required this.textDisabled,
    required this.primary,
    required this.primaryPressed,
    required this.onPrimary,
    required this.primaryContainer,
    required this.accent,
    required this.focusRing,
    required this.errorText,
    required this.errorOutline,
    required this.warningText,
    required this.warningMarker,
    required this.money,
    required this.credit,
    required this.creditContainer,
    required this.limitInk,
    required this.badgeBackground,
    required this.badgeText,
    required this.scrim,
    required this.viewerBackground,
    required this.viewerSurface,
    required this.viewerText,
    required this.viewerTextSecondary,
    required this.viewerAccent,
    required this.statusFamilies,
  });

  /// The approved light theme.
  static const AppColors light = AppColors(
    background: Palette.sand,
    surface: Palette.sandLight,
    surfaceInset: Palette.sandDeep,
    hairline: Color(0x0F171717), // Dark Gray at 6 %
    borderStrong: Palette.borderStrong,
    textPrimary: Palette.darkGray,
    textSecondary: Palette.textSecondary,
    textTertiary: Palette.textTertiary,
    textDisabled: Palette.textDisabled,
    primary: Palette.cyprus,
    primaryPressed: Palette.cyprusPressed,
    onPrimary: Palette.sand,
    primaryContainer: Palette.cyprusContainer,
    accent: Palette.tiffany,
    focusRing: Palette.cyprus,
    errorText: Palette.truePinkDeep,
    errorOutline: Palette.truePink,
    warningText: Palette.turmericDeep,
    warningMarker: Palette.turmeric,
    money: Palette.darkGray,
    credit: Palette.charcoalViolet,
    creditContainer: Palette.creditTint,
    limitInk: Palette.limitInk,
    badgeBackground: Palette.darkGray,
    badgeText: Palette.tiffany,
    scrim: Color(0x7A171717), // Dark Gray at 48 %
    viewerBackground: Palette.darkGray,
    viewerSurface: Palette.viewerSurface,
    viewerText: Palette.viewerText,
    viewerTextSecondary: Palette.viewerTextSecondary,
    viewerAccent: Palette.tiffany,
    statusFamilies: {
      StatusFamily.verified: StatusColors(
        foreground: Palette.cyprus,
        container: Palette.verifiedTint,
        onContainer: Palette.cyprus,
      ),
      StatusFamily.info: StatusColors(
        foreground: Palette.info,
        container: Palette.infoContainer,
        onContainer: Palette.infoOnContainer,
      ),
      StatusFamily.warning: StatusColors(
        foreground: Palette.turmericDeep,
        container: Palette.warningContainer,
        onContainer: Palette.warningOnContainer,
      ),
      StatusFamily.error: StatusColors(
        foreground: Palette.truePinkDeep,
        container: Palette.truePinkTint,
        onContainer: Palette.errorOnContainer,
      ),
      StatusFamily.restricted: StatusColors(
        foreground: Palette.truePinkDeep,
        container: Palette.truePinkTint,
        onContainer: Palette.errorOnContainer,
      ),
      StatusFamily.frozen: StatusColors(
        foreground: Palette.frozen,
        container: Palette.frozenContainer,
        onContainer: Palette.frozenOnContainer,
      ),
      StatusFamily.neutral: StatusColors(
        foreground: Palette.textSecondary,
        container: Palette.neutralContainer,
        onContainer: Palette.textSecondary,
      ),
    },
  );

  final Color background;
  final Color surface;
  final Color surfaceInset;
  final Color hairline;
  final Color borderStrong;
  final Color textPrimary;
  final Color textSecondary;
  final Color textTertiary;
  final Color textDisabled;
  final Color primary;
  final Color primaryPressed;
  final Color onPrimary;
  final Color primaryContainer;

  /// Tiffany: only on Cyprus, Dark Gray or Charcoal Violet surfaces.
  final Color accent;
  final Color focusRing;

  /// True Pink Deep: error text, icons inside containers, destructive fills.
  final Color errorText;

  /// True Pink: 2 dp error outlines and small indicators only.
  final Color errorOutline;
  final Color warningText;
  final Color warningMarker;

  /// Real money: neutral Dark Gray, never tinted.
  final Color money;

  /// Platform credit (Purchase Reward, referral commission): Charcoal Violet.
  final Color credit;
  final Color creditContainer;

  /// Remaining selling capacity: a dashed boundary in this ink, never filled.
  final Color limitInk;
  final Color badgeBackground;
  final Color badgeText;
  final Color scrim;
  final Color viewerBackground;
  final Color viewerSurface;
  final Color viewerText;
  final Color viewerTextSecondary;
  final Color viewerAccent;
  final Map<StatusFamily, StatusColors> statusFamilies;

  StatusColors status(StatusFamily family) => statusFamilies[family]!;

  static AppColors of(BuildContext context) => Theme.of(context).extension<AppColors>() ?? light;

  @override
  AppColors copyWith() => this;

  @override
  AppColors lerp(covariant AppColors? other, double t) => t < 0.5 ? this : (other ?? this);
}
