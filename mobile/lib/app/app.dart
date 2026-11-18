/// The root widget. Light theme only for V1 (C-3); the system text size is honoured
/// (no clamping), and reduced motion is read from the platform.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../design/design.dart';
import '../features/app_update/app_update.dart';
import '../features/auth/application/auth_route_guard.dart';
import '../features/auth/application/session_controller.dart';
import '../features/owned/application/owned_providers.dart';
import '../features/shared/account_scope.dart';
import 'router.dart';

class StradingApp extends StatelessWidget {
  const StradingApp({required this.router, this.builder, super.key});

  final GoRouter router;

  /// Wraps every screen (the real app: the update prompt, change request #18).
  final TransitionBuilder? builder;

  @override
  Widget build(BuildContext context) {
    return MaterialApp.router(
      title: 'STrading',
      debugShowCheckedModeBanner: false,
      theme: StradingTheme.light(),
      themeMode: ThemeMode.light,
      routerConfig: router,
      builder: builder,
    );
  }
}

Widget _withUpdatePrompt(BuildContext context, Widget? child) => AppUpdateGate(child: child ?? const SizedBox.shrink());

/// The app with session-driven routing: the router is created once and follows the
/// session state through [SessionRouteGuard].
class StradingRoot extends ConsumerStatefulWidget {
  const StradingRoot({super.key});

  @override
  ConsumerState<StradingRoot> createState() => _StradingRootState();
}

class _StradingRootState extends ConsumerState<StradingRoot> {
  late final SessionRouteGuard _guard = SessionRouteGuard(ref);
  late final GoRouter _router = createRouter(guard: _guard);

  /// Listens to the account values derived from the session that feature providers depend on.
  ///
  /// Riverpod pauses a provider once all its listeners are gone or paused (for example while
  /// the offline library or the splash replaces the tabs). A paused provider is only marked
  /// stale when the session changes and is recomputed later, inside the build of the first
  /// widget that watches it; if its value changed, it then invalidates the providers that
  /// depend on it, which schedules a ProviderScope refresh during that build ("setState() or
  /// markNeedsBuild() called during build", seen on the device in Owned Things). Listening
  /// here keeps them current: they change when the session changes, outside any build.
  @override
  void initState() {
    super.initState();
    ref
      ..listenManual(signedInAccountProvider, (_, _) {})
      ..listenManual(accountScopeProvider, (_, _) {})
      ..listenManual(ownedAccountProvider, (_, _) {})
      ..listenManual(ownedLibraryScopeProvider, (_, _) {});
  }

  @override
  void dispose() {
    _router.dispose();
    _guard.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => _OpeningFade(
    child: StradingApp(router: _router, builder: _withUpdatePrompt),
  );
}

/// Fades the opening screen away once the session state leaves [SessionChecking], so the first
/// real screen does not cut in. It only draws the logo over the app for a moment, ignores
/// touches, is hidden from screen readers, and is skipped when the phone reduces motion.
class _OpeningFade extends ConsumerStatefulWidget {
  const _OpeningFade({required this.child});

  final Widget child;

  @override
  ConsumerState<_OpeningFade> createState() => _OpeningFadeState();
}

class _OpeningFadeState extends ConsumerState<_OpeningFade> with SingleTickerProviderStateMixin {
  late final AnimationController _fade = AnimationController(vsync: this, duration: const Duration(milliseconds: 280));
  bool _showing = false;

  @override
  void initState() {
    super.initState();
    ref.listenManual(sessionControllerProvider, (previous, next) {
      if (previous is SessionChecking && next is! SessionChecking) unawaited(_start());
    });
  }

  Future<void> _start() async {
    if (MediaQueryData.fromView(View.of(context)).disableAnimations) return;
    setState(() => _showing = true);
    await _fade.forward();
    if (mounted) setState(() => _showing = false);
  }

  @override
  void dispose() {
    _fade.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Stack(
      textDirection: TextDirection.ltr,
      fit: StackFit.expand,
      children: [
        widget.child,
        if (_showing)
          IgnorePointer(
            child: ExcludeSemantics(
              child: FadeTransition(
                opacity: ReverseAnimation(CurvedAnimation(parent: _fade, curve: Curves.easeOut)),
                child: ColoredBox(
                  color: AppColors.light.background,
                  child: Center(
                    child: Directionality(
                      textDirection: TextDirection.ltr,
                      child: Image.asset(StBrandLogo.asset, width: StBrandLogo.side, height: StBrandLogo.side),
                    ),
                  ),
                ),
              ),
            ),
          ),
      ],
    );
  }
}

/// Shown when the build configuration is invalid (unknown environment, non-HTTPS
/// API, staging/production without pins). The app makes no request in this state.
class ConfigurationErrorApp extends StatelessWidget {
  const ConfigurationErrorApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'STrading',
      debugShowCheckedModeBanner: false,
      theme: StradingTheme.light(),
      home: const SafeErrorScreen(
        title: 'This build is not configured',
        message: 'This version of STrading cannot connect. Install an official build.',
      ),
    );
  }
}

/// A calm full-screen error with no technical details.
class SafeErrorScreen extends StatelessWidget {
  const SafeErrorScreen({required this.title, required this.message, super.key});

  final String title;
  final String message;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Scaffold(
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(Space.s6),
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Semantics(
                header: true,
                child: Text(title, style: AppType.headlineM.copyWith(color: colors.textPrimary)),
              ),
              const SizedBox(height: Space.s3),
              Text(message, style: AppType.bodyL.copyWith(color: colors.textSecondary)),
            ],
          ),
        ),
      ),
    );
  }
}
