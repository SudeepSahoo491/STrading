/// The Super Admin look: the approved brand colours (D-088) applied to a restrained operations
/// console. Light by default, with tabular figures for numbers.
library;

import 'package:flutter/material.dart';

abstract final class Palette {
  static const Color cyprus = Color(0xFF004741);
  static const Color cyprusDeep = Color(0xFF00332F);
  static const Color cyprusTint = Color(0xFFE3EFED);
  static const Color sand = Color(0xFFF6F4EE);
  static const Color surface = Color(0xFFFFFFFF);
  static const Color line = Color(0xFFE4E1D8);
  static const Color ink = Color(0xFF171717);
  static const Color muted = Color(0xFF5C5F5E);
  static const Color success = Color(0xFF17694F);
  static const Color successTint = Color(0xFFDDF1E8);
  static const Color warning = Color(0xFF8A5A00);
  static const Color warningTint = Color(0xFFFBEFD5);
  static const Color danger = Color(0xFFA5213B);
  static const Color dangerTint = Color(0xFFFBE4E8);
  static const Color info = Color(0xFF1F5C99);
  static const Color infoTint = Color(0xFFE1ECF7);
  static const Color neutralTint = Color(0xFFEFEDE6);
}

abstract final class Space {
  static const double xs = 4;
  static const double sm = 8;
  static const double md = 12;
  static const double lg = 16;
  static const double xl = 24;
}

const BorderRadius radius = BorderRadius.all(Radius.circular(10));

ThemeData adminTheme() {
  final scheme = ColorScheme.fromSeed(
    seedColor: Palette.cyprus,
    primary: Palette.cyprus,
    onPrimary: Colors.white,
    surface: Palette.surface,
    error: Palette.danger,
  );
  const text = TextTheme(
    headlineSmall: TextStyle(fontSize: 22, fontWeight: FontWeight.w700, color: Palette.ink),
    titleLarge: TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: Palette.ink),
    titleMedium: TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: Palette.ink),
    titleSmall: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: Palette.ink),
    bodyMedium: TextStyle(fontSize: 14, color: Palette.ink, height: 1.4),
    bodySmall: TextStyle(fontSize: 12, color: Palette.muted, height: 1.35),
    labelMedium: TextStyle(fontSize: 12, fontWeight: FontWeight.w500, color: Palette.muted),
  );
  return ThemeData(
    useMaterial3: true,
    colorScheme: scheme,
    scaffoldBackgroundColor: Palette.sand,
    fontFamily: 'Inter',
    textTheme: text,
    dividerColor: Palette.line,
    appBarTheme: const AppBarTheme(
      backgroundColor: Palette.surface,
      foregroundColor: Palette.ink,
      elevation: 0,
      scrolledUnderElevation: 0,
      titleTextStyle: TextStyle(
        fontFamily: 'Inter',
        fontSize: 16,
        fontWeight: FontWeight.w700,
        color: Palette.ink,
      ),
      shape: Border(bottom: BorderSide(color: Palette.line)),
    ),
    cardTheme: const CardThemeData(
      color: Palette.surface,
      elevation: 0,
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(
        borderRadius: radius,
        side: BorderSide(color: Palette.line),
      ),
    ),
    inputDecorationTheme: const InputDecorationTheme(
      filled: true,
      fillColor: Palette.surface,
      isDense: true,
      contentPadding: EdgeInsets.symmetric(horizontal: 12, vertical: 12),
      border: OutlineInputBorder(
        borderRadius: radius,
        borderSide: BorderSide(color: Palette.line),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: radius,
        borderSide: BorderSide(color: Palette.line),
      ),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: Palette.cyprus,
        minimumSize: const Size(0, 44),
        shape: const RoundedRectangleBorder(borderRadius: radius),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: Palette.cyprus,
        minimumSize: const Size(0, 44),
        side: const BorderSide(color: Palette.line),
        shape: const RoundedRectangleBorder(borderRadius: radius),
      ),
    ),
    tabBarTheme: const TabBarThemeData(
      labelColor: Palette.cyprus,
      unselectedLabelColor: Palette.muted,
      indicatorColor: Palette.cyprus,
      dividerColor: Palette.line,
      tabAlignment: TabAlignment.start,
    ),
    pageTransitionsTheme: const PageTransitionsTheme(
      builders: {TargetPlatform.android: FadeUpwardsPageTransitionsBuilder()},
    ),
    snackBarTheme: const SnackBarThemeData(behavior: SnackBarBehavior.floating),
  );
}
