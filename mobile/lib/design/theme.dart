/// The Cyprus Clay theme (D-088). Light only for V1 (C-3); every widget reads the
/// semantic [AppColors] extension, so a future dark theme is a token mapping.
library;

import 'package:flutter/material.dart';

import 'tokens/colors.dart';
import 'tokens/spacing.dart';
import 'tokens/typography.dart';

abstract final class StradingTheme {
  static ThemeData light() {
    const colors = AppColors.light;
    const scheme = ColorScheme.light(
      primary: Palette.cyprus,
      onPrimary: Palette.sand,
      primaryContainer: Palette.cyprusContainer,
      onPrimaryContainer: Palette.cyprus,
      secondary: Palette.textSecondary,
      onSecondary: Palette.sandLight,
      // True Pink Deep: the accessible error variant (C-17). True Pink itself is
      // reserved for outlines and indicators and never becomes a scheme role.
      error: Palette.truePinkDeep,
      onError: Color(0xFFFFFFFF),
      errorContainer: Palette.truePinkTint,
      onErrorContainer: Palette.errorOnContainer,
      surface: Palette.sandLight,
      onSurface: Palette.darkGray,
      onSurfaceVariant: Palette.textSecondary,
      surfaceContainerHighest: Palette.sandDeep,
      outline: Palette.borderStrong,
      outlineVariant: Color(0x0F171717),
      scrim: Palette.darkGray,
    );
    final textTheme = TextTheme(
      displayLarge: AppType.display,
      headlineLarge: AppType.headlineL,
      headlineMedium: AppType.headlineM,
      titleLarge: AppType.titleL,
      titleMedium: AppType.titleM,
      titleSmall: AppType.titleS,
      bodyLarge: AppType.bodyL,
      bodyMedium: AppType.bodyM,
      bodySmall: AppType.bodyS,
      labelLarge: AppType.labelL,
      labelMedium: AppType.labelM,
      labelSmall: AppType.labelS,
    ).apply(bodyColor: colors.textPrimary, displayColor: colors.textPrimary);

    return ThemeData(
      useMaterial3: true,
      colorScheme: scheme,
      scaffoldBackgroundColor: colors.background,
      fontFamily: AppFonts.family,
      fontFamilyFallback: AppFonts.fallback,
      textTheme: textTheme,
      extensions: const [colors],
      splashFactory: NoSplash.splashFactory,
      materialTapTargetSize: MaterialTapTargetSize.padded,
      visualDensity: VisualDensity.standard,
      dividerTheme: const DividerThemeData(color: Color(0x0F171717), thickness: 1, space: 1),
      appBarTheme: AppBarTheme(
        backgroundColor: colors.background,
        foregroundColor: colors.textPrimary,
        elevation: 0,
        scrolledUnderElevation: 0,
        titleTextStyle: AppType.titleM.copyWith(color: colors.textPrimary),
      ),
      bottomSheetTheme: BottomSheetThemeData(
        backgroundColor: colors.surface,
        shape: const RoundedRectangleBorder(borderRadius: Radii.sheet),
        showDragHandle: true,
      ),
      dialogTheme: DialogThemeData(
        backgroundColor: colors.surface,
        shape: const RoundedRectangleBorder(borderRadius: BorderRadius.all(Radius.circular(Radii.xl))),
        titleTextStyle: AppType.titleL.copyWith(color: colors.textPrimary),
      ),
      snackBarTheme: SnackBarThemeData(
        backgroundColor: colors.badgeBackground,
        contentTextStyle: AppType.bodyM.copyWith(color: Palette.sand),
        actionTextColor: colors.accent,
        behavior: SnackBarBehavior.floating,
        shape: const RoundedRectangleBorder(borderRadius: Radii.button),
      ),
      pageTransitionsTheme: const PageTransitionsTheme(
        builders: {TargetPlatform.android: FadeForwardsPageTransitionsBuilder()},
      ),
    );
  }
}
